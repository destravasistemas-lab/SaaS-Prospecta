import asyncio
import csv
import io
import json
import logging
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Depends, Query, UploadFile, File, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_, update

from app.core.database import get_db
from app.core.security import get_current_user
from app.core.phone import normalize_phone, format_phone_display
from app.core.i18n import t
from app.services import messaging_policy, lead_vars, spreadsheet
from app.models.user import User
from app.models.lead import Lead, LeadSource, LeadStatus
from app.models.automation import Customer, Sale
from app.schemas import LeadResponse, LeadUpdate, LeadConsentUpdate, LeadCreate
from app.services.lead_scoring import score_lead
from app.services.lead_merge import merge_leads, auto_merge_by_phone, auto_merge_by_email

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/leads", tags=["leads"])


class DMSendRequest(BaseModel):
    lead_id: str
    message: str


class MergeLeadsRequest(BaseModel):
    absorbed_lead_id: str  # lead que será fundido e removido


_NAME_COLS = {"nome", "name", "cliente", "contato", "nome completo"}
_PHONE_COLS = {"telefone", "phone", "celular", "whatsapp", "numero", "número", "fone", "tel"}
_OPTIN_COLS = {"opt_in", "optin", "opt-in", "consent", "consentimento", "whatsapp_opt_in"}
_EMAIL_COLS = {"email", "e-mail", "e_mail"}
_TRUTHY = {"1", "true", "sim", "yes", "s", "y", "x"}


@router.post("/import")
async def import_leads(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Importa leads em massa de uma planilha com colunas de nome e telefone: Excel (.xlsx, .xlsm,
    .xls), LibreOffice (.ods), XML do Excel, tabela HTML salva como .xls, CSV ou TSV. O formato é
    descoberto pelo conteúdo; o cabeçalho pode estar abaixo de linhas de título e a aba certa é a
    primeira que tiver uma coluna de telefone (ver services/spreadsheet.py).
    Telefones são padronizados para 55DDDNUMERO; duplicados/ inválidos são pulados.
    Coluna opcional `opt_in` (sim/yes/1) registra o consentimento para WhatsApp.
    As demais colunas (cidade, nome da loja...) viram campos do lead, usáveis
    como variáveis no disparo: {{cidade}}, {{nome_da_loja}}.
    """
    if current_user.role != "admin":
        raise HTTPException(403, t("Apenas admins podem importar leads.", "Only admins can import leads."))

    content = await file.read(spreadsheet.MAX_BYTES + 1)
    try:
        # A leitura é síncrona e pode demorar em planilha grande: fora do laço de eventos da API
        table = await asyncio.to_thread(spreadsheet.read_table, content, _PHONE_COLS)
    except spreadsheet.SpreadsheetError as exc:
        raise HTTPException(400, str(exc))

    def find_col(fieldnames, options: set[str]) -> str | None:
        for f in fieldnames or []:
            if f and f.strip().lower() in options:
                return f
        return None

    name_col = find_col(table.fieldnames, _NAME_COLS)
    phone_col = find_col(table.fieldnames, _PHONE_COLS)
    optin_col = find_col(table.fieldnames, _OPTIN_COLS)
    email_col = find_col(table.fieldnames, _EMAIL_COLS)
    known = {name_col, phone_col, optin_col, email_col}
    extra_cols = {
        f: lead_vars.field_key(f) for f in table.fieldnames
        if f and f not in known and lead_vars.field_key(f)
    }
    now = datetime.now(timezone.utc)

    # Telefones já existentes (para não duplicar)
    existing = await db.execute(
        select(Lead.phone).where(
            Lead.account_id == current_user.tenant_id, Lead.phone.isnot(None)
        )
    )
    seen = {row[0] for row in existing.all()}

    created = skipped = invalid = 0
    for row in table.rows:
        phone = normalize_phone((row.get(phone_col) or "").strip())
        if not phone:
            invalid += 1
            continue
        if phone in seen:
            skipped += 1
            continue
        name = (row.get(name_col) or "").strip() if name_col else ""
        opted_in = bool(optin_col) and (row.get(optin_col) or "").strip().lower() in _TRUTHY
        email = (row.get(email_col) or "").strip().lower() if email_col else ""
        campos = {key: (row.get(col) or "").strip() for col, key in extra_cols.items()}
        campos = {k: v for k, v in campos.items() if v}
        db.add(Lead(
            email=email or None,
            metadata_json=json.dumps({"campos": campos}, ensure_ascii=False) if campos else None,
            whatsapp_opt_in=opted_in,
            whatsapp_opt_in_at=now if opted_in else None,
            whatsapp_opt_in_source="csv_import" if opted_in else None,
            account_id=current_user.tenant_id,
            name=name or phone,
            instagram_handle=phone,
            phone=phone,
            source=LeadSource.MANUAL,
            status=LeadStatus.NEW,
        ))
        seen.add(phone)
        created += 1

    await db.flush()
    logger.info("Importação de planilha: tenant=%s linhas=%d created=%d skipped=%d invalid=%d",
                current_user.tenant_id, len(table.rows), created, skipped, invalid)
    return {"created": created, "skipped": skipped, "invalid": invalid,
            "total": len(table.rows), "sheet": table.sheet}


@router.post("", response_model=LeadResponse, status_code=201)
async def create_lead(
    data: LeadCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Cadastra um lead manualmente. Com telefone, o número vira o identificador do
    lead — mensagens futuras desse número no WhatsApp caem neste mesmo lead.
    """
    phone = normalize_phone(data.phone) if data.phone else None
    if data.phone and not phone:
        raise HTTPException(422, t("Telefone inválido. Use DDD + número.", "Invalid phone. Use area code + number."))
    email = (data.email or "").strip().lower() or None
    ig_username = (data.instagram_username or "").strip().lstrip("@") or None
    if not (phone or email or ig_username):
        raise HTTPException(422, t(
            "Informe ao menos telefone, e-mail ou @ do Instagram.",
            "Provide at least a phone, email or Instagram username.",
        ))
    try:
        status = LeadStatus(data.status)
    except ValueError:
        raise HTTPException(422, t("Status inválido.", "Invalid status."))

    conditions = []
    if phone:
        conditions += [Lead.phone == phone, Lead.instagram_handle == phone]
    if email:
        conditions.append(Lead.email == email)
    existing = (await db.execute(
        select(Lead).where(Lead.account_id == current_user.tenant_id, or_(*conditions)).limit(1)
    )).scalar_one_or_none() if conditions else None
    if existing:
        raise HTTPException(409, detail={
            "code": "duplicate",
            "lead_id": existing.id,
            "message": t(
                f"Já existe um lead com esse telefone ou e-mail: {existing.name or existing.instagram_handle}.",
                f"A lead with this phone or email already exists: {existing.name or existing.instagram_handle}.",
            ),
        })

    meta = {"created_by": current_user.username}
    if ig_username:
        meta["ig_username"] = ig_username
    if data.notes:
        meta["notes"] = data.notes.strip()

    lead = Lead(
        account_id=current_user.tenant_id,
        name=data.name.strip(),
        instagram_handle=phone or email or f"@{ig_username}",
        phone=phone,
        email=email,
        source=LeadSource.MANUAL,
        status=status,
        metadata_json=json.dumps(meta, ensure_ascii=False),
    )
    if data.whatsapp_opt_in and phone:
        messaging_policy.mark_opt_in(lead, "manual")
    db.add(lead)
    await db.flush()
    await score_lead(lead)
    await db.flush()
    await db.refresh(lead)
    return lead


@router.get("", response_model=List[LeadResponse])
async def list_leads(
    status: Optional[str] = Query(None),
    score_label: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = (
        select(Lead)
        .where(Lead.account_id == current_user.tenant_id)
        .order_by(Lead.captured_at.desc())
    )
    result = await db.execute(query)
    leads = result.scalars().all()

    if status:
        leads = [l for l in leads if l.status == status]
    if score_label:
        leads = [l for l in leads if l.score_label == score_label]
    if search:
        s = search.lower()
        leads = [
            l for l in leads
            if s in (l.name or "").lower()
            or s in (l.instagram_handle or "").lower()
            or s in (l.email or "").lower()
        ]

    return leads


_STATUS_LABELS = {
    "new": ("Novo", "New"), "contacted": ("Contatado", "Contacted"),
    "qualified": ("Qualificado", "Qualified"), "converted": ("Convertido", "Converted"),
    "lost": ("Perdido", "Lost"),
}
_SCORE_LABELS = {
    "hot": ("Quente", "Hot"), "warm": ("Morno", "Warm"), "cold": ("Frio", "Cold"),
    "converted": ("Convertido", "Converted"), "lost": ("Perdido", "Lost"),
}


def _label(table: dict, value) -> str:
    key = getattr(value, "value", value) or ""
    pair = table.get(key)
    return t(*pair) if pair else key


def _csv_safe(value) -> str:
    """Evita que o Excel execute fórmula vinda de um campo (CSV injection)."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _csv_list(raw: Optional[str]) -> set[str]:
    return {v.strip() for v in (raw or "").split(",") if v.strip()}


@router.get("/export")
async def export_leads_csv(
    status: Optional[str] = Query(None, description="Um ou mais, separados por vírgula: qualified,converted"),
    score_label: Optional[str] = Query(None, description="Um ou mais: hot,warm"),
    search: Optional[str] = Query(None),
    interested: bool = Query(False, description="Quentes, qualificados e convertidos juntos"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Planilha CSV (abre direto no Excel) com os leads filtrados."""
    query = select(Lead).where(Lead.account_id == current_user.tenant_id)
    if interested:
        query = query.where(or_(
            Lead.score_label == "hot",
            Lead.status.in_([LeadStatus.QUALIFIED, LeadStatus.CONVERTED]),
        ))
    labels = _csv_list(score_label)
    try:
        statuses = {LeadStatus(v) for v in _csv_list(status)}
    except ValueError:
        raise HTTPException(422, t("Status inválido.", "Invalid status."))
    if statuses:
        query = query.where(Lead.status.in_(statuses))
    if labels:
        query = query.where(Lead.score_label.in_(labels))
    if search:
        like = f"%{search.strip()}%"
        query = query.where(or_(
            Lead.name.ilike(like), Lead.instagram_handle.ilike(like), Lead.email.ilike(like),
        ))
    leads = (await db.execute(query.order_by(Lead.captured_at.desc()))).scalars().all()

    extras = sorted({k for lead in leads for k in lead_vars.custom_fields(lead)})
    header = [
        t("Nome", "Name"), t("Telefone", "Phone"), "E-mail", "Instagram", "Status",
        t("Temperatura", "Temperature"), t("Pontuação", "Score"), t("Origem", "Source"),
        t("Aceitou WhatsApp", "WhatsApp opt-in"), t("Captado em", "Captured at"),
        t("Observações", "Notes"), *extras,
    ]
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(header)
    for lead in leads:
        ctx = lead_vars.lead_context(lead)
        campos = lead_vars.custom_fields(lead)
        try:
            notes = (json.loads(lead.metadata_json or "{}") or {}).get("notes", "")
        except (ValueError, TypeError, AttributeError):
            notes = ""
        phone = (format_phone_display(lead.phone) or lead.phone or "").lstrip("+")
        captured = lead.captured_at.strftime("%d/%m/%Y %H:%M") if lead.captured_at else ""
        writer.writerow([_csv_safe(v) for v in [
            ctx["nome"] or lead.name, phone, lead.email, ctx["instagram"],
            _label(_STATUS_LABELS, lead.status), _label(_SCORE_LABELS, lead.score_label),
            lead.score if lead.score is not None else "",
            getattr(lead.source, "value", lead.source),
            t("Sim", "Yes") if lead.can_receive_whatsapp_templates else t("Não", "No"),
            captured, notes, *[campos.get(k, "") for k in extras],
        ]])

    filename = f"leads-{datetime.now(timezone.utc):%Y-%m-%d}.csv"
    # BOM: o Excel em pt-BR só reconhece UTF-8 (acentos) com ele.
    return Response(
        content="\ufeff" + out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{lead_id}", response_model=LeadResponse)
async def get_lead(
    lead_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Lead).where(
            Lead.id == lead_id,
            Lead.account_id == current_user.tenant_id,
        )
    )
    lead = result.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    return lead


@router.put("/{lead_id}", response_model=LeadResponse)
async def update_lead(
    lead_id: str,
    data: LeadUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Lead).where(
            Lead.id == lead_id,
            Lead.account_id == current_user.tenant_id,
        )
    )
    lead = result.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")

    updates = data.model_dump(exclude_unset=True)
    phone_changed = "phone" in updates and updates["phone"] and updates["phone"] != lead.phone
    email_changed = "email" in updates and updates["email"] and updates["email"] != lead.email
    for field, value in updates.items():
        setattr(lead, field, value)

    # Preencher telefone/email pode revelar que este lead é a mesma pessoa de
    # outro (ex: lead do Instagram que agora ganhou o número do WhatsApp) — unifica.
    if phone_changed or email_changed:
        await db.flush()
        if phone_changed:
            lead = await auto_merge_by_phone(lead, db)
        if email_changed:
            lead = await auto_merge_by_email(lead, db)

    await score_lead(lead)
    await db.flush()
    await db.refresh(lead)
    return lead


@router.put("/{lead_id}/consent", response_model=LeadResponse)
async def update_lead_consent(
    lead_id: str,
    data: LeadConsentUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Records WhatsApp opt-in (with timestamp and source) or opt-out for a lead.
    Business-initiated (template) messages are only sent to opted-in leads.
    """
    result = await db.execute(
        select(Lead).where(Lead.id == lead_id, Lead.account_id == current_user.tenant_id)
    )
    lead = result.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")

    now = datetime.now(timezone.utc)
    if data.whatsapp_opt_in:
        lead.whatsapp_opt_in = True
        lead.whatsapp_opt_in_at = now
        lead.whatsapp_opt_in_source = data.source[:50]
        lead.whatsapp_opted_out_at = None
    else:
        lead.whatsapp_opt_in = False
        lead.whatsapp_opted_out_at = now
    await db.flush()
    await db.refresh(lead)
    return lead


@router.post("/{lead_id}/merge", response_model=LeadResponse)
async def merge_lead(
    lead_id: str,
    body: MergeLeadsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Mescla manualmente dois leads da mesma pessoa em um só. `lead_id` é o
    sobrevivente; `absorbed_lead_id` é fundido nele e removido. Todo o
    histórico de conversas do absorvido passa para o sobrevivente.
    """
    if lead_id == body.absorbed_lead_id:
        raise HTTPException(400, "Não é possível mesclar um lead com ele mesmo.")

    result = await db.execute(
        select(Lead).where(
            Lead.id.in_([lead_id, body.absorbed_lead_id]),
            Lead.account_id == current_user.tenant_id,
        )
    )
    leads = {l.id: l for l in result.scalars().all()}
    survivor = leads.get(lead_id)
    absorbed = leads.get(body.absorbed_lead_id)
    if not survivor or not absorbed:
        raise HTTPException(404, "Um ou ambos os leads não foram encontrados.")

    survivor = await merge_leads(survivor, absorbed, db)
    await score_lead(survivor)
    await db.flush()
    await db.refresh(survivor)
    return survivor


@router.post("/{lead_id}/score", response_model=LeadResponse)
async def score_lead_endpoint(
    lead_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Recalcula o score de um lead específico."""
    result = await db.execute(
        select(Lead).where(
            Lead.id == lead_id,
            Lead.account_id == current_user.tenant_id,
        )
    )
    lead = result.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")

    await score_lead(lead)
    await db.flush()
    await db.refresh(lead)
    return lead


@router.post("/score-all", response_model=dict)
async def score_all_leads(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Recalcula o score de todos os leads da conta."""
    result = await db.execute(
        select(Lead).where(Lead.account_id == current_user.tenant_id)
    )
    leads = result.scalars().all()

    for lead in leads:
        await score_lead(lead)

    await db.flush()
    return {"scored": len(leads)}


@router.delete("/{lead_id}")
async def delete_lead(
    lead_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Lead).where(
            Lead.id == lead_id,
            Lead.account_id == current_user.tenant_id,
        )
    )
    lead = result.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")

    # A venda continua contando na receita; só perde o vínculo com o lead.
    await db.execute(update(Customer).where(Customer.lead_id == lead.id).values(lead_id=None))
    await db.delete(lead)
    await db.flush()
    return {"detail": "Lead removido"}


class SaleIn(BaseModel):
    amount: float = Field(gt=0, le=100_000_000)
    description: Optional[str] = Field(default=None, max_length=500)


async def _tenant_lead(db: AsyncSession, lead_id: str, tenant_id: str) -> Lead:
    lead = (await db.execute(
        select(Lead).where(Lead.id == lead_id, Lead.account_id == tenant_id)
    )).scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado")
    return lead


async def _sales_summary(db: AsyncSession, lead: Lead) -> dict:
    rows = (await db.execute(
        select(Sale).join(Customer, Sale.customer_id == Customer.id)
        .where(Customer.lead_id == lead.id, Sale.account_id == lead.account_id)
        .order_by(Sale.sold_at.desc())
    )).scalars().all()
    status = lead.status.value if isinstance(lead.status, LeadStatus) else lead.status
    return {
        "lead_status": status,
        "total": round(sum(s.amount for s in rows if s.status == "completed"), 2),
        "sales": [
            {"id": s.id, "amount": s.amount, "description": s.description,
             "status": s.status, "sold_at": s.sold_at.isoformat()}
            for s in rows
        ],
    }


@router.get("/{lead_id}/sales")
async def list_lead_sales(
    lead_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    lead = await _tenant_lead(db, lead_id, current_user.tenant_id)
    return await _sales_summary(db, lead)


@router.post("/{lead_id}/sales", status_code=201)
async def close_sale(
    lead_id: str,
    data: SaleIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Registra a venda fechada: vira cliente, entra na receita e sai do follow-up."""
    lead = await _tenant_lead(db, lead_id, current_user.tenant_id)
    customer = (await db.execute(
        select(Customer).where(
            Customer.account_id == lead.account_id, Customer.lead_id == lead.id
        ).limit(1)
    )).scalar_one_or_none()
    if customer is None:
        customer = Customer(
            account_id=lead.account_id, lead_id=lead.id,
            name=lead.name or lead.phone or lead.instagram_handle,
            email=lead.email, phone=lead.phone, instagram_handle=lead.instagram_handle,
        )
        db.add(customer)
        await db.flush()
    db.add(Sale(
        account_id=lead.account_id, customer_id=customer.id,
        amount=round(data.amount, 2), description=(data.description or "").strip() or None,
    ))
    lead.status = LeadStatus.CONVERTED
    await db.flush()
    return await _sales_summary(db, lead)


@router.post("/{lead_id}/sales/{sale_id}/cancel")
async def cancel_sale(
    lead_id: str,
    sale_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Desfaz uma venda lançada por engano. Sem outra venda válida, o lead volta a qualificado."""
    lead = await _tenant_lead(db, lead_id, current_user.tenant_id)
    sale = (await db.execute(
        select(Sale).join(Customer, Sale.customer_id == Customer.id).where(
            Sale.id == sale_id, Sale.account_id == lead.account_id, Customer.lead_id == lead.id,
        )
    )).scalar_one_or_none()
    if not sale:
        raise HTTPException(status_code=404, detail="Venda não encontrada")
    sale.status = "canceled"
    await db.flush()
    summary = await _sales_summary(db, lead)
    if not any(s["status"] == "completed" for s in summary["sales"]) and lead.status == LeadStatus.CONVERTED:
        lead.status = LeadStatus.QUALIFIED
        await db.flush()
        summary["lead_status"] = LeadStatus.QUALIFIED.value
    return summary
