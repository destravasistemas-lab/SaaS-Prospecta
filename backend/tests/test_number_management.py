"""
Um número de WhatsApp por conta, vários números na mesma BM da Meta (um por subconta de uma agência):
aviso antes de trocar ou tirar um número, nome da empresa só para a mesma agência, e o aviso da Meta de que
um número saiu do app sem derrubar o outro número do mesmo WABA.
"""
import hashlib
import hmac
import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.models.account import Account
from app.models.message import Message
from app.models.meta_connection import MetaConnection, PROVIDER_WHATSAPP, STATUS_ACTIVE, STATUS_REVOKED
from app.services import coexistence
from app.services.meta_token_service import encrypt_token

APP_SECRET = "test_app_secret"


async def _account(db, name: str, *, parent: Account | None = None, plan_type: str = "empresa") -> Account:
    acc = Account(id=str(uuid.uuid4()), brand_name=name, parent_account_id=parent.id if parent else None,
                  plan_type="dependente" if parent else plan_type)
    db.add(acc)
    await db.flush()
    return acc


async def _conn(db, account: Account, pnid: str, *, waba="WABA_BM", status=STATUS_ACTIVE, phone=None) -> MetaConnection:
    conn = MetaConnection(
        id=str(uuid.uuid4()), account_id=account.id, provider=PROVIDER_WHATSAPP, phone_number_id=pnid,
        phone_number=phone or f"+55 83 9{pnid[-4:]}-0000", waba_id=waba,
        access_token_encrypted=encrypt_token("tok"), status=status,
    )
    db.add(conn)
    await db.flush()
    return conn


async def _agency(db, make_user, count=2):
    agency = await _account(db, "Agência Boa", plan_type="agencia")
    subs = [await _account(db, f"Loja {i}", parent=agency) for i in range(1, count + 1)]
    return agency, subs


def _signup(phone_number_id: str | None, *, waba="WABA_BM", display="+55 83 3000-1111", **extra):
    """Simula o cadastro da Meta: troca do code, inscrição no WABA, registro e dados do número."""
    return [
        patch("app.routes.whatsapp.exchange_code_for_token", new_callable=AsyncMock,
              return_value={"access_token": "tok", "expires_at": None}),
        patch("app.services.whatsapp_service.subscribe_app_to_waba", new_callable=AsyncMock, return_value={}),
        patch("app.services.whatsapp_service.register_phone_number", new_callable=AsyncMock, return_value={"success": True}),
        patch("app.services.whatsapp_service.get_phone_number_info", new_callable=AsyncMock,
              return_value={"display_phone_number": display}),
        patch("app.services.whatsapp_service.list_phone_numbers", new_callable=AsyncMock,
              return_value=[{"id": extra.get("resolved_id", "PN_RESOLVED")}]),
        patch("app.services.whatsapp_service.request_smb_sync", new_callable=AsyncMock, return_value={"request_id": "r"}),
    ]


async def _complete(client, headers, pnid, patches, **body):
    payload = {"code": "c", "waba_id": "WABA_BM", **({"phone_number_id": pnid} if pnid else {}), **body}
    started = [p.start() for p in patches]
    try:
        resp = await client.post("/api/v1/whatsapp/embedded-signup/complete", headers=headers, json=payload)
    finally:
        for p in patches:
            p.stop()
    return resp, started[0]  # started[0] = mock da troca do code


# ---------------------------------------------------------------------------
# Checagem antes de concluir
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_number_check_tells_what_would_change(client, db_session, make_user):
    agency, (loja1, loja2) = await _agency(db_session, make_user)
    outsider = await _account(db_session, "Empresa de Outro Cliente")
    await _conn(db_session, loja1, "PN_A")
    await _conn(db_session, outsider, "PN_X")
    await _conn(db_session, loja2, "PN_B", phone="+55 83 9999-0002")
    _, h2 = await make_user(tenant_id=loja2.id)

    async def check(pnid):
        resp = await client.get("/api/v1/whatsapp/number-check", params={"phone_number_id": pnid}, headers=h2)
        assert resp.status_code == 200, resp.text
        return resp.json()

    sibling = await check("PN_A")  # número ativo na empresa-irmã da mesma agência: o nome aparece
    assert sibling["elsewhere"] == [{"company": "Loja 1", "same_agency": True}] and sibling["needs_confirmation"]
    # ...e a conta também troca o número que já tem
    assert sibling["own"] == {"phone_number": "+55 83 9999-0002", "status": "active", "same_number": False}

    stranger = await check("PN_X")  # de outro cliente: avisa, mas sem dizer quem é
    assert stranger["elsewhere"] == [{"company": None, "same_agency": False}] and stranger["needs_confirmation"]

    same = await check("PN_B")  # reconectar o próprio número não pede confirmação
    assert same["own"]["same_number"] is True and same["elsewhere"] == [] and not same["needs_confirmation"]


@pytest.mark.asyncio
async def test_number_check_for_a_free_number_and_for_non_admins(client, db_session, make_user):
    agency, (loja1, _) = await _agency(db_session, make_user)
    _, admin = await make_user(tenant_id=loja1.id)
    free = (await client.get("/api/v1/whatsapp/number-check", params={"phone_number_id": "PN_LIVRE"}, headers=admin)).json()
    assert free == {"own": None, "elsewhere": [], "needs_confirmation": False}

    _, agent = await make_user(role="agent", tenant_id=loja1.id)
    resp = await client.get("/api/v1/whatsapp/number-check", params={"phone_number_id": "PN_LIVRE"}, headers=agent)
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Conclusão da conexão
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_taking_a_number_from_another_company_needs_confirmation(client, db_session, make_user):
    agency, (loja1, loja2) = await _agency(db_session, make_user)
    donor = await _conn(db_session, loja1, "PN_A")
    _, h2 = await make_user(tenant_id=loja2.id)

    resp, exchange = await _complete(client, h2, "PN_A", _signup("PN_A"))
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "confirm_replace"
    exchange.assert_not_called()  # o code, que só vale uma vez, não foi gasto
    assert donor.status == STATUS_ACTIVE

    resp, _ = await _complete(client, h2, "PN_A", _signup("PN_A"), confirm_replace=True)
    assert resp.status_code == 201, resp.text
    assert resp.json()["moved_from"] == [{"company": "Loja 1"}] and resp.json()["replaced_phone"] is None
    assert donor.status == STATUS_REVOKED


@pytest.mark.asyncio
async def test_replacing_the_accounts_active_number_needs_confirmation_and_is_reported(client, db_session, make_user):
    agency, (loja1, _) = await _agency(db_session, make_user)
    await _conn(db_session, loja1, "PN_OLD", phone="+55 83 1111-0000")
    _, h1 = await make_user(tenant_id=loja1.id)

    resp, _ = await _complete(client, h1, "PN_NEW", _signup("PN_NEW", display="+55 83 2222-0000"))
    assert resp.status_code == 409

    resp, _ = await _complete(client, h1, "PN_NEW", _signup("PN_NEW", display="+55 83 2222-0000"), confirm_replace=True)
    assert resp.status_code == 201, resp.text
    assert resp.json()["replaced_phone"] == "+55 83 1111-0000" and resp.json()["phone_number"] == "+55 83 2222-0000"
    rows = (await db_session.execute(select(MetaConnection).where(MetaConnection.account_id == loja1.id))).scalars().all()
    assert [(r.phone_number_id, r.status) for r in rows] == [("PN_NEW", STATUS_ACTIVE)]  # sempre 1 número por conta


@pytest.mark.asyncio
async def test_reconnecting_the_same_number_needs_no_confirmation(client, db_session, make_user):
    agency, (loja1, _) = await _agency(db_session, make_user)
    await _conn(db_session, loja1, "PN_SAME", status="needs_reauth")
    _, h1 = await make_user(tenant_id=loja1.id)
    resp, _ = await _complete(client, h1, "PN_SAME", _signup("PN_SAME"))
    assert resp.status_code == 201 and resp.json()["replaced_phone"] is None and resp.json()["moved_from"] == []


@pytest.mark.asyncio
async def test_replacing_a_dead_connection_does_not_need_confirmation(client, db_session, make_user):
    agency, (loja1, _) = await _agency(db_session, make_user)
    await _conn(db_session, loja1, "PN_DEAD", status=STATUS_REVOKED)
    _, h1 = await make_user(tenant_id=loja1.id)
    resp, _ = await _complete(client, h1, "PN_FRESH", _signup("PN_FRESH"))
    assert resp.status_code == 201 and resp.json()["replaced_phone"] is None


@pytest.mark.asyncio
async def test_coexistence_without_a_number_id_reports_instead_of_blocking(client, db_session, make_user):
    agency, (loja1, loja2) = await _agency(db_session, make_user)
    donor = await _conn(db_session, loja1, "PN_RESOLVED")
    _, h2 = await make_user(tenant_id=loja2.id)
    resp, _ = await _complete(client, h2, None, _signup(None, resolved_id="PN_RESOLVED"), coexistence=True)
    assert resp.status_code == 201, resp.text  # sem o número no pedido não dava para avisar antes
    assert resp.json()["moved_from"] == [{"company": "Loja 1"}] and donor.status == STATUS_REVOKED


# ---------------------------------------------------------------------------
# Dois números da mesma BM, um por subconta
# ---------------------------------------------------------------------------

async def _post_webhook(client, payload):
    body = json.dumps(payload).encode()
    sig = hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return await client.post("/api/v1/webhook/meta", content=body,
                             headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"})


@pytest.mark.asyncio
async def test_two_numbers_of_the_same_bm_work_in_two_subaccounts(client, db_session, make_user):
    agency, (loja1, loja2) = await _agency(db_session, make_user)
    _, h1 = await make_user(tenant_id=loja1.id)
    _, h2 = await make_user(tenant_id=loja2.id)

    first, _ = await _complete(client, h1, "PN_BM_1", _signup("PN_BM_1", waba="WABA_SHARED"), waba_id="WABA_SHARED")
    second, _ = await _complete(client, h2, "PN_BM_2", _signup("PN_BM_2", waba="WABA_SHARED"), waba_id="WABA_SHARED")
    assert first.status_code == 201 and second.status_code == 201  # mesmo WABA, números diferentes: sem aviso nem troca

    rows = {c.account_id: c for c in (await db_session.execute(select(MetaConnection))).scalars().all()
            if c.account_id in (loja1.id, loja2.id)}
    assert rows[loja1.id].status == STATUS_ACTIVE and rows[loja2.id].status == STATUS_ACTIVE
    assert rows[loja1.id].waba_id == rows[loja2.id].waba_id == "WABA_SHARED"

    # A mensagem de cada número cai na empresa dele
    await _post_webhook(client, {"object": "whatsapp_business_account", "entry": [{"id": "WABA_SHARED", "changes": [{
        "field": "messages", "value": {
            "messaging_product": "whatsapp", "metadata": {"display_phone_number": "5583", "phone_number_id": "PN_BM_2"},
            "contacts": [{"profile": {"name": "Cliente da Loja 2"}, "wa_id": "5583911112222"}],
            "messages": [{"from": "5583911112222", "id": "wamid.BM2", "timestamp": "1760000000", "type": "text",
                          "text": {"body": "oi, loja 2"}}],
        }}]}]})
    owners = {m.tenant_id for m in (await db_session.execute(select(Message).where(Message.message_id == "wamid.BM2"))).scalars()}
    assert owners == {loja2.id}


# ---------------------------------------------------------------------------
# Aviso da Meta de que o número saiu do app
# ---------------------------------------------------------------------------

def _update(event, waba="WABA_SHARED"):
    return {"event": event, "waba_info": {"waba_id": waba},
            "disconnection_info": {"reason": "PRIMARY_INACTIVITY", "initiated_by": "SYSTEM"}}


@pytest.mark.asyncio
async def test_offboard_notice_does_not_revoke_every_number_of_a_shared_waba(db_session, make_user):
    agency, (loja1, loja2) = await _agency(db_session, make_user)
    c1 = await _conn(db_session, loja1, "PN_S1", waba="WABA_SHARED")
    c2 = await _conn(db_session, loja2, "PN_S2", waba="WABA_SHARED")

    await coexistence.handle_account_update("WABA_SHARED", _update("ACCOUNT_OFFBOARDED"), db_session)
    assert (c1.status, c2.status) == (STATUS_ACTIVE, STATUS_ACTIVE)  # não diz qual número saiu: nada é revogado

    await coexistence.handle_account_update("WABA_SHARED", _update("PARTNER_REMOVED"), db_session)
    assert (c1.status, c2.status) == (STATUS_REVOKED, STATUS_REVOKED)  # o app saiu do WABA inteiro


@pytest.mark.asyncio
async def test_offboard_notice_still_revokes_when_the_waba_has_one_number(db_session, make_user):
    agency, (loja1, _) = await _agency(db_session, make_user)
    only = await _conn(db_session, loja1, "PN_ONLY", waba="WABA_SOLO")
    await coexistence.handle_account_update("WABA_SOLO", _update("ACCOUNT_OFFBOARDED", "WABA_SOLO"), db_session)
    assert only.status == STATUS_REVOKED and only.sync_state["disconnected"]["event"] == "ACCOUNT_OFFBOARDED"


# ---------------------------------------------------------------------------
# Visão da agência
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_agency_sees_each_subaccounts_number(client, db_session, make_user):
    agency, (loja1, loja2, loja3) = await _agency(db_session, make_user, count=3)
    await _conn(db_session, loja1, "PN_L1", phone="+55 83 9111-0001")
    await _conn(db_session, loja3, "PN_L3", status=STATUS_REVOKED, phone="+55 83 9333-0003")
    _, headers = await make_user(tenant_id=agency.id)

    resp = await client.get("/api/v1/auth/clients", headers=headers)
    assert resp.status_code == 200, resp.text
    by_name = {c["brand_name"]: c for c in resp.json()}
    assert (by_name["Loja 1"]["whatsapp_number"], by_name["Loja 1"]["whatsapp_status"]) == ("+55 83 9111-0001", "active")
    assert (by_name["Loja 2"]["whatsapp_number"], by_name["Loja 2"]["whatsapp_status"]) == (None, None)
    assert by_name["Loja 3"]["whatsapp_status"] == "revoked"
