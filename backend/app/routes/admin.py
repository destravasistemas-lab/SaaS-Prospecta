"""
Painel Super Admin — aprovação de cadastros e módulos de QUALQUER conta do sistema.

Acesso restrito a `is_super_admin` (emails em SUPER_ADMIN_EMAILS). Enquanto a
env estiver vazia, ninguém entra (seguro por padrão) — basta adicionar os
emails de vocês para liberar.
"""
import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.core.modules import is_super_admin, AVAILABLE_MODULES
from app.models.account import Account, APPROVAL_APPROVED, APPROVAL_PENDING, APPROVAL_REJECTED
from app.models.user import User
from app.services.email_service import send_account_approved_email
from app.services import billing
from app.models.billing import Plan
from app.routes.billing import PlanOut, plan_out

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin", tags=["super-admin"])


def _require_super_admin(current_user: User = Depends(get_current_user)) -> User:
    if not is_super_admin(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Acesso restrito.")
    return current_user


class TenantOut(BaseModel):
    id: str
    brand_name: str | None
    plan_type: str | None
    parent_account_id: str | None
    blocked_modules: list[str] = Field(default_factory=list)
    user_count: int = 0
    approval_status: str = APPROVAL_APPROVED
    owner_email: str | None = None
    owner_name: str | None = None
    created_at: datetime | None = None
    billing: dict = Field(default_factory=dict)


def _tenant_out(a: Account, user_count: int) -> TenantOut:
    access = billing.compute_access(a)
    return TenantOut(
        billing={**billing.summary(access, a, None), "note": a.billing_note,
                 "trial_ends_at": a.trial_ends_at.isoformat() if a.trial_ends_at else None,
                 "paid_until": a.paid_until.isoformat() if a.paid_until else None},
        id=a.id, brand_name=a.brand_name, plan_type=a.plan_type,
        parent_account_id=a.parent_account_id,
        blocked_modules=list(a.blocked_modules or []), user_count=user_count,
        approval_status=a.approval_status or APPROVAL_APPROVED,
        owner_email=a.customer_email, owner_name=a.customer_name, created_at=a.created_at,
    )


class ApprovalRequest(BaseModel):
    approved: bool


class TenantModulesRequest(BaseModel):
    blocked_modules: list[str] = Field(default_factory=list)


@router.get("/modules-catalog")
async def modules_catalog(_: User = Depends(_require_super_admin)):
    """Catálogo de módulos disponíveis (chave → descrição)."""
    return AVAILABLE_MODULES


@router.get("/tenants", response_model=list[TenantOut])
async def list_tenants(
    _: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """Lista TODAS as contas do sistema com seus módulos bloqueados."""
    counts = dict(
        (await db.execute(
            select(User.tenant_id, func.count(User.id)).group_by(User.tenant_id)
        )).all()
    )
    result = await db.execute(select(Account).order_by(Account.created_at.desc()))
    accounts = result.scalars().all()
    # Pendentes primeiro: são o que o super admin precisa resolver.
    accounts = sorted(accounts, key=lambda a: a.approval_status != APPROVAL_PENDING)
    return [_tenant_out(a, int(counts.get(a.id, 0))) for a in accounts]


@router.post("/tenants/{account_id}/approval", response_model=TenantOut)
async def set_tenant_approval(
    account_id: str,
    body: ApprovalRequest,
    admin: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """Libera ou recusa o acesso de um cadastro. As empresas-filhas seguem a conta-mãe."""
    account = (await db.execute(select(Account).where(Account.id == account_id))).scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="Conta não encontrada.")

    was_approved = account.approval_status == APPROVAL_APPROVED
    account.approval_status = APPROVAL_APPROVED if body.approved else APPROVAL_REJECTED
    if body.approved and not was_approved and account.billing_status is None and account.plan_type != "dependente":
        billing.start_trial(account)
    account.approved_at = datetime.now(timezone.utc) if body.approved else None
    children = (await db.execute(select(Account).where(Account.parent_account_id == account_id))).scalars().all()
    for child in children:
        child.approval_status = account.approval_status
        child.approved_at = account.approved_at
    await db.flush()
    logger.info("Super admin %s %s a conta %s", admin.username,
                "aprovou" if body.approved else "recusou", account_id)

    if body.approved and not was_approved and account.customer_email:
        await send_account_approved_email(account.customer_email, account.customer_name or account.brand_name)

    count = (await db.execute(
        select(func.count(User.id)).where(User.tenant_id == account_id)
    )).scalar() or 0
    return _tenant_out(account, int(count))


@router.put("/tenants/{account_id}/modules", response_model=TenantOut)
async def set_tenant_modules(
    account_id: str,
    body: TenantModulesRequest,
    admin: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """Define os módulos bloqueados de qualquer conta."""
    result = await db.execute(select(Account).where(Account.id == account_id))
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="Conta não encontrada.")

    account.blocked_modules = sorted({m for m in body.blocked_modules if m in AVAILABLE_MODULES})
    await db.flush()
    logger.info("Super admin %s alterou módulos da conta %s: bloqueados=%s",
                admin.username, account_id, account.blocked_modules)

    count = (await db.execute(
        select(func.count(User.id)).where(User.tenant_id == account_id)
    )).scalar() or 0
    return _tenant_out(account, int(count))



class BillingAction(BaseModel):
    action: Literal["courtesy", "end_courtesy", "trial", "plan"]
    until: date | None = None
    days: int | None = Field(default=None, ge=1, le=365)
    plan: str | None = None
    note: str | None = Field(default=None, max_length=500)


@router.post("/tenants/{account_id}/billing", response_model=TenantOut)
async def set_tenant_billing(
    account_id: str,
    body: BillingAction,
    admin: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    courtesy: libera sem cobrança até `until` (vazio = sem prazo).
    end_courtesy: encerra a cortesia (vale o que estiver pago ou em teste).
    trial: dá/estende o teste grátis por `days` dias a partir de hoje.
    plan: muda o plano (limites e módulos) sem mexer no pagamento.
    """
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Conta não encontrada.")
    if body.plan is not None:
        if await db.get(Plan, body.plan) is None:
            raise HTTPException(status_code=404, detail="Plano não encontrado.")
        account.billing_plan = body.plan
    if body.action == "courtesy":
        account.billing_status = billing.STATUS_COURTESY
        account.courtesy_until = (
            datetime.combine(body.until, time(23, 59, 59), tzinfo=timezone.utc) if body.until else None
        )
    elif body.action == "end_courtesy":
        account.courtesy_until = None
        account.billing_status = billing.STATUS_ACTIVE if account.paid_until else billing.STATUS_TRIAL
    elif body.action == "trial":
        billing.start_trial(account, body.days)
        account.courtesy_until = None
    if body.note is not None:
        account.billing_note = body.note.strip() or None
    await db.flush()
    logger.info("Super admin %s mudou a cobrança da conta %s: %s", admin.username, account_id, body.action)
    count = (await db.execute(select(func.count(User.id)).where(User.tenant_id == account_id))).scalar() or 0
    return _tenant_out(account, int(count))


class PlanIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    price_cents: int = Field(..., ge=0, le=100_000_000)
    limits: dict[str, int | None] = Field(default_factory=dict)
    modules: list[str] = Field(default_factory=list)
    extras: list[str] = Field(default_factory=list, max_length=12)
    highlight: bool = False
    active: bool = True
    sort: int = 0
    audience: Literal["company", "sub_account", "internal"] = "company"


class AdminPlanOut(PlanOut):
    active: bool = True
    sort: int = 0


@router.get("/plans", response_model=list[AdminPlanOut])
async def admin_list_plans(_: User = Depends(_require_super_admin), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Plan).order_by(Plan.sort, Plan.price_cents))).scalars().all()
    return [AdminPlanOut(**plan_out(p).model_dump(), active=p.active, sort=p.sort) for p in rows]


@router.put("/plans/{code}", response_model=AdminPlanOut)
async def admin_save_plan(
    code: str,
    body: PlanIn,
    admin: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """Cria ou edita um plano. O preço novo vale para as próximas assinaturas."""
    if not code.isidentifier() or len(code) > 30:
        raise HTTPException(status_code=422, detail="Código inválido: use letras, números e _.")
    plan = await db.get(Plan, code)
    if plan is None:
        plan = Plan(code=code)
        db.add(plan)
    plan.name = body.name.strip()
    plan.description = (body.description or "").strip() or None
    plan.price_cents = body.price_cents
    plan.limits = {k: v for k, v in body.limits.items()
                   if k in ("users", "clients", "ai_tokens", *billing.CONTENT_LIMITS)}
    plan.modules = [m for m in body.modules if m in billing.ALL_MODULES]
    plan.extras = [e.strip() for e in body.extras if e.strip()]
    plan.highlight = body.highlight
    plan.active = body.active
    plan.sort = body.sort
    plan.audience = body.audience
    await db.flush()
    logger.info("Super admin %s salvou o plano %s", admin.username, code)
    return AdminPlanOut(**plan_out(plan).model_dump(), active=plan.active, sort=plan.sort)


@router.get("/ai-usage")
async def admin_ai_usage(
    days: int = 30,
    _: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """Consumo da IA do Prospecta: custo estimado, 429, espera na fila e as contas que mais gastam."""
    from datetime import timedelta
    from app.core.config import settings
    from app.models.ai import AIUsageDay
    from app.services import ai_platform

    days = max(1, min(days, 90))
    since = datetime.now(timezone.utc).date() - timedelta(days=days - 1)
    rows = (await db.execute(select(AIUsageDay).where(AIUsageDay.day >= since))).scalars().all()

    def platform_cost(r) -> float:
        share = (r.platform_tokens or 0) / r.tokens if r.tokens else 0
        return ai_platform.cost_brl(int((r.input_tokens or 0) * share), int((r.output_tokens or 0) * share))

    per_account: dict[str, dict] = {}
    for r in rows:
        a = per_account.setdefault(r.account_id, {"tokens": 0, "platform_tokens": 0, "replies": 0, "fallbacks": 0,
                                                  "rate_limited": 0, "cost": 0.0})
        a["tokens"] += r.tokens or 0
        a["platform_tokens"] += r.platform_tokens or 0
        a["replies"] += r.messages or 0
        a["fallbacks"] += r.fallbacks or 0
        a["rate_limited"] += r.rate_limited or 0
        a["cost"] += platform_cost(r)
    names = dict((await db.execute(
        select(Account.id, Account.brand_name).where(Account.id.in_(list(per_account) or [""]))
    )).all())
    replies = sum(a["replies"] for a in per_account.values())
    top = sorted(per_account.items(), key=lambda kv: kv[1]["platform_tokens"], reverse=True)[:20]
    return {
        "days": days,
        "keys": len(ai_platform.platform_keys()),
        "limits": {"key_rpm": settings.ai_key_rpm, "account_rpm": settings.ai_account_rpm,
                   "slot_wait_seconds": settings.ai_slot_wait_seconds,
                   "tokens_per_conversation": settings.ai_tokens_per_conversation},
        "totals": {
            "replies": replies,
            "fallbacks": sum(a["fallbacks"] for a in per_account.values()),
            "rate_limited": sum(a["rate_limited"] for a in per_account.values()),
            "platform_tokens": sum(a["platform_tokens"] for a in per_account.values()),
            "cost_brl": round(sum(a["cost"] for a in per_account.values()), 2),
            "avg_wait_ms": int(sum(r.queue_wait_ms or 0 for r in rows) / replies) if replies else 0,
        },
        "accounts": [
            {"account_id": aid, "name": names.get(aid) or aid, **{k: (round(v, 2) if k == "cost" else v) for k, v in a.items()},
             "conversations": ai_platform.tokens_to_conversations(a["platform_tokens"])}
            for aid, a in top
        ],
    }


# ---------------------------------------------------------------------------
# Histórico de pagamentos (Asaas)
# ---------------------------------------------------------------------------

_PAYMENT_GROUPS = {
    "paid": billing.PAID_STATUSES,
    "pending": ("PENDING", "AWAITING_RISK_ANALYSIS"),
    "overdue": ("OVERDUE",),
    "refunded": ("REFUNDED", "REFUND_REQUESTED", "REFUND_IN_PROGRESS", "CHARGEBACK_REQUESTED",
                 "CHARGEBACK_DISPUTE", "AWAITING_CHARGEBACK_REVERSAL"),
    "canceled": ("DELETED",),
}
_BRT = timezone(timedelta(hours=-3))  # Brasília, sem horário de verão


@router.get("/payments")
async def admin_payments(
    status_group: Literal["paid", "pending", "overdue", "refunded", "canceled", "card_refused"] | None = None,
    kind: Literal["subscription", "sub_account", "ai_pack", "other"] | None = None,
    account_id: str | None = None,
    limit: int = 100,
    offset: int = 0,
    _: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """Cobranças do Asaas (mensalidades, pacotes de IA e avulsas), com o resumo do mês."""
    from app.models.billing import BillingPayment

    filters = []
    if status_group == "card_refused":
        # Recusas ainda sem pagamento: quem precisa trocar o cartão
        filters += [BillingPayment.card_refused.is_(True), BillingPayment.status.not_in(billing.PAID_STATUSES)]
    elif status_group:
        filters.append(BillingPayment.status.in_(_PAYMENT_GROUPS[status_group]))
    if kind:
        filters.append(BillingPayment.kind == kind)
    if account_id:
        filters.append(BillingPayment.account_id == account_id)
    total = (await db.execute(select(func.count()).select_from(BillingPayment).where(*filters))).scalar() or 0
    rows = (await db.execute(
        select(BillingPayment).where(*filters)
        .order_by(func.coalesce(BillingPayment.paid_on, BillingPayment.due_date).desc().nulls_last(),
                  BillingPayment.created_at.desc())
        .limit(max(1, min(limit, 200))).offset(max(0, offset))
    )).scalars().all()
    ids = {r.account_id for r in rows if r.account_id}
    names = dict((await db.execute(
        select(Account.id, Account.brand_name).where(Account.id.in_(list(ids) or [""]))
    )).all())

    month_start = datetime.now(_BRT).date().replace(day=1)

    async def _sum(*where) -> float:
        value = (await db.execute(select(func.coalesce(func.sum(BillingPayment.value), 0)).where(*where))).scalar()
        return round(float(value or 0), 2)

    return {
        "month": month_start.isoformat(),
        "summary": {
            "received_month": await _sum(BillingPayment.status.in_(_PAYMENT_GROUPS["paid"]),
                                         BillingPayment.paid_on >= month_start),
            "pending": await _sum(BillingPayment.status.in_(_PAYMENT_GROUPS["pending"])),
            "overdue": await _sum(BillingPayment.status.in_(_PAYMENT_GROUPS["overdue"])),
        },
        "total": total,
        "items": [{
            "id": r.id, "asaas_payment_id": r.asaas_payment_id, "account_id": r.account_id,
            "account_name": names.get(r.account_id) if r.account_id else None,
            "kind": r.kind, "value": r.value, "net_value": r.net_value, "billing_type": r.billing_type,
            "status": r.status, "due_date": r.due_date.isoformat() if r.due_date else None,
            "paid_on": r.paid_on.isoformat() if r.paid_on else None, "invoice_url": r.invoice_url,
            "description": r.description, "last_event": r.last_event,
            "method": billing.payment_method_of(r), "card_refused": bool(r.card_refused),
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        } for r in rows],
    }


@router.post("/payments/sync")
async def admin_payments_sync(
    admin: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """Traz do Asaas as cobranças (até 1.000 mais recentes) para o histórico. Não muda planos nem acessos."""
    from app.core.config import settings
    from app.services.asaas_service import asaas_service

    if not settings.asaas_api_key:
        raise HTTPException(503, "O Asaas não está configurado (ASAAS_API_KEY).")
    seen, offset = 0, 0
    try:
        for _page in range(10):
            page = await asaas_service.list_payments(offset=offset, limit=100)
            data = page.get("data") or []
            for payment in data:
                owner, kind = await billing.payment_owner(db, payment)
                await billing.record_payment(db, payment, account_id=owner, kind=kind)
            seen += len(data)
            if not page.get("hasMore") or not data:
                break
            offset += len(data)
    except Exception as exc:
        logger.warning("Sincronização de pagamentos com o Asaas falhou: %s", exc)
        raise HTTPException(502, "Não foi possível falar com o Asaas agora. Tente de novo.")
    logger.info("Super admin %s sincronizou %d cobranças do Asaas", admin.username, seen)
    return {"synced": seen}
