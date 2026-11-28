"""
Subcontas pagas da agência.

A agência escolhe um plano de subconta e preenche os dados da empresa. O sistema cria
uma assinatura mensal no Asaas (no cadastro de cliente da agência) e guarda o pedido.
A subconta só nasce quando o Asaas confirma o primeiro pagamento: pelo webhook, ou pela
conferência que a tela faz enquanto a agência espera. Depois disso a subconta tem a
própria cobrança: cada renovação paga estende o acesso dela.
"""
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.billing import Plan, SubAccountOrder
from app.models.subscription import Subscription, SubscriptionPlan, SubscriptionStatus
from app.models.user import User
from app.services import billing

logger = logging.getLogger(__name__)

PENDING, PAID, CANCELED, FAILED = "pending", "paid", "canceled", "failed"


def order_view(order: SubAccountOrder, plan: Plan | None = None, payment: dict | None = None,
               qr: dict | None = None) -> dict:
    return {
        "id": order.id,
        "status": order.status,
        "brand_name": order.brand_name,
        "email": order.email,
        "username": order.username,
        "plan": order.plan_code,
        "plan_name": plan.name if plan else order.plan_code,
        "value": (plan.price_cents / 100) if plan else None,
        "account_id": order.account_id,
        "error": order.error,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "invoice_url": (payment or {}).get("invoiceUrl"),
        "due_date": (payment or {}).get("dueDate"),
        "pix_payload": (qr or {}).get("payload"),
        "pix_image": (qr or {}).get("encodedImage"),
    }


async def username_taken(db: AsyncSession, username: str) -> bool:
    if (await db.execute(select(User.id).where(User.username == username).limit(1))).first():
        return True
    return (await db.execute(
        select(SubAccountOrder.id).where(SubAccountOrder.username == username, SubAccountOrder.status == PENDING).limit(1)
    )).first() is not None


async def fulfill_order(db: AsyncSession, order: SubAccountOrder, payment: dict) -> Account | None:
    """Pagamento confirmado: cria a subconta com o plano pago (idempotente)."""
    if order.status == PAID:
        return await db.get(Account, order.account_id) if order.account_id else None
    if order.status != PENDING:
        return None
    if (await db.execute(select(User.id).where(User.username == order.username).limit(1))).first():
        # Alguém pegou o login entre o pedido e o pagamento: não cria às cegas, avisa
        order.status = FAILED
        order.error = "O login escolhido passou a ser usado por outra conta. Fale com o suporte."
        logger.error("Subconta paga sem criar (login %s já existe): pedido %s", order.username, order.id)
        return None

    parent = await db.get(Account, order.parent_account_id)
    child = Account(
        id=str(uuid.uuid4()),
        brand_name=order.brand_name,
        parent_account_id=order.parent_account_id,
        plan_type="dependente",
        customer_email=order.email,
        customer_name=order.full_name,
        blocked_modules=[],
        is_active=True,
        billing_plan=order.plan_code,
        asaas_customer_id=parent.asaas_customer_id if parent else None,
        asaas_subscription_id=order.asaas_subscription_id,
    )
    db.add(child)
    await db.flush()
    billing.apply_paid(child, payment.get("dueDate"), payment.get("id"))

    token = str(uuid.uuid4()) + str(uuid.uuid4()).replace("-", "")
    db.add(User(
        id=str(uuid.uuid4()), tenant_id=child.id, username=order.username, password_hash=order.password_hash,
        full_name=order.full_name, role="admin", is_verified=False, verification_token=token,
    ))
    db.add(Subscription(
        account_id=child.id, plan=SubscriptionPlan.FREE, value=0.0, status=SubscriptionStatus.CONFIRMED,
        is_active=True, auto_renew=True, confirmed_at=datetime.now(timezone.utc),
    ))
    order.status = PAID
    order.account_id = child.id
    order.paid_at = datetime.now(timezone.utc)
    await db.flush()

    try:
        from app.services.email_service import send_verification_email
        await send_verification_email(order.email, token, order.full_name or order.brand_name)
    except Exception as exc:
        logger.warning("Falha ao enviar a verificação da subconta %s: %s", child.id, exc)
    logger.info("Subconta %s criada após pagamento (pedido %s, agência %s)", child.id, order.id, order.parent_account_id)
    return child


async def pending_order_for_subscription(db: AsyncSession, subscription_id: str) -> SubAccountOrder | None:
    return (await db.execute(
        select(SubAccountOrder).where(SubAccountOrder.asaas_subscription_id == subscription_id,
                                      SubAccountOrder.status.in_((PENDING, PAID)))
        .limit(1)
    )).scalar_one_or_none()
