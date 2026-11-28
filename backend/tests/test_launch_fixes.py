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

from app.core.config import settings
from app.models.message import Message
from app.models.meta_connection import MetaConnection, STATUS_ACTIVE, STATUS_REVOKED
from app.routes import webhook
from app.services import email_service
from app.services.asaas_service import AsaasService

from tests.test_meta_compliance import _admin
from tests.test_whatsapp_flow import _signed_post, _wa_payload, _wpp_tenant


@pytest.mark.asyncio
async def test_number_active_in_two_companies_goes_to_the_newest(client, db_session):
    old_acc, old_conn = await _wpp_tenant(db_session, "PNID_DUP")
    new_acc, new_conn = await _wpp_tenant(db_session, "PNID_DUP")
    old_conn.updated_at = datetime.now(timezone.utc) - timedelta(days=3)
    new_conn.updated_at = datetime.now(timezone.utc)
    await db_session.flush()
    webhook._tenant_cache.clear()

    payload = _wa_payload("PNID_DUP", messages=[{
        "from": "5583911119999", "id": "wamid.DUP_1", "timestamp": "0", "type": "text", "text": {"body": "oi"}}])
    with patch("app.routes.webhook._push_inbound", new_callable=AsyncMock):
        resp = await _signed_post(client, payload)
    assert resp.status_code == 200
    msgs = (await db_session.execute(select(Message).where(Message.message_id == "wamid.DUP_1"))).scalars().all()
    assert [m.tenant_id for m in msgs] == [new_acc.id]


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
