"""
WhatsApp no app do celular e no Prospecta ao mesmo tempo (coexistência da Meta).

- Importação única, até 24 h depois de conectar: contatos (smb_app_state_sync) e até 6 meses
  de conversas (history). Chegam por webhook em lotes que podem ter milhares de mensagens,
  por isso são gravados depois da resposta ao webhook, um lote de cada vez por número.
- O que a empresa manda pelo app do celular chega como smb_message_echoes e entra no chat como
  "enviada pelo celular". A IA pausa naquela conversa: uma pessoa está respondendo.
- Mensagens do histórico não abrem a janela de 24 h (is_within_24h_window=False nas recebidas),
  não acionam IA, automação nem aviso no celular.
- Desconectar pelo app (account_update PARTNER_REMOVED / ACCOUNT_OFFBOARDED) revoga a conexão.
"""
import asyncio
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.phone import normalize_phone, phone_variants
from app.core.redis import get_store
from app.core.ws_manager import ws_manager
from app.models.conversation import Conversation
from app.models.lead import Lead, LeadSource, LeadStatus
from app.models.message import Message
from app.models.meta_connection import (
    MetaConnection, PROVIDER_WHATSAPP, STATUS_ACTIVE, STATUS_REVOKED,
)
from app.models.wa_contact import WaContact
from app.services import whatsapp_service
from app.services.lead_merge import auto_merge_by_phone
from app.services.meta_token_service import decrypt_token

logger = logging.getLogger(__name__)

APP_SENDER = "whatsapp_app"  # enviada pelo app WhatsApp Business do celular
FIELD_ECHOES = "smb_message_echoes"
SYNC_CONTACTS = "smb_app_state_sync"
SYNC_HISTORY = "history"
SYNC_TYPES = (SYNC_CONTACTS, SYNC_HISTORY)
BACKGROUND_FIELDS = SYNC_TYPES
HISTORY_DECLINED = 2593109
DISCONNECT_EVENTS = ("PARTNER_REMOVED", "ACCOUNT_OFFBOARDED")
SYNC_DEADLINE = timedelta(hours=24)
# Número no app e na API: a Meta limita o envio a 20 mensagens por segundo
SEND_CONCURRENCY = 5

_HISTORY_STATUS = {
    "sent": "sent", "pending": "sent", "delivered": "delivered",
    "read": "read", "played": "read", "error": "failed",
}
_MEDIA_KEY = "wa_hist_media:{tenant}:{wamid}"
_MEDIA_TTL = 3 * 24 * 3600

_locks: dict[str, asyncio.Lock] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(ts: datetime) -> str:
    return ts.isoformat()


def _ts(value) -> datetime:
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError):
        return _now()


def _aware(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


# ---------------------------------------------------------------------------
# Importação: pedido à Meta e situação para a tela
# ---------------------------------------------------------------------------

async def start_sync(conn: MetaConnection, token: str | None = None) -> dict:
    """Pede à Meta os contatos e o histórico ainda não aceitos. Cada tipo só é aceito uma vez."""
    token = token or decrypt_token(conn.access_token_encrypted)
    state = dict(conn.sync_state or {})
    state.setdefault("connected_at", _iso(_now()))
    for sync_type in SYNC_TYPES:
        current = state.get(sync_type) or {}
        if current.get("request_id"):
            continue
        try:
            resp = await whatsapp_service.request_smb_sync(token, conn.phone_number_id, sync_type)
        except Exception as exc:
            resp = {"error": {"message": str(exc)}}
        if resp.get("request_id"):
            state[sync_type] = {"request_id": resp["request_id"], "requested_at": _iso(_now())}
        else:
            err = resp.get("error") or {}
            message = err.get("error_user_msg") or err.get("message") or "Sem resposta da Meta"
            state[sync_type] = {"error": message[:300], "code": err.get("code"), "requested_at": _iso(_now())}
            logger.warning("Coexistência: pedido %s recusado (número %s): %s",
                           sync_type, conn.phone_number_id, message)
    conn.sync_state = state
    return state


def within_deadline(conn: MetaConnection) -> bool:
    started = (conn.sync_state or {}).get("connected_at")
    if not started:
        return True
    try:
        return _now() - _aware(datetime.fromisoformat(started)) < SYNC_DEADLINE
    except ValueError:
        return True


def sync_summary(conn: MetaConnection) -> dict | None:
    if not conn.coexistence:
        return None
    state = conn.sync_state or {}
    history = state.get(SYNC_HISTORY) or {}
    contacts = state.get(SYNC_CONTACTS) or {}
    if history.get("declined"):
        history_status = "declined"
    elif history.get("progress") == 100:
        history_status = "done"
    elif history.get("error"):
        history_status = "error"
    elif history.get("request_id"):
        history_status = "running"
    else:
        history_status = "pending"
    failed = bool(history.get("error") or contacts.get("error"))
    return {
        "history": history_status,
        "history_progress": history.get("progress"),
        "history_error": history.get("error"),
        "contacts": "error" if contacts.get("error") else "requested" if contacts.get("request_id") else "pending",
        "contacts_count": contacts.get("count") or 0,
        "contacts_error": contacts.get("error"),
        "can_retry": failed and within_deadline(conn),
        "disconnected": state.get("disconnected"),
    }


def _merge_state(conn: MetaConnection, sync_type: str, **changes) -> None:
    state = dict(conn.sync_state or {})
    state[sync_type] = {**(state.get(sync_type) or {}), **changes}
    conn.sync_state = state


async def _broadcast_sync(conn: MetaConnection) -> None:
    await ws_manager.broadcast(conn.account_id, "whatsapp_sync", sync_summary(conn) or {})


# ---------------------------------------------------------------------------
# Contatos e leads
# ---------------------------------------------------------------------------

def _ids(wa: str) -> list[str]:
    return phone_variants(wa) if wa.isdigit() else [wa]


async def contact_name(db: AsyncSession, tenant_id: str, wa: str) -> str | None:
    row = (await db.execute(
        select(WaContact.name).where(
            WaContact.account_id == tenant_id, WaContact.wa_id.in_(_ids(wa)), WaContact.name.isnot(None),
        ).limit(1)
    )).first()
    return row[0] if row else None


def _looks_like_number(name: str | None) -> bool:
    return not name or not re.search(r"[^\d\s+()\-.]", name)


async def lead_for(
    db: AsyncSession, tenant_id: str, wa: str, *, has_phone: bool, fallback_name: str | None = None,
) -> Lead:
    """Lead do contato (cria com o nome salvo no celular quando houver)."""
    from app.routes.webhook import _find_lead

    normalized = (normalize_phone(wa) or wa) if has_phone else None
    lead = await _find_lead(tenant_id, wa, db)
    if not lead:
        name = await contact_name(db, tenant_id, wa) or fallback_name or normalized or wa
        lead = Lead(
            id=str(uuid.uuid4()),
            account_id=tenant_id,
            instagram_handle=wa,
            phone=normalized,
            name=name,
            source=LeadSource.INSTAGRAM_DM,
            status=LeadStatus.NEW,
        )
        db.add(lead)
        await db.flush()
    elif not lead.phone and normalized:
        lead.phone = normalized
        await db.flush()
    return await auto_merge_by_phone(lead, db)


async def process_contacts(db: AsyncSession, conn: MetaConnection, value: dict) -> None:
    tenant_id = conn.account_id
    added = 0
    for item in value.get("state_sync", []):
        if item.get("type") != "contact":
            continue
        contact = item.get("contact") or {}
        wa = _digits(contact.get("phone_number")) or contact.get("user_id")
        if not wa:
            continue
        existing = (await db.execute(
            select(WaContact).where(WaContact.account_id == tenant_id, WaContact.wa_id == wa)
        )).scalar_one_or_none()
        if item.get("action") == "remove":
            if existing:
                await db.delete(existing)
            continue
        name = (contact.get("full_name") or contact.get("first_name") or contact.get("username") or "").strip() or None
        if existing:
            existing.name = name or existing.name
        else:
            db.add(WaContact(account_id=tenant_id, wa_id=wa, name=name))
            added += 1
        if name:
            from app.routes.webhook import _find_lead
            lead = await _find_lead(tenant_id, wa, db)
            if lead and _looks_like_number(lead.name):
                lead.name = name
        await db.flush()
    current = (conn.sync_state or {}).get(SYNC_CONTACTS) or {}
    _merge_state(conn, SYNC_CONTACTS, count=(current.get("count") or 0) + added)


# ---------------------------------------------------------------------------
# Mensagens enviadas pelo app do celular
# ---------------------------------------------------------------------------

async def _known(db: AsyncSession, tenant_id: str, wamid: str) -> bool:
    return (await db.execute(
        select(Message.id).where(Message.tenant_id == tenant_id, Message.message_id == wamid).limit(1)
    )).first() is not None


async def _apply_app_reaction(tenant_id: str, echo: dict, db: AsyncSession) -> None:
    reaction = echo.get("reaction") or {}
    target_id = reaction.get("message_id")
    if not target_id:
        return
    target = (await db.execute(
        select(Message).where(Message.message_id == target_id, Message.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if not target:
        return
    target.payload = {**(target.payload or {}), "agent_reaction": reaction.get("emoji")}
    await db.flush()
    await ws_manager.broadcast(tenant_id, "message_reaction", {
        "conversation_id": target.conversation_id,
        "message_db_id": target.id,
        "emoji": reaction.get("emoji"),
        "from": "agent",
    })


async def handle_echoes(conn: MetaConnection, tenant_id: str, value: dict, db: AsyncSession) -> None:
    from app.routes.webhook import _get_or_create_conversation, apply_edit_or_revoke, message_content

    for echo in value.get("message_echoes", []):
        wa_to = echo.get("to") or echo.get("to_user_id")
        wamid = echo.get("id")
        msg_type = echo.get("type", "text")
        if not wa_to:
            continue
        if msg_type in ("edit", "revoke"):
            await apply_edit_or_revoke(tenant_id, echo, db)
            continue
        if msg_type == "reaction":
            await _apply_app_reaction(tenant_id, echo, db)
            continue
        if wamid and await _known(db, tenant_id, wamid):
            continue

        text, media_type, media_id, filename = message_content(echo)
        if text is None and not media_type:
            text = "[mensagem enviada pelo celular]"
        lead = await lead_for(db, tenant_id, wa_to, has_phone=bool(echo.get("to")))
        conv = await _get_or_create_conversation(tenant_id, lead.id, "whatsapp", db)
        media_url = f"/whatsapp/media/{media_id}" if media_id else None
        payload = {**echo, "source": "business_app"}
        if filename:
            payload["filename"] = filename
        msg = Message(
            tenant_id=tenant_id,
            conversation_id=conv.id,
            sender=APP_SENDER,
            text=text,
            direction="outbound",
            wa_id=wa_to,
            status="sent",
            message_id=wamid,
            media_type=media_type,
            media_url=media_url,
            payload=payload,
            is_within_24h_window=True,
            created_at=_ts(echo.get("timestamp")),
        )
        db.add(msg)

        # Alguém respondeu pelo celular: a conversa está com uma pessoa, a IA para
        conv.last_updated = _now()
        conv.unread_count = 0
        conv.bot_active = False
        if conv.atendimento_status in ("aberto", "aguardando"):
            conv.atendimento_status = "em_atendimento"
        await db.flush()
        await db.refresh(msg)

        await ws_manager.broadcast(tenant_id, "new_message", {
            "id": msg.id,
            "conversation_id": conv.id,
            "wa_id": wa_to,
            "sender": APP_SENDER,
            "text": text,
            "media_type": media_type,
            "media_url": media_url,
            "payload": {"source": "business_app", **({"filename": filename} if filename else {})},
            "direction": "outbound",
            "status": "sent",
            "message_id": wamid,
            "created_at": msg.created_at.isoformat(),
        })
        await ws_manager.broadcast(tenant_id, "conversation_updated", {
            "id": conv.id,
            "unread_count": 0,
            "atendimento_status": conv.atendimento_status,
            "bot_active": False,
            "last_updated": conv.last_updated.isoformat(),
        })


# ---------------------------------------------------------------------------
# Histórico de conversas (até 6 meses antes de conectar)
# ---------------------------------------------------------------------------

def _from_business(m: dict, business: str) -> bool:
    if m.get("from_user_id"):
        return False
    if m.get("to"):
        return True
    return bool(business) and _digits(m.get("from")) == business


async def _history_conversation(db: AsyncSession, tenant_id: str, lead_id: str) -> tuple[Conversation, bool]:
    conv = (await db.execute(
        select(Conversation).where(
            Conversation.tenant_id == tenant_id,
            Conversation.customer_id == lead_id,
            Conversation.channel == "whatsapp",
            Conversation.status == "active",
        ).order_by(Conversation.last_updated.desc()).limit(1)
    )).scalar_one_or_none()
    if conv:
        return conv, False
    # Conversa antiga do app: estava com uma pessoa, não com a IA
    conv = Conversation(
        id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        customer_id=lead_id,
        channel="whatsapp",
        atendimento_status="resolvido",
        status="active",
        unread_count=0,
        bot_active=False,
    )
    db.add(conv)
    await db.flush()
    return conv, True


async def _known_ids(db: AsyncSession, tenant_id: str, ids: list[str]) -> set[str]:
    known: set[str] = set()
    for i in range(0, len(ids), 500):
        rows = await db.execute(
            select(Message.message_id).where(
                Message.tenant_id == tenant_id, Message.message_id.in_(ids[i:i + 500]),
            )
        )
        known.update(r[0] for r in rows.all())
    return known


async def _import_thread(db: AsyncSession, tenant_id: str, business: str, thread: dict) -> None:
    from app.routes.webhook import message_content

    context = thread.get("context") or {}
    phone = context.get("wa_id") or thread.get("id")
    wa = phone or context.get("user_id")
    messages = thread.get("messages") or []
    if not wa or not messages:
        return
    ids = [m["id"] for m in messages if m.get("id")]
    known = await _known_ids(db, tenant_id, ids) if ids else set()
    fresh = [m for m in messages if not m.get("id") or m["id"] not in known]
    if not fresh:
        return

    lead = await lead_for(db, tenant_id, wa, has_phone=bool(phone), fallback_name=context.get("username"))
    conv, created = await _history_conversation(db, tenant_id, lead.id)
    store = await get_store()
    latest: datetime | None = None
    for m in fresh:
        if m.get("type") == "media_placeholder" and m.get("id"):
            # A mídia pode ter chegado antes, num lote separado
            cached = await store.get(_MEDIA_KEY.format(tenant=tenant_id, wamid=m["id"]))
            if cached:
                m = {**m, **json.loads(cached)}
        outbound = _from_business(m, business)
        text, media_type, media_id, filename = message_content(m)
        payload: dict = {"history": True, "type": m.get("type")}
        if filename:
            payload["filename"] = filename
        created_at = _ts(m.get("timestamp"))
        status = _HISTORY_STATUS.get((m.get("history_context") or {}).get("status") or "", "sent")
        db.add(Message(
            tenant_id=tenant_id,
            conversation_id=conv.id,
            sender=APP_SENDER if outbound else wa,
            text=text,
            direction="outbound" if outbound else "inbound",
            wa_id=wa,
            status=status if outbound else "delivered",
            message_id=m.get("id"),
            media_type=media_type,
            media_url=f"/whatsapp/media/{media_id}" if media_id else None,
            payload=payload,
            is_within_24h_window=False,
            created_at=created_at,
        ))
        latest = created_at if latest is None or created_at > latest else latest

    if latest and (created or latest > _aware(conv.last_updated)):
        conv.last_updated = latest
    await db.flush()


async def _fill_history_media(db: AsyncSession, tenant_id: str, m: dict) -> None:
    from app.routes.webhook import message_content

    wamid = m.get("id")
    if not wamid:
        return
    text, media_type, media_id, filename = message_content(m)
    target = (await db.execute(
        select(Message).where(Message.tenant_id == tenant_id, Message.message_id == wamid)
    )).scalar_one_or_none()
    if not target:
        store = await get_store()
        await store.set_ttl(_MEDIA_KEY.format(tenant=tenant_id, wamid=wamid), json.dumps(m), _MEDIA_TTL)
        return
    target.text = text
    target.media_type = media_type
    target.media_url = f"/whatsapp/media/{media_id}" if media_id else None
    payload = {**(target.payload or {}), "type": m.get("type")}
    if filename:
        payload["filename"] = filename
    target.payload = payload
    await db.flush()


async def process_history(db: AsyncSession, conn: MetaConnection, value: dict) -> None:
    tenant_id = conn.account_id
    business = _digits((value.get("metadata") or {}).get("display_phone_number"))
    for m in value.get("messages", []):
        await _fill_history_media(db, tenant_id, m)
    for block in value.get("history", []):
        errors = block.get("errors") or []
        if any(e.get("code") == HISTORY_DECLINED for e in errors):
            _merge_state(conn, SYNC_HISTORY, declined=True)
            continue
        for thread in block.get("threads", []):
            await _import_thread(db, tenant_id, business, thread)
        progress = (block.get("metadata") or {}).get("progress")
        if isinstance(progress, int):
            current = ((conn.sync_state or {}).get(SYNC_HISTORY) or {}).get("progress") or 0
            _merge_state(conn, SYNC_HISTORY, progress=max(current, progress))


async def run_sync_payload(session_factory, conn_id: str, field: str, value: dict) -> None:
    """Grava um lote de contatos ou de histórico fora da requisição, um lote por vez por número."""
    lock = _locks.setdefault(conn_id, asyncio.Lock())
    async with lock:
        try:
            async with session_factory() as db:
                conn = await db.get(MetaConnection, conn_id)
                if not conn:
                    return
                if field == SYNC_HISTORY:
                    await process_history(db, conn, value)
                else:
                    await process_contacts(db, conn, value)
                await db.commit()
                await _broadcast_sync(conn)
        except Exception:
            logger.exception("Coexistência: falha ao gravar lote %s (conexão %s)", field, conn_id)


# ---------------------------------------------------------------------------
# Desconexão feita no app do celular
# ---------------------------------------------------------------------------

async def handle_account_update(entry_id: str, value: dict, db: AsyncSession) -> None:
    event = value.get("event")
    if event not in DISCONNECT_EVENTS:
        return
    waba_id = (value.get("waba_info") or {}).get("waba_id") or entry_id
    if not waba_id:
        return
    conns = (await db.execute(
        select(MetaConnection).where(
            MetaConnection.provider == PROVIDER_WHATSAPP,
            MetaConnection.waba_id == waba_id,
            MetaConnection.status == STATUS_ACTIVE,
        )
    )).scalars().all()
    if event == "ACCOUNT_OFFBOARDED" and len(conns) > 1:
        # O aviso diz que um número saiu do app, mas não qual. Vários números (de empresas diferentes)
        # dividem este WABA: revogar todos tiraria o número de quem continua conectado.
        logger.warning("Meta avisou ACCOUNT_OFFBOARDED no WABA %s com %d números ativos: nada revogado",
                       waba_id, len(conns))
        return
    info = value.get("disconnection_info") or {}
    for conn in conns:
        conn.status = STATUS_REVOKED
        conn.sync_state = {
            **(conn.sync_state or {}),
            "disconnected": {
                "event": event, "reason": info.get("reason"),
                "initiated_by": info.get("initiated_by"), "at": _iso(_now()),
            },
        }
        logger.info("WhatsApp desconectado pela Meta (%s, %s): tenant %s waba %s",
                    event, info.get("reason"), conn.account_id, waba_id)
    if conns:
        await db.flush()
