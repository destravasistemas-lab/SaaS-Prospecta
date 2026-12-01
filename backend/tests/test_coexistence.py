"""
WhatsApp no app do celular e no Prospecta ao mesmo tempo (coexistência):
conexão sem registrar o número, importação de contatos e histórico, mensagens enviadas
pelo celular, edição/exclusão, desconexão pelo app e limites (janela de 24 h, ligações).
"""
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.models.conversation import Conversation
from app.models.lead import Lead, LeadSource
from app.models.message import Message
from app.models.meta_connection import MetaConnection, PROVIDER_WHATSAPP, STATUS_ACTIVE, STATUS_REVOKED
from app.models.wa_contact import WaContact
from app.services import coexistence
from app.services.ai_agent import _load_history
from app.services.meta_token_service import encrypt_token

APP_SECRET = "test_app_secret"
BUSINESS = "558330000000"


async def _signed_post(client, payload: dict):
    body = json.dumps(payload).encode()
    sig = hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return await client.post(
        "/api/v1/webhook/meta", content=body,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"},
    )


def _payload(pnid: str, field: str, value: dict, entry_id: str = "WABA_COEX") -> dict:
    value = {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": BUSINESS, "phone_number_id": pnid},
        **value,
    }
    return {"object": "whatsapp_business_account",
            "entry": [{"id": entry_id, "changes": [{"field": field, "value": value}]}]}


async def _coex_conn(db_session, tenant_id: str, pnid: str, **kw) -> MetaConnection:
    conn = MetaConnection(
        id=str(uuid.uuid4()), account_id=tenant_id, provider=PROVIDER_WHATSAPP,
        phone_number_id=pnid, phone_number="+55 83 3000-0000", waba_id=kw.pop("waba_id", f"WABA_{pnid}"),
        access_token_encrypted=encrypt_token("tok"), status=STATUS_ACTIVE, coexistence=True,
        sync_state={"connected_at": datetime.now(timezone.utc).isoformat()}, **kw,
    )
    db_session.add(conn)
    await db_session.flush()
    return conn


def _ts(delta: timedelta) -> str:
    return str(int((datetime.now(timezone.utc) - delta).timestamp()))


async def _messages(db_session, tenant_id: str) -> list[Message]:
    return (await db_session.execute(
        select(Message).where(Message.tenant_id == tenant_id).order_by(Message.created_at)
    )).scalars().all()


# ---------------------------------------------------------------------------
# Conexão
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_signup_keeps_number_on_app_and_requests_import(client, db_session, make_user):
    tenant_id, headers = await make_user()
    with patch("app.routes.whatsapp.exchange_code_for_token", new_callable=AsyncMock,
               return_value={"access_token": "tok", "expires_at": None}), \
         patch("app.services.whatsapp_service.list_phone_numbers", new_callable=AsyncMock,
               return_value=[{"id": "PN_COEX_1", "display_phone_number": "+55 83 3000-0000"}]), \
         patch("app.services.whatsapp_service.subscribe_app_to_waba", new_callable=AsyncMock,
               return_value={"success": True}), \
         patch("app.services.whatsapp_service.register_phone_number", new_callable=AsyncMock) as register, \
         patch("app.services.whatsapp_service.get_phone_number_info", new_callable=AsyncMock,
               return_value={"display_phone_number": "+55 83 3000-0000"}), \
         patch("app.services.whatsapp_service.request_smb_sync", new_callable=AsyncMock,
               side_effect=[{"request_id": "REQ_CONTACTS"}, {"request_id": "REQ_HISTORY"}]) as sync:
        resp = await client.post("/api/v1/whatsapp/embedded-signup/complete", headers=headers, json={
            "code": "c", "waba_id": "WABA_C1", "coexistence": True,
        })
    assert resp.status_code == 201, resp.text
    register.assert_not_called()  # o número já está registrado pelo app
    assert [c.args[2] for c in sync.call_args_list] == ["smb_app_state_sync", "history"]

    conn = (await db_session.execute(
        select(MetaConnection).where(MetaConnection.account_id == tenant_id)
    )).scalar_one()
    assert conn.coexistence is True and conn.phone_number_id == "PN_COEX_1"
    assert conn.sync_state["history"]["request_id"] == "REQ_HISTORY"

    listed = (await client.get("/api/v1/auth/meta/connections", headers=headers)).json()
    wpp = next(c for c in listed if c["provider"] == "whatsapp")
    assert wpp["coexistence"] is True
    assert wpp["sync"]["history"] == "running" and wpp["sync"]["can_retry"] is False


@pytest.mark.asyncio
async def test_new_number_signup_still_registers(client, db_session, make_user):
    tenant_id, headers = await make_user()
    with patch("app.routes.whatsapp.exchange_code_for_token", new_callable=AsyncMock,
               return_value={"access_token": "tok", "expires_at": None}), \
         patch("app.services.whatsapp_service.subscribe_app_to_waba", new_callable=AsyncMock, return_value={}), \
         patch("app.services.whatsapp_service.register_phone_number", new_callable=AsyncMock,
               return_value={"success": True}) as register, \
         patch("app.services.whatsapp_service.get_phone_number_info", new_callable=AsyncMock,
               return_value={"display_phone_number": "+55 83 3111-1111"}), \
         patch("app.services.whatsapp_service.request_smb_sync", new_callable=AsyncMock) as sync:
        resp = await client.post("/api/v1/whatsapp/embedded-signup/complete", headers=headers, json={
            "code": "c", "waba_id": "WABA_N1", "phone_number_id": "PN_NEW_1",
        })
    assert resp.status_code == 201, resp.text
    register.assert_called_once()
    sync.assert_not_called()
    conn = (await db_session.execute(
        select(MetaConnection).where(MetaConnection.account_id == tenant_id)
    )).scalar_one()
    assert conn.coexistence is False and conn.sync_state is None


@pytest.mark.asyncio
async def test_failed_import_request_can_be_retried(client, db_session, make_user):
    tenant_id, headers = await make_user()
    conn = await _coex_conn(db_session, tenant_id, "PN_RETRY")
    with patch("app.services.whatsapp_service.request_smb_sync", new_callable=AsyncMock,
               side_effect=[{"request_id": "R1"}, {"error": {"message": "Tente mais tarde", "code": 1}}]):
        await coexistence.start_sync(conn, "tok")
    assert coexistence.sync_summary(conn)["can_retry"] is True

    with patch("app.services.whatsapp_service.request_smb_sync", new_callable=AsyncMock,
               return_value={"request_id": "R2"}) as sync:
        resp = await client.post("/api/v1/whatsapp/coexistence/sync", headers=headers)
    assert resp.status_code == 200, resp.text
    sync.assert_called_once()  # contatos já aceitos não são pedidos de novo
    assert sync.call_args.args[2] == "history"
    assert resp.json()["history"] == "running" and resp.json()["can_retry"] is False

    # Depois de 24 h a Meta não aceita mais
    conn.sync_state = {**conn.sync_state, "connected_at": (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()}
    await db_session.flush()
    resp = await client.post("/api/v1/whatsapp/coexistence/sync", headers=headers)
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Mensagens enviadas pelo app do celular
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_message_sent_from_phone_shows_in_chat_and_pauses_ai(client, db_session, make_user):
    tenant_id, _ = await make_user()
    await _coex_conn(db_session, tenant_id, "PN_ECHO")
    db_session.add(WaContact(account_id=tenant_id, wa_id="5583988887777", name="Dona Rita Padaria"))
    await db_session.flush()

    echo = {"from": BUSINESS, "to": "5583988887777", "id": "wamid.ECHO1",
            "timestamp": _ts(timedelta(seconds=5)), "type": "text", "text": {"body": "Bom dia, Rita!"}}
    resp = await _signed_post(client, _payload("PN_ECHO", "smb_message_echoes", {"message_echoes": [echo]}))
    assert resp.status_code == 200
    await _signed_post(client, _payload("PN_ECHO", "smb_message_echoes", {"message_echoes": [echo]}))

    msgs = await _messages(db_session, tenant_id)
    assert len(msgs) == 1  # reenvio da Meta não duplica
    msg = msgs[0]
    assert (msg.direction, msg.sender, msg.text) == ("outbound", coexistence.APP_SENDER, "Bom dia, Rita!")
    lead = await db_session.get(Lead, (await db_session.get(Conversation, msg.conversation_id)).customer_id)
    assert lead.name == "Dona Rita Padaria" and lead.phone == "5583988887777"
    conv = await db_session.get(Conversation, msg.conversation_id)
    assert conv.bot_active is False and conv.unread_count == 0


@pytest.mark.asyncio
async def test_edit_and_revoke_update_the_original(client, db_session, make_user):
    tenant_id, _ = await make_user()
    await _coex_conn(db_session, tenant_id, "PN_EDIT")
    contact = [{"profile": {"name": "Leo"}, "wa_id": "5583977776666"}]
    await _signed_post(client, _payload("PN_EDIT", "messages", {"contacts": contact, "messages": [
        {"from": "5583977776666", "id": "wamid.ORIG", "timestamp": _ts(timedelta(minutes=2)),
         "type": "text", "text": {"body": "quero 2 bolos"}},
    ]}))
    await _signed_post(client, _payload("PN_EDIT", "messages", {"contacts": contact, "messages": [
        {"from": "5583977776666", "id": "wamid.EDIT", "timestamp": _ts(timedelta(minutes=1)), "type": "edit",
         "edit": {"original_message_id": "wamid.ORIG", "message": {"type": "text", "text": {"body": "quero 3 bolos"}}}},
    ]}))
    msgs = await _messages(db_session, tenant_id)
    assert [m.text for m in msgs] == ["quero 3 bolos"] and msgs[0].payload["edited"] is True

    await _signed_post(client, _payload("PN_EDIT", "messages", {"contacts": contact, "messages": [
        {"from": "5583977776666", "id": "wamid.REV", "timestamp": _ts(timedelta(seconds=10)), "type": "revoke",
         "revoke": {"original_message_id": "wamid.ORIG"}},
    ]}))
    msgs = await _messages(db_session, tenant_id)
    assert len(msgs) == 1 and msgs[0].payload["revoked"] is True


# ---------------------------------------------------------------------------
# Importação: contatos e histórico
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_contacts_import_names_leads(client, db_session, make_user):
    tenant_id, _ = await make_user()
    conn = await _coex_conn(db_session, tenant_id, "PN_CONTACTS")
    lead = Lead(id=str(uuid.uuid4()), account_id=tenant_id, instagram_handle="5583966665555",
                phone="5583966665555", name="5583966665555", source=LeadSource.MANUAL)
    db_session.add(lead)
    await db_session.flush()

    def contact(phone, name, action="add"):
        return {"type": "contact", "action": action,
                "contact": {"full_name": name, "first_name": name.split()[0], "phone_number": phone},
                "metadata": {"timestamp": _ts(timedelta(0))}}

    await _signed_post(client, _payload("PN_CONTACTS", "smb_app_state_sync", {"state_sync": [
        contact("5583966665555", "Carlos Oficina"), contact("5583955554444", "Ana Doces"),
    ]}))
    assert lead.name == "Carlos Oficina"
    names = (await db_session.execute(
        select(WaContact.name).where(WaContact.account_id == tenant_id).order_by(WaContact.name)
    )).scalars().all()
    assert names == ["Ana Doces", "Carlos Oficina"]
    assert coexistence.sync_summary(conn)["contacts_count"] == 2

    await _signed_post(client, _payload("PN_CONTACTS", "smb_app_state_sync", {"state_sync": [
        contact("5583955554444", "Ana Doces", action="remove"),
    ]}))
    names = (await db_session.execute(
        select(WaContact.name).where(WaContact.account_id == tenant_id)
    )).scalars().all()
    assert names == ["Carlos Oficina"]


@pytest.mark.asyncio
async def test_history_import_is_quiet_and_does_not_open_the_window(client, db_session, make_user):
    tenant_id, headers = await make_user()
    conn = await _coex_conn(db_session, tenant_id, "PN_HIST")
    db_session.add(WaContact(account_id=tenant_id, wa_id="5583944443333", name="Bruno Academia"))
    await db_session.flush()

    # A mídia pode chegar antes da conversa
    await _signed_post(client, _payload("PN_HIST", "history", {"messages": [
        {"from": "5583944443333", "id": "wamid.H_IMG", "timestamp": _ts(timedelta(hours=3)), "type": "image",
         "image": {"caption": "comprovante", "mime_type": "image/jpeg", "id": "MEDIA_9"}},
    ]}))
    thread = {"id": "5583944443333", "messages": [
        {"from": BUSINESS, "id": "wamid.H1", "timestamp": _ts(timedelta(hours=5)), "type": "text",
         "text": {"body": "Segue o plano trimestral"}, "history_context": {"status": "read"}},
        {"from": "5583944443333", "id": "wamid.H_IMG", "timestamp": _ts(timedelta(hours=3)),
         "type": "media_placeholder", "history_context": {"status": "read"}},
        {"from": "5583944443333", "id": "wamid.H2", "timestamp": _ts(timedelta(hours=2)), "type": "text",
         "text": {"body": "Fechado, pode mandar o boleto"}, "history_context": {"status": "read"}},
    ]}
    history = {"history": [{"metadata": {"phase": 0, "chunk_order": 1, "progress": 100}, "threads": [thread]}]}
    with patch("app.services.push_service.notify_new_message", new_callable=AsyncMock) as push:
        resp = await _signed_post(client, _payload("PN_HIST", "history", history))
        await _signed_post(client, _payload("PN_HIST", "history", history))  # reenvio
    assert resp.status_code == 200
    push.assert_not_called()

    msgs = await _messages(db_session, tenant_id)
    assert [(m.direction, m.text) for m in msgs] == [
        ("outbound", "Segue o plano trimestral"),
        ("inbound", "comprovante"),
        ("inbound", "Fechado, pode mandar o boleto"),
    ]
    assert msgs[1].media_type == "image" and msgs[1].media_url == "/whatsapp/media/MEDIA_9"
    assert msgs[0].sender == coexistence.APP_SENDER and msgs[0].status == "read"
    assert all(m.payload["history"] for m in msgs)

    conv = await db_session.get(Conversation, msgs[0].conversation_id)
    assert (conv.atendimento_status, conv.bot_active, conv.unread_count) == ("resolvido", False, 0)
    last = conv.last_updated if conv.last_updated.tzinfo else conv.last_updated.replace(tzinfo=timezone.utc)
    assert abs((last - msgs[-1].created_at.replace(tzinfo=timezone.utc)).total_seconds()) < 2
    assert (await db_session.get(Lead, conv.customer_id)).name == "Bruno Academia"
    assert coexistence.sync_summary(conn)["history"] == "done"

    # Mensagem de 2 h atrás, mas de antes de conectar: não abre a janela de 24 h
    resp = await client.post(f"/api/v1/conversations/{conv.id}/messages", headers=headers,
                             json={"text": "oi de novo", "direction": "outbound"})
    assert resp.status_code == 422 and resp.json()["detail"]["code"] == "outside_24h_window"

    # A IA não trata conversa antiga como pergunta pendente
    assert (await _load_history(db_session, conv.id))["pending"] == []


@pytest.mark.asyncio
async def test_history_declined_is_reported(client, db_session, make_user):
    tenant_id, _ = await make_user()
    conn = await _coex_conn(db_session, tenant_id, "PN_DECL")
    await _signed_post(client, _payload("PN_DECL", "history", {"history": [{"errors": [{
        "code": 2593109, "title": "History sync is turned off by the business from the WhatsApp Business App",
    }]}]}))
    assert coexistence.sync_summary(conn)["history"] == "declined"


# ---------------------------------------------------------------------------
# Desconexão e limites
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_disconnect_from_app_revokes_connection(client, db_session, make_user):
    tenant_id, _ = await make_user()
    conn = await _coex_conn(db_session, tenant_id, "PN_OFF", waba_id="WABA_OFF")
    resp = await _signed_post(client, {"object": "whatsapp_business_account", "entry": [{
        "id": "PARTNER_BIZ", "time": 1739212624, "changes": [{"field": "account_update", "value": {
            "event": "PARTNER_REMOVED",
            "waba_info": {"waba_id": "WABA_OFF", "owner_business_id": "CLIENT_BIZ"},
            "disconnection_info": {"reason": "PRIMARY_INACTIVITY", "initiated_by": "SYSTEM"},
        }}],
    }]})
    assert resp.status_code == 200
    assert conn.status == STATUS_REVOKED
    assert conn.sync_state["disconnected"]["reason"] == "PRIMARY_INACTIVITY"


@pytest.mark.asyncio
async def test_calls_are_not_offered_on_coexistence_numbers(client, db_session, make_user, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "whatsapp_calling_enabled", True)
    tenant_id, headers = await make_user()
    await _coex_conn(db_session, tenant_id, "PN_CALLS")
    got = await client.get("/api/v1/whatsapp/calling/settings", headers=headers)
    assert got.status_code == 200 and got.json()["coexistence"] is True
    resp = await client.put("/api/v1/whatsapp/calling/settings", headers=headers, json={"enabled": True})
    assert resp.status_code == 400
