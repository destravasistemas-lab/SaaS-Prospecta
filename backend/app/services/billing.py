"""
Cobrança do Prospecta: planos, teste grátis, cortesia e assinatura no Asaas.

Quem tem acesso (em ordem):
  1. billing_status None → conta fora da cobrança (antigas/testes): liberada.
  2. Cortesia do super admin (courtesy_until vazio ou no futuro): liberada, sem cobrança.
  3. Pago até paid_until (+ dias de tolerância): liberada; depois do vencimento
     aparece como "em atraso" até a tolerância acabar.
  4. Teste grátis até trial_ends_at: liberada.
  5. Senão: bloqueada (só vê a tela de Planos), se BILLING_ENFORCED estiver ligado.

Empresas-filhas de uma agência seguem a conta da agência.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.account import Account
from app.models.billing import Plan

ALL_MODULES = ["whatsapp", "instagram", "ads", "ia"]

DEFAULT_PLANS = [
    {"code": "essencial", "name": "Essencial", "price_cents": 14700, "sort": 1, "highlight": False,
     "description": "Atendimento no WhatsApp e no Instagram para um negócio.",
     "limits": {"users": 2, "clients": 0, "ai_tokens": 6_000_000,
                "scheduled_posts": 30, "storage_mb": 500, "automations": 20},
     "modules": ["whatsapp", "instagram", "ia"], "extras": []},
    {"code": "profissional", "name": "Profissional", "price_cents": 29700, "sort": 2, "highlight": True,
     "description": "Atendimento, automações e anúncios com retorno por venda.",
     "limits": {"users": 5, "clients": 0, "ai_tokens": 20_000_000,
                "scheduled_posts": 60, "storage_mb": 1000, "automations": 50},
     "modules": ALL_MODULES, "extras": []},
    {"code": "agencia", "name": "Agência", "price_cents": 59700, "sort": 3, "highlight": False,
     "description": "Para agências que atendem várias empresas.",
     "limits": {"users": 15, "clients": 10, "ai_tokens": 60_000_000,
                "scheduled_posts": 60, "storage_mb": 1000, "automations": 50},
     "modules": ALL_MODULES, "extras": []},
    # Subcontas de agência: a agência paga cada uma antes de ela ser criada
    {"code": "sub_start", "name": "Subconta Start", "price_cents": 5900, "sort": 11, "highlight": False,
     "audience": "sub_account", "description": "Uma empresa pequena: WhatsApp e Instagram com 1 usuário.",
     "limits": {"users": 1, "ai_tokens": 2_000_000, "scheduled_posts": 10, "storage_mb": 200, "automations": 5},
     "modules": ["whatsapp", "instagram", "ia"], "extras": []},
    {"code": "sub_pro", "name": "Subconta Pro", "price_cents": 9900, "sort": 12, "highlight": True,
     "audience": "sub_account", "description": "Equipe pequena, todos os módulos, incluindo anúncios.",
     "limits": {"users": 3, "ai_tokens": 6_000_000, "scheduled_posts": 30, "storage_mb": 500, "automations": 20},
     "modules": ALL_MODULES, "extras": []},
    {"code": "sub_max", "name": "Subconta Max", "price_cents": 17900, "sort": 13, "highlight": False,
     "audience": "sub_account", "description": "Empresa com mais gente e mais volume de IA e posts.",
     "limits": {"users": 6, "ai_tokens": 20_000_000, "scheduled_posts": 60, "storage_mb": 1000, "automations": 50},
     "modules": ALL_MODULES, "extras": []},
]
AUDIENCE_COMPANY = "company"
AUDIENCE_SUB_ACCOUNT = "sub_account"
# Plano de teste (ex.: R$ 5 para conferir a cobrança de ponta a ponta): só o super admin vê e assina
AUDIENCE_INTERNAL = "internal"

METHOD_CARD = "CREDIT_CARD"
METHOD_PIX = "PIX"
CARD_REFUSED_EVENT = "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED"

STATUS_COURTESY = "courtesy"
STATUS_TRIAL = "trial"
STATUS_ACTIVE = "active"
STATUS_PAST_DUE = "past_due"
STATUS_CANCELED = "canceled"
STATUS_BLOCKED = "blocked"
STATUS_UNMANAGED = "unmanaged"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


# Franquia de IA da primeira versão dos planos padrão (antes da IA do Prospecta)
_OLD_AI_TOKENS = {"essencial": 1_000_000, "profissional": 3_000_000, "agencia": 10_000_000}


async def seed_plans(db: AsyncSession) -> None:
    """Cria os planos padrão na primeira subida (depois o super admin edita)."""
    existing = {p.code: p for p in (await db.execute(select(Plan))).scalars().all()}
    # Planos de fábrica que ainda não existem (na primeira subida, todos; depois, os que entraram novos)
    for p in DEFAULT_PLANS:
        if p["code"] not in existing:
            db.add(Plan(**p))
    if not existing:
        await db.flush()
        return
    # Atualiza a franquia de IA só onde ainda está o valor antigo de fábrica
    for d in DEFAULT_PLANS:
        plan = existing.get(d["code"])
        if plan and (plan.limits or {}).get("ai_tokens") == _OLD_AI_TOKENS.get(d["code"]):
            plan.limits = {**(plan.limits or {}), "ai_tokens": d["limits"]["ai_tokens"]}
    # Limites de conteúdo que entraram depois: completa os planos que ainda não têm
    defaults = {d["code"]: d["limits"] for d in DEFAULT_PLANS}
    for plan in existing.values():
        base = defaults.get(plan.code) or {k: content_default(k) for k in CONTENT_LIMITS}
        missing = {k: base[k] for k in CONTENT_LIMITS if k not in (plan.limits or {})}
        if missing:
            plan.limits = {**(plan.limits or {}), **missing}
    await db.flush()


# Posts na fila, mídia guardada (MB) e automações ativas, por empresa. Valem mesmo
# com BILLING_ENFORCED=false: são custo de armazenamento e de processamento.
CONTENT_LIMITS = ("scheduled_posts", "storage_mb", "automations")


def content_default(key: str) -> int:
    return {
        "scheduled_posts": settings.default_scheduled_posts,
        "storage_mb": settings.default_storage_mb,
        "automations": settings.default_automations,
    }[key]


async def content_limit(db: AsyncSession, account_id: str, key: str) -> int | None:
    """Limite de conteúdo da empresa (None = sem limite, só se o plano disser isso)."""
    acc = await billing_account(db, account_id)
    plan = await db.get(Plan, acc.billing_plan) if acc and acc.billing_plan else None
    limits = (plan.limits or {}) if plan else {}
    if key not in limits:
        return content_default(key)
    return None if limits[key] is None else int(limits[key])


@dataclass
class Access:
    status: str
    allowed: bool
    until: datetime | None
    plan_code: str | None


def compute_access(acc: Account, now: datetime | None = None) -> Access:
    now = now or _now()
    plan = acc.billing_plan
    if acc.billing_status is None:
        return Access(STATUS_UNMANAGED, True, None, plan)
    courtesy_until = _aware(acc.courtesy_until)
    if acc.billing_status == STATUS_COURTESY and (courtesy_until is None or courtesy_until >= now):
        return Access(STATUS_COURTESY, True, courtesy_until, plan)
    paid_until = _aware(acc.paid_until)
    if paid_until and paid_until >= now:
        return Access(STATUS_ACTIVE, True, paid_until, plan)
    if paid_until and paid_until + timedelta(days=settings.billing_grace_days) >= now:
        return Access(STATUS_PAST_DUE, True, paid_until + timedelta(days=settings.billing_grace_days), plan)
    trial = _aware(acc.trial_ends_at)
    if trial and trial >= now:
        return Access(STATUS_TRIAL, True, trial, plan)
    return Access(STATUS_BLOCKED, False, None, plan)


async def billing_account(db: AsyncSession, account_id: str) -> Account | None:
    """A conta que paga: a própria ou a agência-mãe (empresas-filhas).

    Subconta com plano próprio (paga pela agência) tem a própria cobrança e os próprios limites.
    """
    acc = await db.get(Account, account_id)
    if acc and acc.plan_type == "dependente" and acc.parent_account_id and not acc.billing_plan:
        parent = await db.get(Account, acc.parent_account_id)
        return parent or acc
    return acc


async def access_for(db: AsyncSession, account_id: str) -> tuple[Access, Account | None]:
    acc = await billing_account(db, account_id)
    if acc is None:
        return Access(STATUS_UNMANAGED, True, None, None), None
    return compute_access(acc), acc


async def plan_for(db: AsyncSession, account_id: str) -> Plan | None:
    """Plano que vale para os limites. Só conta com a cobrança ligada e conta gerenciada."""
    if not settings.billing_enforced:
        return None
    access, acc = await access_for(db, account_id)
    if acc is None or access.status == STATUS_UNMANAGED or not acc.billing_plan:
        return None
    return await db.get(Plan, acc.billing_plan)


async def plan_limit(db: AsyncSession, account_id: str, key: str) -> int | None:
    plan = await plan_for(db, account_id)
    if plan is None:
        return None
    value = (plan.limits or {}).get(key)
    return int(value) if value is not None else None


async def seat_limit(db: AsyncSession, account_id: str, key: str) -> int | None:
    """Vagas do plano (usuários, subcontas). Valem mesmo com BILLING_ENFORCED=false: são o que foi vendido.

    Conta sem plano (antiga, ou o próprio dono do sistema) não tem limite.
    """
    acc = await billing_account(db, account_id)
    if acc is None or not acc.billing_plan:
        return None
    plan = await db.get(Plan, acc.billing_plan)
    value = (plan.limits or {}).get(key) if plan else None
    return int(value) if value is not None else None


async def plan_blocked_modules(db: AsyncSession, account_id: str) -> set[str]:
    plan = await plan_for(db, account_id)
    if plan is None:
        return set()
    return {m for m in ALL_MODULES if m not in (plan.modules or [])}


def start_trial(acc: Account, days: int | None = None) -> None:
    acc.billing_status = STATUS_TRIAL
    acc.trial_ends_at = _now() + timedelta(days=days or settings.billing_trial_days)
    acc.billing_plan = acc.billing_plan or settings.billing_trial_plan


def add_month(ts: datetime) -> datetime:
    month = ts.month + 1
    year = ts.year + (month > 12)
    month = (month - 1) % 12 + 1
    for day in (ts.day, 30, 29, 28):
        try:
            return ts.replace(year=year, month=month, day=day)
        except ValueError:
            continue
    return ts + timedelta(days=30)


PAID_STATUSES = ("RECEIVED", "CONFIRMED", "RECEIVED_IN_CASH")
# Ordem de vida de uma cobrança: aviso atrasado ou repetido não volta o status para trás
_PAYMENT_RANK = {
    "PENDING": 0, "AWAITING_RISK_ANALYSIS": 0, "OVERDUE": 1, "CONFIRMED": 2, "RECEIVED": 3, "RECEIVED_IN_CASH": 3,
    "REFUND_REQUESTED": 4, "REFUND_IN_PROGRESS": 4, "CHARGEBACK_REQUESTED": 4, "CHARGEBACK_DISPUTE": 4,
    "AWAITING_CHARGEBACK_REVERSAL": 4, "DUNNING_REQUESTED": 4, "DUNNING_RECEIVED": 4,
    "REFUNDED": 5, "DELETED": 5,
}
_EVENT_STATUS = {
    "PAYMENT_CREATED": "PENDING", "PAYMENT_OVERDUE": "OVERDUE", "PAYMENT_CONFIRMED": "CONFIRMED",
    "PAYMENT_RECEIVED": "RECEIVED", "PAYMENT_REFUNDED": "REFUNDED", "PAYMENT_DELETED": "DELETED",
}


def _asaas_date(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


async def payment_owner(db: AsyncSession, payment: dict) -> tuple[str | None, str]:
    """Conta e tipo de uma cobrança do Asaas: pacote de IA, mensalidade ou outra."""
    from app.models.billing import AIPackPurchase

    pid = payment.get("id")
    if pid:
        pack = (await db.execute(
            select(AIPackPurchase.account_id).where(AIPackPurchase.asaas_payment_id == pid)
        )).scalar_one_or_none()
        if pack:
            return pack, "ai_pack"
    from app.models.billing import SubAccountOrder

    sub_id = payment.get("subscription")
    if sub_id:
        order = (await db.execute(
            select(SubAccountOrder).where(SubAccountOrder.asaas_subscription_id == sub_id).limit(1)
        )).scalar_one_or_none()
        if order:
            return order.account_id or order.parent_account_id, "sub_account"
    kind = "subscription" if sub_id else "other"
    for column, value in ((Account.asaas_subscription_id, payment.get("subscription")),
                          (Account.asaas_customer_id, payment.get("customer")),
                          (Account.id, payment.get("externalReference"))):
        if value:
            acc_id = (await db.execute(select(Account.id).where(column == value).limit(1))).scalar_one_or_none()
            if acc_id:
                return acc_id, kind
    return None, kind


async def record_payment(db: AsyncSession, payment: dict, *, event: str | None = None,
                         account_id: str | None = None, kind: str | None = None):
    """Grava ou atualiza a cobrança no histórico (uma linha por cobrança do Asaas)."""
    from app.models.billing import BillingPayment

    pid = payment.get("id")
    if not pid:
        return None
    row = (await db.execute(
        select(BillingPayment).where(BillingPayment.asaas_payment_id == pid)
    )).scalar_one_or_none()
    if row is None:
        row = BillingPayment(asaas_payment_id=pid, kind=kind or "other")
        db.add(row)
    status = (payment.get("status") or "").upper() or _EVENT_STATUS.get(event or "")
    if payment.get("deleted") or event == "PAYMENT_DELETED":
        status = "DELETED"
    if status and _PAYMENT_RANK.get(status, 0) >= _PAYMENT_RANK.get(row.status or "", -1):
        row.status = status
    row.account_id = account_id or row.account_id
    if kind and (row.kind in (None, "other") or kind == "ai_pack"):
        row.kind = kind
    for attr, key in (("value", "value"), ("net_value", "netValue"), ("billing_type", "billingType"),
                      ("invoice_url", "invoiceUrl")):
        if payment.get(key) is not None:
            setattr(row, attr, payment[key])
    if payment.get("description"):
        row.description = str(payment["description"])[:255]
    row.due_date = _asaas_date(payment.get("dueDate")) or row.due_date
    row.paid_on = (_asaas_date(payment.get("clientPaymentDate")) or _asaas_date(payment.get("paymentDate"))
                   or _asaas_date(payment.get("confirmedDate")) or row.paid_on)
    if event == CARD_REFUSED_EVENT:
        row.card_refused = True
    if event:
        row.last_event = event
    await db.flush()
    return row


def card_label(payment: dict) -> str | None:
    """Bandeira e final do cartão que pagou ("VISA •••• 1234"), se o Asaas mandou."""
    card = payment.get("creditCard") or {}
    number = str(card.get("creditCardNumber") or "")[-4:]
    if not number:
        return None
    brand = str(card.get("creditCardBrand") or "").upper()
    return f"{brand} •••• {number}".strip()[:40]


def payment_method_of(row) -> str | None:
    """Forma de pagamento para o histórico: CREDIT_CARD, PIX, PIX_AUTOMATIC, BOLETO ou a que o Asaas mandou."""
    if row.pix_automatic:
        return "PIX_AUTOMATIC"
    if row.billing_type in (None, "UNDEFINED"):
        return None
    return row.billing_type


PIX_AUTO_OFFERED = "CREATED"
PIX_AUTO_ACTIVE = "ACTIVE"
PIX_AUTO_DISABLED = "DISABLED"
_PIX_AUTO_RANK = {"CREATED": 0, "ACTIVE": 1, "CANCELLED": 2, "EXPIRED": 2, "REFUSED": 2}
_PIX_AUTO_EVENTS = {
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CREATED": "CREATED",
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED": "ACTIVE",
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CANCELLED": "CANCELLED",
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_EXPIRED": "EXPIRED",
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_REFUSED": "REFUSED",
}


def pix_auto_from_subscription(acc: Account, subscription: dict) -> None:
    """Assinatura nova: o Asaas oferece o Pix Automático na primeira cobrança (OPTIONAL) ou não."""
    acc.pix_auto_id = None
    offered = subscription.get("pixAutomaticAuthorizationMode") == "OPTIONAL"
    acc.pix_auto_status = PIX_AUTO_OFFERED if offered else PIX_AUTO_DISABLED


def apply_pix_authorization(acc: Account, auth: dict, event: str | None = None) -> bool:
    """Atualiza o Pix Automático da conta. Ignora autorização de outra assinatura e evento fora de ordem."""
    sub_id = auth.get("subscriptionId")
    auth_id = auth.get("id")
    if sub_id and sub_id != acc.asaas_subscription_id:
        return False
    if not sub_id and acc.pix_auto_id and auth_id and auth_id != acc.pix_auto_id:
        return False
    status = auth.get("status") or _PIX_AUTO_EVENTS.get(event or "")
    if status not in _PIX_AUTO_RANK:
        return False
    same = auth_id is not None and auth_id == acc.pix_auto_id
    if same and _PIX_AUTO_RANK[status] < _PIX_AUTO_RANK.get(acc.pix_auto_status or "", -1):
        return False
    acc.pix_auto_id = auth_id or acc.pix_auto_id
    acc.pix_auto_status = status
    return True


def apply_paid(acc: Account, due_date: str | None, payment_id: str | None = None) -> None:
    """Pagamento confirmado: libera até um mês depois do vencimento (idempotente)."""
    try:
        due = datetime.fromisoformat(due_date).replace(tzinfo=timezone.utc) if due_date else _now()
    except ValueError:
        due = _now()
    until = add_month(due).replace(hour=23, minute=59, second=59)
    current = _aware(acc.paid_until)
    if current is None or until > current:
        acc.paid_until = until
    if acc.billing_status != STATUS_COURTESY:
        acc.billing_status = STATUS_ACTIVE
    if payment_id and acc.pending_payment_id == payment_id:
        acc.pending_payment_id = None


def summary(access: Access, acc: Account | None, plan: Plan | None) -> dict:
    days_left = None
    if access.until is not None:
        days_left = max(0, (access.until - _now()).days)
    return {
        "status": access.status,
        "allowed": access.allowed,
        "enforced": settings.billing_enforced,
        "until": access.until.isoformat() if access.until else None,
        "days_left": days_left,
        "plan": plan.code if plan else access.plan_code,
        "plan_name": plan.name if plan else None,
        "subscribed": bool(acc and acc.asaas_subscription_id),
        "has_pending_payment": bool(acc and acc.pending_payment_id),
        "payment_method": (acc.payment_method or METHOD_PIX) if acc and acc.asaas_subscription_id else None,
    }
