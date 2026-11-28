"""
Assinatura no cartão ou no Pix: o cliente digita o cartão uma vez na página do Asaas, as
mensalidades seguintes são cobradas sozinhas, e a recusa do cartão aparece no Super Admin
e avisa o cliente. A troca cartão <-> Pix mantém o plano e o valor.
"""
import uuid
from contextlib import ExitStack
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.account import Account
from app.models.billing import BillingPayment, Plan
from app.models.user import User
from app.services.billing import seed_plans

WEBHOOK = "/api/v1/payments/webhook/asaas"
TOKEN = {"asaas-access-token": "tok"}
BODY = {"plan": "profissional", "name": "Clínica", "document": "12345678909"}


@pytest.fixture(autouse=True)
def _asaas_on(monkeypatch):
    monkeypatch.setattr(settings, "asaas_api_key", "k")
    monkeypatch.setattr(settings, "asaas_webhook_token", "tok")


def _payment(sub_id: str, pay_id: str, billing_type="CREDIT_CARD", status="PENDING", **extra):
    return {"id": pay_id, "subscription": sub_id, "status": status, "value": 297.0, "billingType": billing_type,
            "dueDate": date.today().isoformat(), "invoiceUrl": f"https://asaas/i/{pay_id}", **extra}


def _asaas(sub_id: str, first: dict):
    mocks = {
        "create_customer": AsyncMock(return_value={"id": f"cus_{sub_id}"}),
        "create_subscription": AsyncMock(return_value={"id": sub_id}),
        "subscription_payments": AsyncMock(return_value=[first]),
        "get_payment": AsyncMock(return_value=first),
        "get_pix_qr": AsyncMock(return_value={"payload": "000201PIX", "encodedImage": "iVBOR"}),
        "cancel_subscription": AsyncMock(return_value={"deleted": True}),
        "get_subscription": AsyncMock(return_value={"id": sub_id, "value": 297.0}),
        "subscription_pix_authorization": AsyncMock(return_value=None),
        "cancel_pix_authorization": AsyncMock(return_value={}),
    }
    stack = ExitStack()
    for name, mock in mocks.items():
        stack.enter_context(patch(f"app.routes.billing.asaas_service.{name}", mock))
    return stack, mocks


async def _hook(client, event, **body):
    r = await client.post(WEBHOOK, headers=TOKEN, json={"id": f"evt_{uuid.uuid4().hex}", "event": event, **body})
    assert r.status_code == 200, r.text


async def _super_admin(db_session, monkeypatch, tid):
    user = (await db_session.execute(select(User).where(User.tenant_id == tid))).scalars().first()
    monkeypatch.setattr(settings, "super_admin_emails", user.username)


@pytest.mark.asyncio
async def test_card_checkout_auto_charge_refusal_and_super_admin(client, db_session, make_user, monkeypatch):
    await seed_plans(db_session)
    tid, headers = await make_user()
    sub_id, pay1, pay2 = f"sub_{uuid.uuid4().hex[:8]}", f"pay_{uuid.uuid4().hex[:8]}", f"pay_{uuid.uuid4().hex[:8]}"
    first = _payment(sub_id, pay1)
    stack, mocks = _asaas(sub_id, first)
    with stack:
        r = await client.post("/api/v1/billing/subscribe", json={**BODY, "method": "card"}, headers=headers)
        assert r.status_code == 200, r.text
        data = r.json()
        assert mocks["create_subscription"].call_args.kwargs["billing_type"] == "CREDIT_CARD"
        # A página do Asaas abre em outra aba: o cartão nunca passa pelo Prospecta
        assert data["checkout_url"] == f"https://asaas/i/{pay1}"
        assert data["payment_method"] == "CREDIT_CARD" and data["pix_automatic"] == "DISABLED"
        assert data["pending"]["method"] == "card" and data["pending"]["auto_debit"] is False
        assert data["pending"]["pix_payload"] is None
        mocks["get_pix_qr"].assert_not_awaited()

        # Primeiro pagamento na página do Asaas: o cartão fica salvo
        await _hook(client, "PAYMENT_CONFIRMED", payment={
            **first, "status": "CONFIRMED", "creditCard": {"creditCardNumber": "4242", "creditCardBrand": "VISA"}})
        acc = await db_session.get(Account, tid)
        await db_session.refresh(acc)
        assert acc.card_label == "VISA •••• 4242" and acc.paid_until is not None and acc.pending_payment_id is None

        # Mês seguinte: a cobrança nasce e o Asaas cobra sozinho; a tela não pede para pagar
        second = _payment(sub_id, pay2)
        await _hook(client, "PAYMENT_CREATED", payment=second)
        mocks["get_payment"].return_value = second
        data = (await client.get("/api/v1/billing/status", headers=headers)).json()
        assert data["pending"]["auto_debit"] is True and data["card_label"] == "VISA •••• 4242"

        # Cartão recusado: aviso por email uma vez só (a cobrança vencida não repete)
        with patch("app.services.email_service.send_card_problem_email", new_callable=AsyncMock) as mail:
            await _hook(client, "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED", payment=second)
            await _hook(client, "PAYMENT_OVERDUE", payment={**second, "status": "OVERDUE"})
        mail.assert_awaited_once()
        assert mail.call_args.args[3] == f"https://asaas/i/{pay2}"
        mocks["get_payment"].return_value = {**second, "status": "OVERDUE"}
        pending = (await client.get("/api/v1/billing/status", headers=headers)).json()["pending"]
        assert pending["card_refused"] is True and pending["auto_debit"] is False and pending["overdue"] is True

    await _super_admin(db_session, monkeypatch, tid)
    r = await client.get("/api/v1/admin/payments", params={"status_group": "card_refused"}, headers=headers)
    assert r.status_code == 200, r.text
    assert [(i["asaas_payment_id"], i["method"], i["card_refused"]) for i in r.json()["items"]] == [(pay2, "CREDIT_CARD", True)]
    assert (await client.get("/api/v1/admin/payments", params={"kind": "sub_account"}, headers=headers)).status_code == 200


@pytest.mark.asyncio
async def test_switch_between_card_and_pix_keeps_plan_and_price(client, db_session, make_user):
    await seed_plans(db_session)
    tid, headers = await make_user()
    old_sub, new_sub = f"sub_{uuid.uuid4().hex[:8]}", f"sub_{uuid.uuid4().hex[:8]}"
    stack, mocks = _asaas(old_sub, _payment(old_sub, f"pay_{uuid.uuid4().hex[:8]}"))
    with stack:
        assert (await client.post("/api/v1/billing/subscribe", json={**BODY, "method": "card"}, headers=headers)).status_code == 200
        acc = await db_session.get(Account, tid)
        acc.card_label = "VISA •••• 4242"
        await db_session.flush()

        mocks["create_subscription"].return_value = {"id": new_sub, "pixAutomaticAuthorizationMode": "OPTIONAL"}
        mocks["get_subscription"].return_value = {"id": old_sub, "value": 250.0}  # preço antigo continua
        mocks["subscription_payments"].return_value = [_payment(new_sub, "pay_pix", billing_type="UNDEFINED")]
        mocks["get_payment"].return_value = _payment(new_sub, "pay_pix", billing_type="UNDEFINED")
        r = await client.post("/api/v1/billing/payment-method", json={"method": "pix"}, headers=headers)
        assert r.status_code == 200, r.text
        mocks["cancel_subscription"].assert_awaited_once_with(old_sub)
        call = mocks["create_subscription"].call_args
        assert call.args[1] == 250.0 and call.kwargs["billing_type"] == "UNDEFINED"
        data = r.json()
        assert data["payment_method"] == "PIX" and data["checkout_url"] is None and data["card_label"] is None
        assert data["pix_automatic"] == "CREATED" and data["pending"]["pix_payload"] == "000201PIX"
        await db_session.refresh(acc)
        assert (acc.asaas_subscription_id, acc.billing_plan) == (new_sub, "profissional")

        assert (await client.post("/api/v1/billing/payment-method", json={"method": "pix"}, headers=headers)).status_code == 400

        # O aviso de que a assinatura antiga foi apagada pode chegar antes de a troca ser gravada:
        # mesmo vendo a conta ainda na antiga, ele não cancela nada
        acc.asaas_subscription_id, acc.billing_status = old_sub, "active"
        await db_session.flush()
        await _hook(client, "SUBSCRIPTION_DELETED", subscription={"id": old_sub, "deleted": True})
        await db_session.refresh(acc)
        assert (acc.asaas_subscription_id, acc.billing_status) == (old_sub, "active")
        acc.asaas_subscription_id = new_sub
        await db_session.flush()

        mocks["create_subscription"].return_value = {"id": "sub_card2"}
        mocks["subscription_payments"].return_value = [_payment("sub_card2", "pay_card2")]
        r = await client.post("/api/v1/billing/payment-method", json={"method": "card"}, headers=headers)
        assert r.status_code == 200 and r.json()["checkout_url"] == "https://asaas/i/pay_card2"


@pytest.mark.asyncio
async def test_subscription_events_and_pix_automatic_in_history(client, db_session, make_user, monkeypatch):
    await seed_plans(db_session)
    tid, headers = await make_user()
    sub_id, pay_id = f"sub_{uuid.uuid4().hex[:8]}", f"pay_{uuid.uuid4().hex[:8]}"
    acc = await db_session.get(Account, tid)
    acc.asaas_subscription_id, acc.billing_plan, acc.billing_status = sub_id, "essencial", "active"
    acc.pix_auto_status = "ACTIVE"
    await db_session.flush()

    await _hook(client, "SUBSCRIPTION_CREATED", subscription={"id": sub_id, "billingType": "UNDEFINED"})
    await _hook(client, "PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_SCHEDULED",
                paymentInstruction={"paymentId": pay_id, "authorization": {"id": "auth_1"}})
    await _hook(client, "PAYMENT_RECEIVED", payment=_payment(sub_id, pay_id, billing_type="PIX", status="RECEIVED"))
    row = (await db_session.execute(select(BillingPayment).where(BillingPayment.asaas_payment_id == pay_id))).scalar_one()
    assert row.pix_automatic is True and row.account_id == tid

    await _super_admin(db_session, monkeypatch, tid)
    items = (await client.get("/api/v1/admin/payments", headers=headers)).json()["items"]
    assert [i["method"] for i in items if i["asaas_payment_id"] == pay_id] == ["PIX_AUTOMATIC"]

    # Assinatura apagada direto no painel do Asaas: o Prospecta para de esperar a renovação
    await _hook(client, "SUBSCRIPTION_DELETED", subscription={"id": sub_id, "deleted": True})
    await db_session.refresh(acc)
    assert acc.asaas_subscription_id is None and acc.billing_status == "canceled"


@pytest.mark.asyncio
async def test_internal_test_plan_is_only_for_the_super_admin(client, db_session, make_user, monkeypatch):
    await seed_plans(db_session)
    db_session.add(Plan(code="teste_cartao", name="Teste R$ 5", price_cents=500, audience="internal",
                        limits={"users": None, "clients": None}, modules=["whatsapp"]))
    await db_session.flush()
    tid, headers = await make_user()
    _, other = await make_user()

    def codes(r):
        return [p["code"] for p in r.json()]
    assert "teste_cartao" not in codes(await client.get("/api/v1/billing/plans"))
    assert "teste_cartao" not in codes(await client.get("/api/v1/billing/plans", headers=other))
    assert "teste_cartao" not in codes(await client.get("/api/v1/billing/plans", headers={"Authorization": "Bearer lixo"}))

    sub_id = f"sub_{uuid.uuid4().hex[:8]}"
    stack, mocks = _asaas(sub_id, _payment(sub_id, f"pay_{uuid.uuid4().hex[:8]}"))
    with stack:
        body = {**BODY, "plan": "teste_cartao", "method": "card"}
        assert (await client.post("/api/v1/billing/subscribe", json=body, headers=other)).status_code == 404
        await _super_admin(db_session, monkeypatch, tid)
        assert "teste_cartao" in codes(await client.get("/api/v1/billing/plans", headers=headers))
        r = await client.post("/api/v1/billing/subscribe", json=body, headers=headers)
        assert r.status_code == 200, r.text
        assert mocks["create_subscription"].call_args.args[1] == 5.0

    plan = {"name": "Teste 2", "price_cents": 500, "audience": "internal"}
    assert (await client.put("/api/v1/admin/plans/teste_dois", json=plan, headers=headers)).status_code == 200
