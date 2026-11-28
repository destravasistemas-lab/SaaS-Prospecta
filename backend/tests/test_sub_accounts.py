"""
Subcontas pagas: a agência escolhe um plano de subconta, paga, e só então a subconta
existe, com os limites do plano dela. O super admin cria sem cobrança.
"""
import uuid
from contextlib import ExitStack
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.core.security import create_access_token
from app.models.account import Account
from app.models.billing import BillingPayment, Plan, SubAccountOrder
from app.models.user import User
from app.services import billing
from app.services.billing import seed_plans

WEBHOOK = "/api/v1/payments/webhook/asaas"
SVC = "app.services.asaas_service.asaas_service"


@pytest.fixture(autouse=True)
def _asaas_on(monkeypatch):
    monkeypatch.setattr(settings, "asaas_api_key", "k")
    monkeypatch.setattr(settings, "asaas_webhook_token", "tok")


def _asaas(sub_id: str, pay_id: str, payment_status="PENDING"):
    payment = {"id": pay_id, "subscription": sub_id, "status": payment_status, "value": 99.0,
               "dueDate": date.today().isoformat(), "invoiceUrl": "https://asaas/i/sub", "billingType": "UNDEFINED"}
    mocks = {
        "create_customer": AsyncMock(return_value={"id": f"cus_{uuid.uuid4().hex[:6]}"}),
        "create_subscription": AsyncMock(return_value={"id": sub_id}),
        "subscription_payments": AsyncMock(return_value=[payment]),
        "get_pix_qr": AsyncMock(return_value={"payload": "000201SUB", "encodedImage": "iVBOR"}),
        "get_payment": AsyncMock(return_value=payment),
        "cancel_subscription": AsyncMock(return_value={"deleted": True}),
    }
    stack = ExitStack()
    for name, mock in mocks.items():
        stack.enter_context(patch(f"{SVC}.{name}", mock))
    return stack, mocks, payment


async def _agency(db_session, make_user):
    await seed_plans(db_session)
    tid, headers = await make_user()
    acc = await db_session.get(Account, tid)
    acc.plan_type = "agencia"
    await db_session.flush()
    return acc, headers


def _body(**kw):
    return {"brand_name": "Clínica Sorriso", "username": f"dono_{uuid.uuid4().hex[:6]}@t.com", "password": "senha123",
            "full_name": "Ana", "email": "ana@sorriso.com", "plan": "sub_pro",
            "billing_name": "Agência X", "billing_document": "12345678909", **kw}


async def _children(db_session, parent_id):
    return (await db_session.execute(select(Account).where(Account.parent_account_id == parent_id))).scalars().all()


@pytest.mark.asyncio
async def test_agency_pays_before_the_sub_account_exists(client, db_session, make_user):
    agency, headers = await _agency(db_session, make_user)
    plans = (await client.get("/api/v1/auth/clients/plans", headers=headers)).json()
    assert [p["code"] for p in plans["plans"]] == ["sub_start", "sub_pro", "sub_max"]
    assert plans["pay_first"] is True and plans["needs_billing_info"] is True
    public = [p["code"] for p in (await client.get("/api/v1/billing/plans")).json()]
    assert "sub_pro" not in public

    sub_id, pay_id = f"sub_{uuid.uuid4().hex[:8]}", f"pay_{uuid.uuid4().hex[:8]}"
    stack, mocks, payment = _asaas(sub_id, pay_id)
    body = _body()
    with stack:
        r = await client.post("/api/v1/auth/clients", json=body, headers=headers)
        assert r.status_code == 202, r.text
        order = r.json()["order"]
        assert r.json()["status"] == "pending_payment" and order["pix_payload"] == "000201SUB"
        assert order["plan_name"] == "Subconta Pro" and order["value"] == 99.0
        assert mocks["create_subscription"].call_args.args[1] == 99.0
        assert await _children(db_session, agency.id) == []  # nada existe antes de pagar

        # O login fica reservado enquanto o pedido espera
        assert (await client.post("/api/v1/auth/clients", json={**body, "billing_name": None}, headers=headers)).status_code == 400

        webhook = {"id": pay_id, "subscription": sub_id, "status": "RECEIVED", "value": 99.0,
                   "dueDate": date.today().isoformat(), "paymentDate": date.today().isoformat()}
        for event in ("PAYMENT_RECEIVED", "PAYMENT_CONFIRMED"):  # aviso repetido não cria duas
            w = await client.post(WEBHOOK, headers={"asaas-access-token": "tok"}, json={"event": event, "payment": webhook})
            assert w.status_code == 200

    children = await _children(db_session, agency.id)
    assert len(children) == 1
    child = children[0]
    assert (child.billing_plan, child.billing_status, child.asaas_subscription_id) == ("sub_pro", "active", sub_id)
    owner = (await db_session.execute(select(User).where(User.tenant_id == child.id))).scalar_one()
    assert owner.username == body["username"] and owner.role == "admin" and not owner.is_verified
    saved = await db_session.get(SubAccountOrder, order["id"])
    assert saved.status == "paid" and saved.account_id == child.id
    hist = (await db_session.execute(select(BillingPayment).where(BillingPayment.asaas_payment_id == pay_id))).scalar_one()
    assert (hist.kind, hist.account_id, hist.status) == ("sub_account", child.id, "RECEIVED")

    # A subconta tem os próprios limites e não assina plano sozinha
    assert (await billing.billing_account(db_session, child.id)).id == child.id
    assert await billing.seat_limit(db_session, child.id, "users") == 3
    child_headers = {"Authorization": f"Bearer {create_access_token(owner.id, child.id, 'admin')}"}
    r = await client.post("/api/v1/billing/subscribe", headers=child_headers,
                          json={"plan": "essencial", "name": "Ana", "document": "12345678909"})
    assert r.status_code == 400
    assert (await client.get("/api/v1/billing/status", headers=child_headers)).json()["is_child"] is True

    clients = (await client.get("/api/v1/auth/clients", headers=headers)).json()
    assert clients[0]["sub_plan_name"] == "Subconta Pro" and clients[0]["billing_status"] == "active"


@pytest.mark.asyncio
async def test_order_screen_confirms_payment_and_can_be_canceled(client, db_session, make_user):
    agency, headers = await _agency(db_session, make_user)
    sub_id, pay_id = f"sub_{uuid.uuid4().hex[:8]}", f"pay_{uuid.uuid4().hex[:8]}"
    stack, mocks, payment = _asaas(sub_id, pay_id)
    with stack:
        order = (await client.post("/api/v1/auth/clients", json=_body(), headers=headers)).json()["order"]
        assert [o["id"] for o in (await client.get("/api/v1/auth/clients/orders", headers=headers)).json()] == [order["id"]]
        view = (await client.get(f"/api/v1/auth/clients/orders/{order['id']}", headers=headers)).json()
        assert view["status"] == "pending" and view["pix_payload"] == "000201SUB"
        mocks["get_payment"].return_value = {**payment, "status": "CONFIRMED"}  # o webhook atrasou
        view = (await client.get(f"/api/v1/auth/clients/orders/{order['id']}", headers=headers)).json()
        assert view["status"] == "paid" and view["account_id"]

    sub2, pay2 = f"sub_{uuid.uuid4().hex[:8]}", f"pay_{uuid.uuid4().hex[:8]}"
    stack, mocks, _ = _asaas(sub2, pay2)
    body = _body()
    with stack:
        order = (await client.post("/api/v1/auth/clients", json=body, headers=headers)).json()["order"]
        assert (await client.delete(f"/api/v1/auth/clients/orders/{order['id']}", headers=headers)).status_code == 204
        mocks["cancel_subscription"].assert_awaited_once_with(sub2)
        # Login liberado: dá para pedir de novo
        assert (await client.post("/api/v1/auth/clients", json=body, headers=headers)).status_code == 202
    assert len(await _children(db_session, agency.id)) == 1


@pytest.mark.asyncio
async def test_validation_cap_and_super_admin(client, db_session, make_user, monkeypatch):
    agency, headers = await _agency(db_session, make_user)
    stack, mocks, _ = _asaas(f"sub_{uuid.uuid4().hex[:8]}", f"pay_{uuid.uuid4().hex[:8]}")
    with stack:
        assert (await client.post("/api/v1/auth/clients", json=_body(plan="essencial"), headers=headers)).status_code == 422
        assert (await client.post("/api/v1/auth/clients", json=_body(billing_document="123"), headers=headers)).status_code == 422
        monkeypatch.setattr(settings, "asaas_api_key", "")
        assert (await client.post("/api/v1/auth/clients", json=_body(), headers=headers)).status_code == 503
        monkeypatch.setattr(settings, "asaas_api_key", "k")

        # Limite de subcontas do plano da agência conta os pedidos esperando pagamento
        agency.billing_plan = "agencia"
        plan = await db_session.get(Plan, "agencia")
        plan.limits = {**plan.limits, "clients": 1}
        await db_session.flush()
        assert (await client.post("/api/v1/auth/clients", json=_body(), headers=headers)).status_code == 202
        r = await client.post("/api/v1/auth/clients", json=_body(), headers=headers)
        assert r.status_code == 403 and r.json()["detail"]["code"] == "plan_limit"
        assert mocks["create_subscription"].await_count == 1

    # Super admin cria direto, sem cobrança
    plan.limits = {**plan.limits, "clients": None}
    admin = (await db_session.execute(select(User).where(User.tenant_id == agency.id))).scalar_one()
    monkeypatch.setattr(settings, "super_admin_emails", admin.username)
    with patch(f"{SVC}.create_subscription", new_callable=AsyncMock) as create_sub:
        r = await client.post("/api/v1/auth/clients", json=_body(plan=None), headers=headers)
    assert r.status_code == 201 and r.json()["status"] == "created"
    create_sub.assert_not_awaited()


@pytest.mark.asyncio
async def test_deactivating_a_paid_sub_account_stops_its_billing(client, db_session, make_user):
    agency, headers = await _agency(db_session, make_user)
    child = Account(brand_name="Filha", parent_account_id=agency.id, plan_type="dependente", billing_plan="sub_start",
                    billing_status="active", asaas_subscription_id="sub_filha")
    db_session.add(child)
    await db_session.flush()
    with patch(f"{SVC}.cancel_subscription", new_callable=AsyncMock) as cancel:
        assert (await client.delete(f"/api/v1/auth/clients/{child.id}", headers=headers)).status_code == 204
    cancel.assert_awaited_once_with("sub_filha")
    await db_session.refresh(child)
    assert child.is_active is False and child.billing_status == "canceled"
    # Subconta antiga, sem plano próprio, continua sendo cobrada pela agência
    old = Account(brand_name="Antiga", parent_account_id=agency.id, plan_type="dependente")
    db_session.add(old)
    await db_session.flush()
    assert (await billing.billing_account(db_session, old.id)).id == agency.id
    count = (await db_session.execute(select(func.count(Plan.code)).where(Plan.audience == "sub_account"))).scalar()
    assert count == 3
