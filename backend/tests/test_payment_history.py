"""
Histórico de pagamentos do super admin: cada cobrança do Asaas vira uma linha (sem
voltar status com aviso atrasado), o webhook avisa erro em vez de engolir, e dá para
trazer o histórico do Asaas.
"""
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.account import Account
from app.models.billing import AIPackPurchase, BillingPayment
from app.models.user import User

WEBHOOK = "/api/v1/payments/webhook/asaas"


@pytest.fixture(autouse=True)
def _asaas_on(monkeypatch):
    monkeypatch.setattr(settings, "asaas_api_key", "k")
    monkeypatch.setattr(settings, "asaas_webhook_token", "tok")


async def _hook(client, event, payment, token="tok"):
    return await client.post(WEBHOOK, headers={"asaas-access-token": token}, json={"event": event, "payment": payment})


async def _super_admin(db_session, make_user, monkeypatch):
    _, headers = await make_user()
    admin = (await db_session.execute(select(User).order_by(User.created_at.desc()).limit(1))).scalar_one()
    monkeypatch.setattr(settings, "super_admin_emails", admin.username)
    return headers


@pytest.mark.asyncio
async def test_subscription_payment_goes_to_history_and_never_goes_back(client, db_session, make_user, monkeypatch):
    tid, _ = await make_user()
    acc = await db_session.get(Account, tid)
    sub = f"sub_{uuid.uuid4().hex[:8]}"
    acc.asaas_subscription_id, acc.brand_name = sub, "Clínica Sorriso"
    await db_session.flush()
    pay = {"id": f"pay_{uuid.uuid4().hex[:8]}", "subscription": sub, "customer": "cus_x", "value": 297.0,
           "netValue": 293.5, "billingType": "PIX", "dueDate": "2026-11-28", "invoiceUrl": "https://asaas/i/1"}

    assert (await _hook(client, "PAYMENT_CREATED", {**pay, "status": "PENDING"})).status_code == 200
    assert (await _hook(client, "PAYMENT_RECEIVED", {**pay, "status": "RECEIVED", "paymentDate": "2026-11-28"})).status_code == 200
    # Aviso repetido/atrasado não volta para pendente
    assert (await _hook(client, "PAYMENT_CREATED", {**pay, "status": "PENDING"})).status_code == 200

    row = (await db_session.execute(select(BillingPayment).where(BillingPayment.asaas_payment_id == pay["id"]))).scalar_one()
    assert (row.account_id, row.kind, row.status, row.value, row.billing_type) == (tid, "subscription", "RECEIVED", 297.0, "PIX")
    assert row.paid_on.isoformat() == "2026-11-28" and row.last_event == "PAYMENT_CREATED"

    headers = await _super_admin(db_session, make_user, monkeypatch)
    data = (await client.get("/api/v1/admin/payments?status_group=paid", headers=headers)).json()
    item = next(i for i in data["items"] if i["asaas_payment_id"] == pay["id"])
    assert item["account_name"] == "Clínica Sorriso" and item["status"] == "RECEIVED"
    assert set(data["summary"]) == {"received_month", "pending", "overdue"}


@pytest.mark.asyncio
async def test_ai_pack_and_unknown_charges_are_recorded(client, db_session, make_user):
    tid, _ = await make_user()
    pid = f"pay_{uuid.uuid4().hex[:8]}"
    db_session.add(AIPackPurchase(account_id=tid, tokens=1000, amount=49.0, asaas_payment_id=pid))
    await db_session.flush()
    await _hook(client, "PAYMENT_RECEIVED", {"id": pid, "status": "RECEIVED", "value": 49.0, "customer": "cus_y"})
    other = f"pay_{uuid.uuid4().hex[:8]}"
    await _hook(client, "PAYMENT_CREATED", {"id": other, "status": "PENDING", "value": 10.0, "customer": "cus_desconhecido"})

    pack = (await db_session.execute(select(BillingPayment).where(BillingPayment.asaas_payment_id == pid))).scalar_one()
    assert (pack.kind, pack.account_id, pack.status) == ("ai_pack", tid, "RECEIVED")
    purchase = (await db_session.execute(select(AIPackPurchase).where(AIPackPurchase.asaas_payment_id == pid))).scalar_one()
    assert purchase.status == "paid"
    loose = (await db_session.execute(select(BillingPayment).where(BillingPayment.asaas_payment_id == other))).scalar_one()
    assert (loose.kind, loose.account_id) == ("other", None)


@pytest.mark.asyncio
async def test_webhook_refuses_wrong_or_missing_token_and_reports_errors(client, db_session, monkeypatch):
    pay = {"id": f"pay_{uuid.uuid4().hex[:8]}", "status": "RECEIVED", "value": 1.0}
    assert (await _hook(client, "PAYMENT_RECEIVED", pay, token="errado")).status_code == 401
    monkeypatch.setattr(settings, "asaas_webhook_token", "")
    assert (await _hook(client, "PAYMENT_RECEIVED", pay, token="")).status_code == 401
    assert (await db_session.execute(select(BillingPayment).where(BillingPayment.asaas_payment_id == pay["id"]))).first() is None

    monkeypatch.setattr(settings, "asaas_webhook_token", "tok")
    with patch("app.services.billing.record_payment", new_callable=AsyncMock, side_effect=RuntimeError("banco fora")):
        r = await _hook(client, "PAYMENT_RECEIVED", pay)
    assert r.status_code == 500  # o Asaas reenvia em vez de dar como entregue


@pytest.mark.asyncio
async def test_sync_brings_history_from_asaas(client, db_session, make_user, monkeypatch):
    tid, _ = await make_user()
    acc = await db_session.get(Account, tid)
    acc.asaas_customer_id = f"cus_{uuid.uuid4().hex[:8]}"
    await db_session.flush()
    headers = await _super_admin(db_session, make_user, monkeypatch)
    pages = [
        {"data": [{"id": f"pay_s{i}_{acc.asaas_customer_id}", "customer": acc.asaas_customer_id, "status": "RECEIVED",
                   "value": 147.0, "paymentDate": "2026-10-05", "subscription": "sub_antiga"} for i in range(2)],
         "hasMore": True},
        {"data": [{"id": f"pay_s9_{acc.asaas_customer_id}", "customer": acc.asaas_customer_id, "status": "OVERDUE",
                   "value": 147.0, "dueDate": "2026-11-05", "subscription": "sub_antiga"}], "hasMore": False},
    ]
    with patch("app.services.asaas_service.asaas_service.list_payments", new_callable=AsyncMock, side_effect=pages):
        r = await client.post("/api/v1/admin/payments/sync", headers=headers)
    assert r.status_code == 200 and r.json() == {"synced": 3}
    data = (await client.get(f"/api/v1/admin/payments?account_id={tid}", headers=headers)).json()
    assert data["total"] == 3 and {i["kind"] for i in data["items"]} == {"subscription"}
    assert (await client.get("/api/v1/admin/payments", headers={"Authorization": "Bearer x"})).status_code in (401, 403)
