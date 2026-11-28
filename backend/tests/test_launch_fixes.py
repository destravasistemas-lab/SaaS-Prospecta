"""
Correções do lançamento: número de WhatsApp ativo em duas empresas não derruba o
webhook, e-mail com remetente em qualquer formato do Render, e assinatura no Asaas
sem Pix Automático liberado.
"""
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.models.account import Account
from app.models.message import Message
from app.models.meta_connection import MetaConnection, STATUS_ACTIVE, STATUS_REVOKED
from app.routes import webhook
from app.services import email_service
from app.services.asaas_service import AsaasService

from tests.test_meta_compliance import _admin
from tests.test_whatsapp_flow import _signed_post, _wa_payload, _wpp_tenant


@pytest.mark.asyncio
async def test_database_refuses_a_second_active_connection_for_a_number(db_session):
    acc, _ = await _wpp_tenant(db_session, "PNID_UNIQ")
    other = Account(brand_name="Outra")
    db_session.add(other)
    await db_session.flush()
    db_session.add(MetaConnection(id=str(uuid.uuid4()), account_id=other.id, provider="whatsapp",
                                  phone_number_id="PNID_UNIQ", access_token_encrypted="x", status=STATUS_ACTIVE))
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_revoked_or_other_provider_rows_do_not_count_as_duplicates(db_session):
    acc, _ = await _wpp_tenant(db_session, "PNID_SAFE")
    other = Account(brand_name="Outra")
    db_session.add(other)
    await db_session.flush()
    db_session.add(MetaConnection(id=str(uuid.uuid4()), account_id=other.id, provider="whatsapp",
                                  phone_number_id="PNID_SAFE", access_token_encrypted="x", status=STATUS_REVOKED))
    await db_session.flush()


@pytest.mark.asyncio
async def test_webhook_ignores_a_deactivated_company(client, db_session):
    acc, _ = await _wpp_tenant(db_session, "PNID_OFF")
    acc.is_active = False
    await db_session.flush()
    webhook._tenant_cache.clear()
    payload = _wa_payload("PNID_OFF", messages=[{
        "from": "5583911118888", "id": "wamid.OFF_1", "timestamp": "0", "type": "text", "text": {"body": "oi"}}])
    resp = await _signed_post(client, payload)
    assert resp.status_code == 200
    assert (await db_session.execute(select(Message).where(Message.message_id == "wamid.OFF_1"))).first() is None


def _meta_http():
    """Só o cliente HTTP que a rota abre para falar com a Meta (o do teste continua real)."""
    inst = MagicMock()
    inst.delete = AsyncMock()
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=inst)
    cm.__aexit__ = AsyncMock(return_value=False)
    return patch("app.routes.auth.httpx.AsyncClient", return_value=cm), inst


@pytest.mark.asyncio
async def test_disconnect_keeps_a_shared_whatsapp_account_subscribed(client, db_session):
    acc_a, conn_a = await _wpp_tenant(db_session, "PNID_SHARE_A")
    acc_b, conn_b = await _wpp_tenant(db_session, "PNID_SHARE_B")
    conn_a.waba_id = conn_b.waba_id = "WABA_SHARED"
    await db_session.flush()
    headers = await _admin(db_session, acc_a)
    patcher, meta = _meta_http()
    with patcher:
        r = await client.delete(f"/api/v1/auth/meta/connections/{conn_a.id}", headers=headers)
        assert r.status_code == 200
    meta.delete.assert_not_called()  # a empresa B continua recebendo as mensagens

    headers_b = await _admin(db_session, acc_b)
    patcher, meta = _meta_http()
    with patcher:
        r = await client.delete(f"/api/v1/auth/meta/connections/{conn_b.id}", headers=headers_b)
        assert r.status_code == 200
    assert "WABA_SHARED/subscribed_apps" in meta.delete.call_args.args[0]


@pytest.mark.asyncio
async def test_deleting_the_account_removes_its_connections(client, db_session):
    acc, conn = await _wpp_tenant(db_session, "PNID_GONE")
    headers = await _admin(db_session, acc)
    r = await client.delete(f"/api/v1/accounts/{acc.id}", headers=headers)
    assert r.status_code == 200
    assert (await db_session.execute(select(MetaConnection).where(MetaConnection.phone_number_id == "PNID_GONE"))).first() is None


@pytest.mark.asyncio
async def test_connecting_a_number_takes_it_from_the_other_company(client, db_session):
    other_acc, other_conn = await _wpp_tenant(db_session, "PNID_MOVE")
    acc, _ = await _wpp_tenant(db_session, "PNID_MINE")
    headers = await _admin(db_session, acc)
    webhook._tenant_cache["PNID_MOVE"] = (other_acc.id, 9e18)

    r = await client.put("/api/v1/whatsapp/credentials", headers=headers, json={
        "phone_number_id": "PNID_MOVE", "phone_number": "+55 83 90000-0000", "waba_id": "W2", "access_token": "tok"})
    assert r.status_code == 200, r.text
    await db_session.refresh(other_conn)
    assert other_conn.status == STATUS_REVOKED
    assert "PNID_MOVE" not in webhook._tenant_cache
    active = (await db_session.execute(select(MetaConnection).where(
        MetaConnection.phone_number_id == "PNID_MOVE", MetaConnection.status == STATUS_ACTIVE))).scalars().all()
    assert [c.account_id for c in active] == [acc.id]


@pytest.mark.parametrize("email_from,name,expected", [
    ("contato@destrava.com.br", "Prospecta", "Prospecta <contato@destrava.com.br>"),
    ("Prospecta <contato@destrava.com.br>", "Prospecta", "Prospecta <contato@destrava.com.br>"),
    ('"contato@destrava.com.br"', "Prospecta", "Prospecta <contato@destrava.com.br>"),
    (" contato@destrava.com.br \n", '"Prospecta"', "Prospecta <contato@destrava.com.br>"),
    ("contato@destrava.com.br", "Destrava, Sistemas", '"Destrava, Sistemas" <contato@destrava.com.br>'),
    ("contato@destrava.com.br", "", "contato@destrava.com.br"),
    ("Prospecta", "Prospecta", None),
    ("", "Prospecta", None),
])
def test_email_sender_formats(monkeypatch, email_from, name, expected):
    monkeypatch.setattr(settings, "email_from", email_from)
    monkeypatch.setattr(settings, "email_from_name", name)
    assert email_service.sender() == expected


@pytest.mark.asyncio
async def test_invalid_sender_does_not_call_resend(monkeypatch):
    monkeypatch.setattr(settings, "resend_api_key", "re_x")
    monkeypatch.setattr(settings, "email_from", "Prospecta")
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as post:
        assert await email_service.send_email("a@b.com", "x", "<p>x</p>") is False
        post.assert_not_called()

    monkeypatch.setattr(settings, "email_from", "Prospecta <contato@destrava.com.br>")
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock,
               return_value=MagicMock(is_success=True, status_code=200)) as post:
        assert await email_service.send_email("a@b.com", "x", "<p>x</p>") is True
        assert post.call_args.kwargs["json"]["from"] == "Prospecta <contato@destrava.com.br>"


def _status_error(code: int, text: str) -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "https://api.asaas.com/v3/subscriptions")
    return httpx.HTTPStatusError("x", request=req, response=httpx.Response(code, text=text, request=req))


@pytest.mark.asyncio
async def test_subscription_retries_without_pix_automatico():
    svc = AsaasService()
    calls = []

    async def fake_call(method, path, **kw):
        calls.append(kw["json"])
        if len(calls) == 1:
            raise _status_error(400, '{"errors":[{"code":"invalid_object","description":"Pix Automático indisponível. Entre em contato com seu gerente de contas."}]}')
        return {"id": "sub_1", "pixAutomaticAuthorizationMode": "DISABLED"}

    with patch.object(svc, "_call", side_effect=fake_call):
        sub = await svc.create_subscription("cus_1", 297.0, "2026-12-01", "Plano")
    assert sub["id"] == "sub_1"
    assert "pixAutomaticAuthorizationMode" not in calls[0]
    assert calls[1]["pixAutomaticAuthorizationMode"] == "DISABLED"

    # Outros erros 400 continuam aparecendo
    async def other_error(method, path, **kw):
        raise _status_error(400, '{"errors":[{"description":"CPF inválido"}]}')
    with patch.object(svc, "_call", side_effect=other_error), pytest.raises(httpx.HTTPStatusError):
        await svc.create_subscription("cus_1", 297.0, "2026-12-01", "Plano")
