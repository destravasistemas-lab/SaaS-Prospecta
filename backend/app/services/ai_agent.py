"""
Orquestrador da IA de atendimento (WhatsApp + Gemini + RAG).

Fluxo por mensagem recebida (chamado pelo webhook):
  guards (anti-loop, rate limit) → transcrição de áudio se preciso →
  debounce 3s (concatena mensagens) → monta contexto
  [system_prompt fixo] + [chunks RAG] + [histórico] → Gemini → resposta.

Fallbacks (indisponibilidade da IA):
  429 → retry com backoff exponencial (2 tentativas) → persiste → fila humana
  timeout >10s / 5xx / erro → fila humana imediata
  cota de tokens estourada → fila humana
Fila humana = bot_active False + atendimento_status "aguardando" (fila Espera)
+ mensagem automática ao cliente + notificação em tempo real (WS).

Lead interessado: a IA termina a resposta com INTEREST_MARKER quando o cliente
se encaixa no critério da empresa (ou no padrão). O marcador sai do texto, a
conversa vai para a fila humana, o lead vira "qualificado" e os atendentes
recebem o aviso no painel (som) e no celular (push).
"""
import asyncio
import logging
import re
from datetime import datetime, timezone, date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import async_session
from app.core.ws_manager import ws_manager
from app.models.ai import AIConfig, AIUsageDay
from app.models.conversation import Conversation
from app.models.lead import Lead, LeadStatus
from app.models.message import Message
from app.models.meta_connection import MetaConnection, PROVIDER_WHATSAPP, STATUS_ACTIVE
from app.services import gemini_service, rag_service, whatsapp_service
from app.services import ai_debounce, ai_guard, ai_platform, push_service
from app.services.lead_scoring import score_lead
from app.services.gemini_service import GeminiError, GeminiRateLimited, GeminiTimeout
from app.services.meta_token_service import decrypt_token

logger = logging.getLogger(__name__)

FALLBACK_MESSAGE = "Estamos te conectando com um atendente humano, só um instante… 🙋"
HISTORY_CUSTOMER_MSGS = 8   # últimas mensagens do cliente
HISTORY_AI_MSGS = 2         # últimos outbounds da IA
MAX_CONTEXT_CHARS = 24_000  # teto de segurança da janela de contexto

# Regras fixas anexadas ao prompt do tenant — WhatsApp Business Solution Terms:
# assistente restrito ao negócio (sem IA de propósito geral), transparente
# sobre ser automatizado e sempre com caminho para atendimento humano.
POLICY_GUARDRAILS = (
    "\n\n[Regras obrigatórias da plataforma]\n"
    "- Você é o assistente virtual automatizado desta empresa. Se perguntarem, diga que é um assistente automatizado.\n"
    "- Responda apenas sobre os produtos, serviços e atendimento desta empresa. Recuse educadamente "
    "pedidos fora desse escopo (não atue como assistente de IA de uso geral).\n"
    "- Se o cliente pedir para falar com uma pessoa, diga que vai transferir para um atendente humano.\n"
    "- Nunca peça senhas, dados completos de cartão ou documentos sensíveis.\n"
    "- Responda no idioma do cliente."
)

INTEREST_MARKER = "[[LEAD_INTERESSADO]]"
_INTEREST_RE = re.compile(r"\[\[\s*LEAD[_ ]INTERESSADO\s*\]\]", re.IGNORECASE)
DEFAULT_HANDOFF_RULES = (
    "o cliente pede preço, tabela, catálogo, orçamento ou proposta; quer comprar, fechar, "
    "agendar ou saber a forma de pagamento; ou pede para falar com uma pessoa."
)
INTEREST_REPLY = "Perfeito! Vou chamar um atendente para continuar com você agora mesmo 🙌"


def interest_rule(cfg: AIConfig) -> str:
    rules = (cfg.handoff_rules or "").strip() or DEFAULT_HANDOFF_RULES
    return (
        "\n\n[Lead interessado]\n"
        f"Considere o cliente interessado quando: {rules}\n"
        "Nesse caso, responda normalmente (se a informação estiver no contexto, pode enviá-la), "
        "avise que um atendente vai continuar o atendimento e termine a resposta com "
        f"{INTEREST_MARKER} sozinho na última linha. Nunca mencione nem explique esse marcador."
    )


def split_interest(answer: str) -> tuple[str, bool]:
    """Tira o marcador da resposta. Devolve (texto para o cliente, interessado?)."""
    if not _INTEREST_RE.search(answer):
        return answer, False
    text = _INTEREST_RE.sub("", answer).strip()
    return text or INTEREST_REPLY, True


async def get_ai_config(db: AsyncSession, account_id: str) -> AIConfig | None:
    result = await db.execute(select(AIConfig).where(AIConfig.account_id == account_id))
    return result.scalars().first()


def _month_ref() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _ensure_month(cfg: AIConfig) -> None:
    """Vira o mês: zera o contador quando o mês de referência muda."""
    ref = _month_ref()
    if cfg.month_ref != ref:
        cfg.month_ref = ref
        cfg.tokens_used_month = 0


async def _register_usage(
    db: AsyncSession, cfg: AIConfig, tokens: int, fallback: bool = False, *,
    platform: bool = False, input_tokens: int = 0, output_tokens: int = 0,
    rate_limited: int = 0, wait_ms: int = 0,
) -> None:
    _ensure_month(cfg)
    cfg.tokens_used_month += tokens
    if platform and tokens:
        before = await ai_platform.allowance(db, cfg.account_id)
        await ai_platform.charge_extra(db, before, tokens)
        cfg.platform_tokens_month += tokens
    today = date.today()
    row = (await db.execute(
        select(AIUsageDay).where(AIUsageDay.account_id == cfg.account_id, AIUsageDay.day == today)
    )).scalars().first()
    if not row:
        row = AIUsageDay(account_id=cfg.account_id, day=today, tokens=0, messages=0, fallbacks=0)
        db.add(row)
    row.tokens += tokens
    row.input_tokens = (row.input_tokens or 0) + input_tokens
    row.output_tokens = (row.output_tokens or 0) + output_tokens
    row.platform_tokens = (row.platform_tokens or 0) + (tokens if platform else 0)
    row.rate_limited = (row.rate_limited or 0) + rate_limited
    row.queue_wait_ms = (row.queue_wait_ms or 0) + wait_ms
    if fallback:
        row.fallbacks += 1
    else:
        row.messages += 1
    await db.flush()


# ---------------------------------------------------------------------------
# Entrada (chamada pelo webhook) — guards + transcrição + debounce
# ---------------------------------------------------------------------------

async def handle_inbound(
    db: AsyncSession,
    conn: MetaConnection,
    tenant_id: str,
    conversation_id: str,
    msg: Message,
) -> None:
    """
    Decide se a mensagem entra no pipeline da IA e agenda o debounce.
    NÃO responde aqui — a resposta sai no job do debounce (3s após a última msg).
    """
    cfg = await get_ai_config(db, tenant_id)
    if not ai_platform.ai_ready(cfg):
        return

    # Anti-loop: padrão de bot na mensagem → não responder, logar
    if ai_guard.looks_like_bot(msg.text, msg.payload):
        logger.warning("Anti-loop: mensagem %s parece bot — IA não vai responder", msg.message_id)
        return
    # Rate limit por remetente
    if await ai_guard.sender_rate_limited(tenant_id, msg.sender, cfg.sender_rate_limit_per_min):
        return

    # Áudio: transcreve ANTES de entrar no contexto (aparece no painel também)
    if msg.media_type == "audio" and not msg.text:
        await _transcribe_audio_message(db, conn, cfg, msg)

    if not msg.text:  # mídia sem texto/caption — nada para a IA responder
        return

    await ai_debounce.note_message(conversation_id)
    ai_debounce.schedule(conversation_id, lambda: _reply_job(tenant_id, conversation_id))


async def _transcribe_audio_message(
    db: AsyncSession, conn: MetaConnection, cfg: AIConfig, msg: Message
) -> None:
    """Baixa o áudio na Meta, transcreve na Gemini e grava no texto da mensagem."""
    try:
        media_id = (msg.payload or {}).get("audio", {}).get("id")
        mime = (msg.payload or {}).get("audio", {}).get("mime_type", "audio/ogg").split(";")[0]
        if not media_id:
            return
        token = decrypt_token(conn.access_token_encrypted)
        audio_bytes, _ = await whatsapp_service.fetch_media(token, media_id)
        api_key = ai_platform.any_key(cfg)
        transcript = await gemini_service.transcribe_audio(api_key, audio_bytes, mime)
        msg.text = f"[Áudio transcrito]: {transcript}"
        await db.flush()
        await ws_manager.broadcast(msg.tenant_id, "message_updated", {
            "id": msg.id, "conversation_id": msg.conversation_id, "text": msg.text,
        })
    except Exception as exc:
        logger.warning("Transcrição de áudio falhou (msg %s): %s", msg.id, exc)


# ---------------------------------------------------------------------------
# Job do debounce — sessão própria (roda fora do request do webhook)
# ---------------------------------------------------------------------------

async def _reply_job(tenant_id: str, conversation_id: str) -> None:
    async with async_session() as db:
        try:
            await reply_to_conversation(db, tenant_id, conversation_id)
            await db.commit()
        except Exception:
            await db.rollback()
            raise


async def reply_to_conversation(db: AsyncSession, tenant_id: str, conversation_id: str) -> None:
    cfg = await get_ai_config(db, tenant_id)
    if not ai_platform.ai_ready(cfg):
        return

    conv = (await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
    )).scalars().first()
    if not conv or not conv.bot_active or conv.status != "active":
        return  # humano assumiu no meio do debounce — não responde

    conn = (await db.execute(
        select(MetaConnection).where(
            MetaConnection.account_id == tenant_id,
            MetaConnection.provider == PROVIDER_WHATSAPP,
            MetaConnection.status == STATUS_ACTIVE,
        )
    )).scalars().first()
    if not conn:
        return

    # Franquia: chave própria → teto da própria conta; IA do Prospecta → plano + pacotes
    _ensure_month(cfg)
    own = ai_platform.uses_own_key(cfg)
    if own:
        over = cfg.tokens_used_month >= cfg.token_limit_monthly
    else:
        over = not (await ai_platform.allowance(db, tenant_id)).allowed
    if over:
        logger.warning("IA: tenant %s estourou a franquia de IA do mês", tenant_id)
        await _fallback_to_human(db, cfg, conn, conv, reason="token_limit")
        return

    history = await _load_history(db, conversation_id)
    if not history["pending"]:
        return  # nada novo do cliente desde a última resposta

    contents = await _build_contents(db, cfg, ai_platform.any_key(cfg), history)

    # "Digitando…" no WhatsApp enquanto a IA processa (best-effort)
    token = decrypt_token(conn.access_token_encrypted)
    last_wamid = history["last_inbound_wamid"]
    if last_wamid:
        try:
            await whatsapp_service.send_typing_indicator(token, conn.phone_number_id, last_wamid)
        except Exception:
            pass

    # Fila de vazão + Gemini. 429: a chave do Prospecta pausa e outra assume;
    # chave própria tenta de novo com espera. Timeout/5xx caem no fallback.
    answer: str | None = None
    tokens_used = 0
    usage: dict = {}
    rate_limited = 0
    waited_ms = 0
    for attempt in range(3):
        slot, wait_ms = await ai_platform.acquire_slot(tenant_id, own_key=own)
        waited_ms += wait_ms
        if slot is None:
            logger.warning("IA: fila sem vaga (tenant %s) — fila humana", tenant_id)
            await _fallback_to_human(db, cfg, conn, conv, reason="rate_limit",
                                     rate_limited=rate_limited, wait_ms=waited_ms)
            return
        try:
            answer, tokens_used = await gemini_service.generate_content(
                ai_platform.key_for(cfg, slot), (cfg.system_prompt or "") + POLICY_GUARDRAILS + interest_rule(cfg),
                contents,
                temperature=cfg.temperature, usage_out=usage,
            )
            break
        except GeminiRateLimited:
            rate_limited += 1
            await ai_platform.cool_down(slot)
            if attempt == 2:
                logger.warning("IA: 429 persistente (tenant %s) — fila humana", tenant_id)
                await _fallback_to_human(db, cfg, conn, conv, reason="rate_limit",
                                         rate_limited=rate_limited, wait_ms=waited_ms)
                return
            if own:
                await asyncio.sleep(2 ** attempt)  # 1s, 2s
        except (GeminiTimeout, GeminiError) as exc:
            logger.warning("IA indisponível (tenant %s): %s — fila humana", tenant_id, exc)
            await _fallback_to_human(db, cfg, conn, conv, reason="error")
            return

    if not answer:
        await _fallback_to_human(db, cfg, conn, conv, reason="empty")
        return
    answer, interested = split_interest(answer)

    # Envia a resposta e registra
    wa_to = history["customer_wa_id"]
    try:
        if last_wamid:
            try:
                await whatsapp_service.mark_as_read(token, conn.phone_number_id, last_wamid)
            except Exception:
                pass
        resp = await whatsapp_service.send_text(token, conn.phone_number_id, wa_to, answer)
        out_wamid = (resp.get("messages") or [{}])[0].get("id")
    except Exception as exc:
        logger.warning("IA: falha no envio WhatsApp (tenant %s): %s — fila humana", tenant_id, exc)
        await _fallback_to_human(db, cfg, conn, conv, reason="send_failed")
        return
    if not out_wamid:
        logger.warning("IA: Meta recusou a resposta (tenant %s): %s — fila humana", tenant_id, resp.get("error"))
        await _fallback_to_human(db, cfg, conn, conv, reason="send_failed")
        return

    ai_msg = Message(
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        sender="ai",
        text=answer,
        direction="outbound",
        wa_id=wa_to,
        status="sent",
        message_id=out_wamid,
        is_within_24h_window=True,
    )
    db.add(ai_msg)
    conv.last_updated = datetime.now(timezone.utc)
    await db.flush()
    await _register_usage(
        db, cfg, tokens_used, platform=not own,
        input_tokens=usage.get("input", 0), output_tokens=usage.get("output", tokens_used),
        rate_limited=rate_limited, wait_ms=waited_ms,
    )

    await ws_manager.broadcast(tenant_id, "new_message", {
        "id": ai_msg.id, "conversation_id": conversation_id, "sender": "ai",
        "text": answer, "direction": "outbound", "wa_id": wa_to, "status": "sent",
        "created_at": ai_msg.created_at.isoformat(),
    })
    logger.info("IA respondeu conversa %s (%d tokens)", conversation_id, tokens_used)
    if interested:
        await mark_interested(db, conv, "\n".join(history["pending"]))


async def mark_interested(db: AsyncSession, conv: Conversation, customer_text: str | None) -> None:
    """Lead interessado: fila humana, lead qualificado e aviso no painel e no celular."""
    conv.bot_active = False
    conv.atendimento_status = "aguardando"
    conv.last_updated = datetime.now(timezone.utc)
    lead = await db.get(Lead, conv.customer_id) if conv.customer_id else None
    if lead and lead.status in (LeadStatus.NEW, LeadStatus.CONTACTED):
        lead.status = LeadStatus.QUALIFIED
        await score_lead(lead)
    await db.flush()

    name = (lead.name if lead else None) or "Cliente"
    url = f"/app/whatsapp?conv={conv.id}" if conv.channel == "whatsapp" else "/app/instagram-dm"
    await ws_manager.broadcast(conv.tenant_id, "conversation_updated", {
        "id": conv.id, "atendimento_status": conv.atendimento_status, "bot_active": False,
        "lead_interested": True, "last_updated": conv.last_updated.isoformat(),
    })
    await ws_manager.broadcast(conv.tenant_id, "lead_interested", {
        "conversation_id": conv.id, "lead_id": lead.id if lead else None, "name": name,
        "text": push_service.preview(customer_text), "channel": conv.channel, "url": url,
    })
    try:
        await push_service.notify_interest(db, conv=conv, title=f"🔥 Lead interessado: {name}",
                                           text=customer_text, url=url)
    except Exception as exc:  # aviso no celular não pode derrubar o atendimento
        logger.warning("Push de lead interessado falhou (conversa %s): %s", conv.id, exc)
    logger.info("Lead interessado → fila humana (conversa %s)", conv.id)


# ---------------------------------------------------------------------------
# Contexto: histórico otimizado + RAG
# ---------------------------------------------------------------------------

async def _load_history(db: AsyncSession, conversation_id: str) -> dict:
    """
    Histórico otimizado: últimas 8 mensagens do cliente + 2 últimos outbounds
    da IA, remontados NA ORDEM da conversa. `pending` = mensagens do cliente
    depois da última resposta (concatenadas — são a pergunta atual).
    """
    rows = (await db.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(40)
    )).scalars().all()
    rows = list(reversed(rows))  # ordem cronológica

    customer = [m for m in rows if m.direction == "inbound" and m.text][-HISTORY_CUSTOMER_MSGS:]
    ai_out = [m for m in rows if m.direction == "outbound" and m.sender == "ai" and m.text][-HISTORY_AI_MSGS:]
    selected = sorted(set(customer + ai_out), key=lambda m: (m.created_at, m.id))

    last_ai_key = (ai_out[-1].created_at, ai_out[-1].id) if ai_out else None
    pending = [
        m for m in customer
        if (last_ai_key is None or (m.created_at, m.id) > last_ai_key)
        and not (m.payload or {}).get("history")
    ]

    last_inbound = customer[-1] if customer else None
    return {
        "turns": selected,
        "pending": [m.text for m in pending],
        "customer_wa_id": last_inbound.wa_id if last_inbound else None,
        "last_inbound_wamid": last_inbound.message_id if last_inbound else None,
    }


async def _build_contents(db: AsyncSession, cfg: AIConfig, api_key: str, history: dict) -> list[dict]:
    """Monta os contents: [chunks RAG] + [histórico] com ênfase na última pergunta."""
    question = "\n".join(history["pending"])
    pending_set = set(history["pending"])

    # A busca usa o contexto da conversa: "e o prazo?" sozinha não diz o assunto
    turns = history["turns"]
    earlier = [m.text for m in turns if m.direction == "inbound" and m.text and m.text not in pending_set]
    last_ai = next((m.text for m in reversed(turns) if m.direction == "outbound" and m.text), None)
    search = rag_service.build_retrieval_query(history["pending"], earlier, last_ai)

    chunks: list[str] = []
    query_emb: list[float] = []
    try:
        await rag_service.refresh_stale(db, cfg.account_id, api_key)
        query_emb = await gemini_service.embed_query(api_key, search)
    except Exception as exc:  # sem embedding ainda dá para buscar por palavras
        logger.warning("RAG: embedding da pergunta falhou (%s) — buscando só por palavras", exc)
    try:
        chunks = await rag_service.retrieve(db, cfg.account_id, query_emb, top_k=cfg.rag_top_k, query_text=search)
    except Exception as exc:  # RAG indisponível não bloqueia a resposta
        logger.warning("RAG: recuperação falhou (%s) — respondendo sem contexto", exc)

    contents: list[dict] = []
    if chunks:
        kb = "\n\n---\n\n".join(chunks)[:MAX_CONTEXT_CHARS]
        contents.append({"role": "user", "parts": [{"text": f"### Base de conhecimento (use como fonte):\n{kb}"}]})
        contents.append({"role": "model", "parts": [{"text": "Entendido. Vou usar essas informações."}]})

    for m in history["turns"]:
        if m.direction == "inbound" and m.text in pending_set:
            continue  # as pendentes entram concatenadas no fim
        role = "user" if m.direction == "inbound" else "model"
        contents.append({"role": role, "parts": [{"text": (m.text or "")[:4000]}]})

    contents.append({
        "role": "user",
        "parts": [{"text": f"{question}\n\n(Responda dando ênfase à última pergunta do cliente.)"}],
    })
    return contents


# ---------------------------------------------------------------------------
# Fallback → fila humana
# ---------------------------------------------------------------------------

async def _fallback_to_human(
    db: AsyncSession, cfg: AIConfig, conn: MetaConnection, conv: Conversation, reason: str,
    rate_limited: int = 0, wait_ms: int = 0,
) -> None:
    """IA indisponível: avisa o cliente, entrega à fila Espera e notifica o painel."""
    conv.bot_active = False
    conv.atendimento_status = "aguardando"
    conv.last_updated = datetime.now(timezone.utc)
    await db.flush()
    await _register_usage(db, cfg, tokens=0, fallback=True, rate_limited=rate_limited, wait_ms=wait_ms)

    # Mensagem automática ao cliente (best-effort)
    try:
        token = decrypt_token(conn.access_token_encrypted)
        last = (await db.execute(
            select(Message).where(
                Message.conversation_id == conv.id, Message.direction == "inbound"
            ).order_by(Message.created_at.desc()).limit(1)
        )).scalars().first()
        if last and last.wa_id:
            resp = await whatsapp_service.send_text(token, conn.phone_number_id, last.wa_id, FALLBACK_MESSAGE)
            out_wamid = (resp.get("messages") or [{}])[0].get("id")
            fb_msg = Message(
                tenant_id=conv.tenant_id, conversation_id=conv.id, sender="bot",
                text=FALLBACK_MESSAGE, direction="outbound", wa_id=last.wa_id,
                status="sent", message_id=out_wamid, is_within_24h_window=True,
            )
            db.add(fb_msg)
            await db.flush()
            await ws_manager.broadcast(conv.tenant_id, "new_message", {
                "id": fb_msg.id, "conversation_id": conv.id, "sender": "bot",
                "text": FALLBACK_MESSAGE, "direction": "outbound", "status": "sent",
                "created_at": fb_msg.created_at.isoformat(),
            })
    except Exception as exc:
        logger.warning("Fallback: não consegui avisar o cliente (%s)", exc)

    # Notifica operadores no painel (fila Espera)
    await ws_manager.broadcast(conv.tenant_id, "conversation_updated", {
        "id": conv.id,
        "atendimento_status": conv.atendimento_status,
        "bot_active": False,
        "ai_fallback": reason,
        "last_updated": conv.last_updated.isoformat(),
    })
    logger.warning("IA → fila humana (conversa %s, motivo=%s)", conv.id, reason)
