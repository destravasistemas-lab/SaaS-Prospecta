import uuid
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select, and_
from app.core.i18n import t

from app.core.database import get_db
from app.core.security import get_current_user, hash_password
from app.models.account import Account
from app.models.user import User
from app.models.subscription import Subscription, SubscriptionStatus, SubscriptionPlan
from app.models.client_assignment import ClientAssignment
from app.models.billing import Plan, SubAccountOrder
from app.models.meta_connection import MetaConnection, PROVIDER_WHATSAPP
from app.services import billing, sub_accounts

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth/clients", tags=["clients"])


class ClientCreateRequest(BaseModel):
    brand_name: str = Field(..., min_length=2, max_length=255)
    username: str = Field(..., min_length=3, max_length=100)
    password: str = Field(..., min_length=6)
    full_name: str | None = None
    # Email do dono da empresa — recebe o link de verificação (Resend).
    # O login do dono só funciona depois de verificar.
    email: str = Field(..., min_length=5, max_length=255)
    # Plano de subconta (a agência paga antes de a subconta existir)
    plan: str | None = Field(default=None, max_length=30)
    # Dados de cobrança da agência, só na primeira compra (cadastro no Asaas)
    billing_name: str | None = Field(default=None, max_length=120)
    billing_document: str | None = Field(default=None, max_length=18)


class ClientOut(BaseModel):
    id: str
    brand_name: str
    username: str
    full_name: str | None
    is_active: bool
    plan: str = "free"
    plan_type: str = "dependente"
    email: str | None = None
    email_verified: bool = False
    blocked_modules: list[str] = Field(default_factory=list)
    created_at: datetime
    # Plano próprio da subconta (paga pela agência) e até quando está pago
    sub_plan: str | None = None
    sub_plan_name: str | None = None
    billing_status: str | None = None
    paid_until: datetime | None = None
    # Número de WhatsApp que a subconta usa (cada conta usa 1) e se a conexão está valendo
    whatsapp_number: str | None = None
    whatsapp_status: str | None = None

    class Config:
        from_attributes = True


async def _get_current_subscription_plan(
    account_id: str, db: AsyncSession
) -> str | None:
    """Get the current active plan for an account."""
    result = await db.execute(
        select(Subscription).where(
            and_(
                Subscription.account_id == account_id,
                Subscription.is_active == True,
                Subscription.status == SubscriptionStatus.CONFIRMED,
            )
        ).order_by(Subscription.created_at.desc())
    )
    sub = result.scalars().first()
    return sub.plan if sub else None


async def _require_agency_plan(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Ensure the user's tenant is an agency account (plan_type == 'agencia').

    Gated purely by account type, decoupled from the billing plan. Limits per
    plan (nº de clientes etc.) will be enforced later, in the pricing phase.
    """
    account_result = await db.execute(
        select(Account).where(Account.id == current_user.tenant_id)
    )
    account = account_result.scalar_one_or_none()
    if account and account.plan_type == "agencia":
        return account.plan_type

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Apenas contas do tipo Agência podem gerenciar clientes.",
    )


async def _sub_plan(db: AsyncSession, code: str | None) -> Plan:
    plan = await db.get(Plan, code) if code else None
    if plan is None or not plan.active or plan.audience != billing.AUDIENCE_SUB_ACCOUNT:
        raise HTTPException(422, t("Escolha um plano de subconta.", "Choose a sub-account plan."))
    return plan


@router.get("/plans")
async def sub_account_plans(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _plan: str = Depends(_require_agency_plan),
):
    """Planos de subconta à venda e se a agência ainda precisa informar CPF/CNPJ para a cobrança."""
    from app.core.config import settings
    from app.routes.billing import plan_out
    rows = (await db.execute(
        select(Plan).where(Plan.active.is_(True), Plan.audience == billing.AUDIENCE_SUB_ACCOUNT)
        .order_by(Plan.sort, Plan.price_cents)
    )).scalars().all()
    agency = await db.get(Account, current_user.tenant_id)
    return {
        "plans": [plan_out(p).model_dump() for p in rows],
        "pay_first": not is_super_admin(current_user),
        "payments_ready": bool(settings.asaas_api_key),
        "needs_billing_info": not (agency and agency.asaas_customer_id),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_client(
    body: ClientCreateRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _plan: str = Depends(_require_agency_plan),
):
    """Nova subconta. A agência paga antes: o pedido vira subconta quando o Asaas confirma o pagamento.

    O super admin cria direto, sem cobrança (cortesia, parceiros, testes).
    """
    if current_user.role != "admin":
        raise HTTPException(403, t("Só um admin da agência pode criar subcontas.", "Only an agency admin can create sub-accounts."))
    max_clients = await billing.seat_limit(db, current_user.tenant_id, "clients")
    if max_clients is not None:
        clients = (await db.execute(
            select(func.count(Account.id)).where(Account.parent_account_id == current_user.tenant_id,
                                                 Account.is_active.is_(True))
        )).scalar() or 0
        clients += (await db.execute(
            select(func.count(SubAccountOrder.id)).where(SubAccountOrder.parent_account_id == current_user.tenant_id,
                                                         SubAccountOrder.status == sub_accounts.PENDING)
        )).scalar() or 0
        if clients >= max_clients:
            raise HTTPException(status_code=403, detail={
                "code": "plan_limit", "message": t(
                    f"Seu plano permite até {max_clients} empresas clientes. Troque de plano para adicionar mais.",
                    f"Your plan allows up to {max_clients} client companies. Change plans to add more.",
                ),
            })

    # Check username uniqueness (inclui pedidos esperando pagamento)
    if await sub_accounts.username_taken(db, body.username):
        raise HTTPException(status_code=400, detail="Username já em uso.")

    email = body.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=422, detail="Email do dono inválido.")

    if not is_super_admin(current_user):
        response.status_code = status.HTTP_202_ACCEPTED
        return {"status": "pending_payment", "order": await _start_order(db, current_user, body, email)}

    # Create sub-account linked to the agency.
    # Empresa gerenciada nasce como "dependente": marcada como filha da
    # agência, sem página de Clientes, e com os módulos controláveis pela mãe.
    client_account = Account(
        id=str(uuid.uuid4()),
        brand_name=body.brand_name,
        parent_account_id=current_user.tenant_id,
        plan_type="dependente",
        customer_email=email,
        customer_name=body.full_name,
        blocked_modules=[],
        is_active=True,
    )
    db.add(client_account)
    await db.flush()

    # Dono da empresa-filha: só loga depois de verificar o email (Resend)
    verification_token = str(uuid.uuid4()) + str(uuid.uuid4()).replace("-", "")
    user = User(
        id=str(uuid.uuid4()),
        tenant_id=client_account.id,
        username=body.username,
        password_hash=hash_password(body.password),
        full_name=body.full_name,
        role="admin",
        is_verified=False,
        verification_token=verification_token,
    )
    db.add(user)
    await db.flush()

    # Envia o link de verificação para o email do dono (não bloqueante)
    try:
        from app.services.email_service import send_verification_email
        await send_verification_email(email, verification_token, body.full_name or body.brand_name)
    except Exception as exc:
        logger.warning("Falha ao enviar email de verificação do cliente %s: %s", client_account.id, exc)

    # Create free subscription for the client
    sub = Subscription(
        account_id=client_account.id,
        plan=SubscriptionPlan.FREE,
        value=0.0,
        status=SubscriptionStatus.CONFIRMED,
        is_active=True,
        auto_renew=True,
        confirmed_at=datetime.now(timezone.utc),
    )
    db.add(sub)
    await db.commit()

    logger.info(
        "Agency %s created client account %s (user: %s)",
        current_user.tenant_id,
        client_account.id,
        body.username,
    )

    return {"status": "created", "client": ClientOut(
        id=client_account.id,
        brand_name=client_account.brand_name,
        username=body.username,
        full_name=body.full_name,
        is_active=True,
        plan="free",
        plan_type="dependente",
        email=email,
        email_verified=False,
        blocked_modules=[],
        created_at=client_account.created_at,
    ).model_dump(mode="json")}


async def _start_order(db: AsyncSession, current_user: User, body: ClientCreateRequest, email: str) -> dict:
    """Cria a assinatura da subconta no Asaas (no cadastro da agência) e guarda o pedido."""
    import re
    from app.core.config import settings
    from app.services.asaas_service import asaas_service

    if not settings.asaas_api_key:
        raise HTTPException(503, t("O pagamento ainda não está configurado. Fale com o suporte.",
                                   "Payments are not set up yet. Contact support."))
    plan = await _sub_plan(db, body.plan)
    agency = await db.get(Account, current_user.tenant_id)
    order_id = str(uuid.uuid4())
    try:
        if not agency.asaas_customer_id:
            document = re.sub(r"\D", "", body.billing_document or "")
            if len(document) not in (11, 14) or len((body.billing_name or "").strip()) < 2:
                raise HTTPException(422, t("Informe o nome e o CPF ou CNPJ de quem paga.",
                                           "Enter the payer's name and CPF or CNPJ."))
            customer = await asaas_service.create_customer(
                name=body.billing_name.strip(), email=agency.customer_email or current_user.username, cpf_cnpj=document,
            )
            agency.asaas_customer_id = customer.get("id")
        today = datetime.now(timezone.utc).date().isoformat()
        sub = await asaas_service.create_subscription(
            agency.asaas_customer_id, plan.price_cents / 100, today,
            f"Prospecta — subconta {body.brand_name.strip()} ({plan.name})", external_reference=f"suborder:{order_id}",
        )
        payments = await asaas_service.subscription_payments(sub.get("id"))
        first = next((p for p in payments if p.get("status") in ("PENDING", "OVERDUE")), payments[0] if payments else None)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Cobrança da subconta não criada no Asaas (agência %s): %s", agency.id, exc)
        raise HTTPException(502, t("Não foi possível gerar a cobrança agora. Tente de novo em instantes.",
                                   "Could not create the charge right now. Try again shortly."))

    order = SubAccountOrder(
        id=order_id, parent_account_id=agency.id, plan_code=plan.code, brand_name=body.brand_name.strip(),
        full_name=(body.full_name or "").strip() or None, email=email, username=body.username,
        password_hash=hash_password(body.password), asaas_subscription_id=sub.get("id"),
        asaas_payment_id=(first or {}).get("id"),
    )
    db.add(order)
    qr = None
    if first:
        await billing.record_payment(db, first, account_id=agency.id, kind="sub_account")
        try:
            qr = await asaas_service.get_pix_qr(first["id"])
        except Exception:
            pass
    await db.flush()
    logger.info("Pedido de subconta %s (plano %s) da agência %s aguardando pagamento", order.id, plan.code, agency.id)
    return sub_accounts.order_view(order, plan, first, qr)


@router.get("/orders")
async def list_orders(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _plan: str = Depends(_require_agency_plan),
):
    """Subcontas pedidas que ainda esperam pagamento (ou que deram problema)."""
    rows = (await db.execute(
        select(SubAccountOrder).where(SubAccountOrder.parent_account_id == current_user.tenant_id,
                                      SubAccountOrder.status.in_((sub_accounts.PENDING, sub_accounts.FAILED)))
        .order_by(SubAccountOrder.created_at.desc())
    )).scalars().all()
    plans = {p.code: p for p in (await db.execute(select(Plan))).scalars().all()}
    return [sub_accounts.order_view(o, plans.get(o.plan_code)) for o in rows]


async def _order_or_404(db: AsyncSession, order_id: str, tenant_id: str) -> SubAccountOrder:
    order = await db.get(SubAccountOrder, order_id)
    if order is None or order.parent_account_id != tenant_id:
        raise HTTPException(404, t("Pedido não encontrado.", "Order not found."))
    return order


@router.get("/orders/{order_id}")
async def get_order(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _plan: str = Depends(_require_agency_plan),
):
    """Situação do pedido. Enquanto espera, confere no Asaas se já foi pago (caso o webhook atrase)."""
    from app.core.config import settings
    from app.services.asaas_service import asaas_service

    order = await _order_or_404(db, order_id, current_user.tenant_id)
    plan = await db.get(Plan, order.plan_code)
    payment = qr = None
    if order.status == sub_accounts.PENDING and order.asaas_payment_id and settings.asaas_api_key:
        try:
            payment = await asaas_service.get_payment(order.asaas_payment_id)
            await billing.record_payment(db, payment, account_id=order.parent_account_id, kind="sub_account")
            if payment.get("status") in billing.PAID_STATUSES:
                await sub_accounts.fulfill_order(db, order, payment)
            elif payment.get("status") in ("REFUNDED", "DELETED") or payment.get("deleted"):
                order.status = sub_accounts.CANCELED
            else:
                qr = await asaas_service.get_pix_qr(order.asaas_payment_id)
        except Exception as exc:
            logger.warning("Pedido de subconta %s: Asaas indisponível: %s", order.id, exc)
    await db.flush()
    return sub_accounts.order_view(order, plan, payment, qr)


@router.delete("/orders/{order_id}", status_code=204)
async def cancel_order(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _plan: str = Depends(_require_agency_plan),
):
    """Desiste do pedido: cancela a cobrança no Asaas e libera o login escolhido."""
    from app.services.asaas_service import asaas_service

    order = await _order_or_404(db, order_id, current_user.tenant_id)
    if order.status != sub_accounts.PENDING:
        raise HTTPException(409, t("Este pedido já foi pago ou encerrado.", "This order was already paid or closed."))
    if order.asaas_subscription_id:
        try:
            await asaas_service.cancel_subscription(order.asaas_subscription_id)
        except Exception as exc:
            logger.warning("Assinatura do pedido %s não cancelada no Asaas: %s", order.id, exc)
    order.status = sub_accounts.CANCELED
    await db.flush()


@router.get("", response_model=list[ClientOut])
async def list_clients(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _plan: str = Depends(_require_agency_plan),
):
    """List all sub-accounts (clients) managed by the agency.

    Admins veem todas; membros não-admin só veem as empresas atribuídas.
    """
    q = select(Account).where(
        Account.parent_account_id == current_user.tenant_id
    ).order_by(Account.created_at.desc())

    if current_user.role != "admin":
        assigned = select(ClientAssignment.client_account_id).where(
            ClientAssignment.user_id == current_user.id
        )
        q = q.where(Account.id.in_(assigned))

    result = await db.execute(q)
    accounts = result.scalars().all()
    plan_names = dict((await db.execute(select(Plan.code, Plan.name))).all())
    wpp = {
        c.account_id: c for c in (await db.execute(
            select(MetaConnection).where(
                MetaConnection.provider == PROVIDER_WHATSAPP,
                MetaConnection.account_id.in_([a.id for a in accounts]),
            )
        )).scalars().all()
    } if accounts else {}

    clients_out = []
    for acc in accounts:
        user_result = await db.execute(
            select(User).where(
                User.tenant_id == acc.id, User.role == "admin"
            ).limit(1)
        )
        admin_user = user_result.scalar_one_or_none()
        plan = await _get_current_subscription_plan(acc.id, db)

        clients_out.append(
            ClientOut(
                id=acc.id,
                brand_name=acc.brand_name,
                username=admin_user.username if admin_user else "—",
                full_name=admin_user.full_name if admin_user else None,
                is_active=acc.is_active,
                plan=plan or "free",
                plan_type=acc.plan_type,
                email=acc.customer_email,
                email_verified=bool(admin_user and admin_user.is_verified),
                blocked_modules=list(acc.blocked_modules or []),
                created_at=acc.created_at,
                sub_plan=acc.billing_plan,
                sub_plan_name=plan_names.get(acc.billing_plan) if acc.billing_plan else None,
                billing_status=billing.compute_access(acc).status if acc.billing_plan else None,
                paid_until=acc.paid_until,
                whatsapp_number=wpp[acc.id].phone_number if acc.id in wpp else None,
                whatsapp_status=wpp[acc.id].status if acc.id in wpp else None,
            )
        )

    return clients_out


@router.post("/{client_id}/impersonate")
async def impersonate_client(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _plan: str = Depends(_require_agency_plan),
):
    """Generate a token for the agency to access the client's account."""
    result = await db.execute(
        select(Account).where(
            and_(
                Account.id == client_id,
                Account.parent_account_id == current_user.tenant_id,
            )
        )
    )
    client_account = result.scalar_one_or_none()
    if not client_account:
        raise HTTPException(status_code=404, detail="Cliente não encontrado.")

    # Acesso restrito: membro não-admin só acessa empresas atribuídas a ele
    if current_user.role != "admin":
        assigned = await db.execute(
            select(ClientAssignment).where(
                ClientAssignment.user_id == current_user.id,
                ClientAssignment.client_account_id == client_id,
            )
        )
        if not assigned.scalar_one_or_none():
            raise HTTPException(
                status_code=403,
                detail="Você não tem acesso a esta empresa. Peça ao admin para atribuí-la a você.",
            )

    result = await db.execute(
        select(User).where(
            User.tenant_id == client_account.id, User.role == "admin"
        ).limit(1)
    )
    target_user = result.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuário do cliente não encontrado.")

    from app.core.security import create_access_token, create_refresh_token

    return {
        "access_token": create_access_token(target_user.id, target_user.tenant_id, "agent"),
        "refresh_token": create_refresh_token(target_user.id, target_user.tenant_id),
        "token_type": "bearer",
        "user_id": target_user.id,
        "tenant_id": target_user.tenant_id,
        "role": "agent",
        "client_brand_name": client_account.brand_name,
    }


@router.delete("/{client_id}", status_code=204)
async def delete_client(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _plan: str = Depends(_require_agency_plan),
):
    """Deactivate a client account."""
    result = await db.execute(
        select(Account).where(
            and_(
                Account.id == client_id,
                Account.parent_account_id == current_user.tenant_id,
            )
        )
    )
    client_account = result.scalar_one_or_none()
    if not client_account:
        raise HTTPException(status_code=404, detail="Cliente não encontrado.")

    if client_account.asaas_subscription_id:
        from app.services.asaas_service import asaas_service
        try:
            await asaas_service.cancel_subscription(client_account.asaas_subscription_id)
        except Exception as exc:
            logger.warning("Assinatura da subconta %s não cancelada no Asaas: %s", client_id, exc)
        client_account.billing_status = billing.STATUS_CANCELED
    client_account.is_active = False
    await db.commit()
    logger.info("Agency %s deactivated client %s", current_user.tenant_id, client_id)


# ---------------------------------------------------------------------------
# Módulos — a agência-mãe bloqueia módulos das empresas dependentes;
# o super admin (SUPER_ADMIN_EMAILS) faz o mesmo com qualquer conta
# ---------------------------------------------------------------------------

from app.core.modules import AVAILABLE_MODULES, is_super_admin


class ModulesUpdateRequest(BaseModel):
    blocked_modules: list[str] = Field(default_factory=list)


async def _get_manageable_account(
    account_id: str, current_user: User, db: AsyncSession
) -> Account:
    """Conta que o usuário pode gerenciar: super admin → qualquer; agência
    (admin) → apenas as empresas-filhas dela."""
    result = await db.execute(select(Account).where(Account.id == account_id))
    target = result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="Conta não encontrada.")

    if is_super_admin(current_user):
        return target

    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Apenas admins podem gerenciar módulos.")
    if target.parent_account_id != current_user.tenant_id:
        raise HTTPException(status_code=403, detail="Esta empresa não pertence à sua agência.")
    return target


@router.get("/{client_id}/modules")
async def get_client_modules(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    target = await _get_manageable_account(client_id, current_user, db)
    return {
        "account_id": target.id,
        "brand_name": target.brand_name,
        "blocked_modules": list(target.blocked_modules or []),
        "available_modules": AVAILABLE_MODULES,
    }


@router.put("/{client_id}/modules")
async def update_client_modules(
    client_id: str,
    body: ModulesUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    target = await _get_manageable_account(client_id, current_user, db)

    invalid = set(body.blocked_modules) - set(AVAILABLE_MODULES)
    if invalid:
        raise HTTPException(status_code=422, detail=f"Módulos inválidos: {', '.join(sorted(invalid))}")

    target.blocked_modules = sorted(set(body.blocked_modules))
    await db.commit()
    logger.info("Usuário %s definiu módulos bloqueados de %s: %s",
                current_user.id, target.id, target.blocked_modules)
    return {"account_id": target.id, "blocked_modules": target.blocked_modules}


# ---------------------------------------------------------------------------
# Atribuições — quais empresas cada membro da agência pode acessar
# ---------------------------------------------------------------------------

class AssignmentsUpdateRequest(BaseModel):
    client_ids: list[str] = Field(default_factory=list)


async def _get_member_or_404(user_id: str, tenant_id: str, db: AsyncSession) -> User:
    result = await db.execute(
        select(User).where(User.id == user_id, User.tenant_id == tenant_id)
    )
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="Membro não encontrado neste tenant.")
    return member


@router.get("/assignments/{user_id}")
async def list_assignments(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _plan: str = Depends(_require_agency_plan),
):
    """Empresas atribuídas a um membro da agência (admin only)."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Apenas admins podem ver atribuições.")
    await _get_member_or_404(user_id, current_user.tenant_id, db)

    result = await db.execute(
        select(ClientAssignment.client_account_id).where(ClientAssignment.user_id == user_id)
    )
    return {"user_id": user_id, "client_ids": [row[0] for row in result.all()]}


@router.put("/assignments/{user_id}")
async def update_assignments(
    user_id: str,
    body: AssignmentsUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _plan: str = Depends(_require_agency_plan),
):
    """Substitui as empresas atribuídas a um membro (admin only)."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Apenas admins podem atribuir empresas.")
    await _get_member_or_404(user_id, current_user.tenant_id, db)

    # Valida que todos os ids são empresas desta agência
    if body.client_ids:
        result = await db.execute(
            select(Account.id).where(
                Account.parent_account_id == current_user.tenant_id,
                Account.id.in_(body.client_ids),
            )
        )
        valid_ids = {row[0] for row in result.all()}
        invalid = set(body.client_ids) - valid_ids
        if invalid:
            raise HTTPException(status_code=400, detail=f"Empresas inválidas: {', '.join(invalid)}")

    # Substitui tudo (delete + insert)
    existing = await db.execute(
        select(ClientAssignment).where(ClientAssignment.user_id == user_id)
    )
    for a in existing.scalars().all():
        await db.delete(a)
    await db.flush()

    for cid in set(body.client_ids):
        db.add(ClientAssignment(user_id=user_id, client_account_id=cid))
    await db.commit()

    logger.info("Admin %s set %d assignments for member %s",
                current_user.id, len(set(body.client_ids)), user_id)
    return {"user_id": user_id, "client_ids": list(set(body.client_ids))}
