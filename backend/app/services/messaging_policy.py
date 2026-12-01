"""
Meta messaging policy rules shared by WhatsApp and Instagram routes.

WhatsApp Business Messaging Policy:
  - Free-form messages only inside the 24h customer service window (opened by
    the customer's last message). Outside it, only approved templates.
  - Business-initiated (template) messages only to people who opted in, and
    opt-out requests must be honored.

Instagram Messaging (Messenger Platform):
  - Replies only within 24h of the user's last message. Comment → DM uses
    Private Replies (one per comment, within 7 days).
"""
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.models.lead import Lead
from app.models.message import Message

SERVICE_WINDOW = timedelta(hours=24)

OPT_OUT_KEYWORDS = {
    "stop", "unsubscribe", "cancel", "opt out", "optout",
    "parar", "pare", "sair", "cancelar", "descadastrar", "nao quero mais",
}
OPT_IN_KEYWORDS = {"start", "subscribe", "opt in", "optin", "voltar", "aceito"}

OPT_OUT_CONFIRMATION = {
    "pt": "Pronto! Você não receberá mais mensagens promocionais nossas por aqui. "
          "Se mudar de ideia, envie VOLTAR.",
    "en": "Done! You won't receive promotional messages from us here anymore. "
          "If you change your mind, reply START.",
}


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]", "", text.lower()).strip()


def is_opt_out(text: str | None) -> bool:
    return bool(text) and _normalize(text) in OPT_OUT_KEYWORDS


def is_opt_in(text: str | None) -> bool:
    return bool(text) and _normalize(text) in OPT_IN_KEYWORDS


def opt_out_reply(text: str) -> str:
    return OPT_OUT_CONFIRMATION["en" if _normalize(text) in {
        "stop", "unsubscribe", "cancel", "opt out", "optout"
    } else "pt"]


def _aware(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


async def last_inbound_at(
    db: AsyncSession, tenant_id: str, *, conv_id: str | None = None, sender_id: str | None = None,
) -> datetime | None:
    """Timestamp of the customer's last message (by conversation or by wa_id/IGSID)."""
    q = select(Message.created_at).where(
        Message.tenant_id == tenant_id, Message.direction == "inbound",
        Message.is_within_24h_window.is_(True),  # histórico importado do app não abre a janela
    )
    if conv_id:
        q = q.where(Message.conversation_id == conv_id)
    elif sender_id:
        q = q.where(Message.wa_id == sender_id)
    else:
        return None
    row = (await db.execute(q.order_by(desc(Message.created_at)).limit(1))).first()
    return _aware(row[0]) if row else None


async def is_within_window(
    db: AsyncSession, tenant_id: str, *, conv_id: str | None = None, sender_id: str | None = None,
) -> bool:
    last = await last_inbound_at(db, tenant_id, conv_id=conv_id, sender_id=sender_id)
    return bool(last) and datetime.now(timezone.utc) - last <= SERVICE_WINDOW


async def require_whatsapp_window(
    db: AsyncSession, tenant_id: str, *, conv_id: str | None = None, sender_id: str | None = None,
) -> None:
    if not await is_within_window(db, tenant_id, conv_id=conv_id, sender_id=sender_id):
        raise HTTPException(422, detail={
            "code": "outside_24h_window",
            "message": t(
                "Janela de 24h expirada — o cliente não responde há mais de 24 horas. "
                "Envie um template aprovado para reabrir a conversa.",
                "24-hour window expired — the customer hasn't replied in over 24 hours. "
                "Send an approved template to reopen the conversation.",
            ),
        })


async def require_instagram_window(
    db: AsyncSession, tenant_id: str, *, conv_id: str | None = None, sender_id: str | None = None,
) -> None:
    if not await is_within_window(db, tenant_id, conv_id=conv_id, sender_id=sender_id):
        raise HTTPException(422, detail={
            "code": "outside_24h_window",
            "message": t(
                "O Instagram só permite responder em até 24h após a última mensagem do cliente.",
                "Instagram only allows replies within 24 hours of the customer's last message.",
            ),
        })


def no_opt_in_risks() -> str:
    return t(
        "A Meta exige opt-in para mensagens iniciadas pela empresa. Sem ele, quem recebe tende a bloquear "
        "ou denunciar: a qualidade do número cai, o limite diário de envios diminui e a Meta pode restringir "
        "ou banir o número (às vezes a conta do WhatsApp Business inteira). Pela LGPD, a responsabilidade "
        "pelo contato sem consentimento é da empresa que envia.",
        "Meta requires opt-in for business-initiated messages. Without it, recipients tend to block or "
        "report you: the number's quality drops, its daily sending limit shrinks and Meta may restrict or "
        "ban the number (sometimes the whole WhatsApp Business account). Under data protection law, the "
        "sending business is responsible for contacting people without consent.",
    )


def require_template_consent(lead: Lead | None, *, accept_risk: bool = False) -> bool:
    """
    Templates (mensagens iniciadas pela empresa): opt-out bloqueia sempre.
    Sem opt-in, só envia se a empresa aceitar o risco explicitamente.
    Retorna True quando o envio vai sem opt-in (para registrar na mensagem).
    """
    if lead is not None and lead.whatsapp_opted_out_at is not None:
        raise HTTPException(409, detail={
            "code": "opted_out",
            "message": t(
                "Este contato pediu para não receber mensagens (opt-out).",
                "This contact asked not to receive messages (opted out).",
            ),
        })
    if lead is not None and lead.whatsapp_opt_in:
        return False
    if accept_risk:
        return True
    raise HTTPException(422, detail={
        "code": "opt_in_required",
        "can_accept_risk": True,
        "message": t(
            "Este contato não tem opt-in registrado para WhatsApp. ",
            "This contact has no WhatsApp opt-in on record. ",
        ) + no_opt_in_risks(),
    })


NO_OPT_IN_PAYLOAD = {"sent_without_opt_in": True}


def mark_opt_in(lead: Lead, source: str) -> None:
    lead.whatsapp_opt_in = True
    lead.whatsapp_opt_in_at = datetime.now(timezone.utc)
    lead.whatsapp_opt_in_source = source
    lead.whatsapp_opted_out_at = None


def mark_opt_out(lead: Lead) -> None:
    lead.whatsapp_opt_in = False
    lead.whatsapp_opted_out_at = datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Erros de envio da Meta → resposta clara para o usuário (nunca "sent" falso)
# ---------------------------------------------------------------------------

_META_ERROR_HINTS: dict[int, tuple[str, str]] = {
    133010: (
        "O número não está registrado na Cloud API. Em Conexões Meta → WhatsApp, clique em Registrar número.",
        "The number is not registered on the Cloud API. In Meta Connections → WhatsApp, click Register number.",
    ),
    133005: (
        "O PIN não confere com o da verificação em duas etapas do número.",
        "The PIN does not match the number's two-step verification PIN.",
    ),
    131030: (
        "O destinatário não está na lista de números de teste do app (modo desenvolvimento). Adicione-o no painel da Meta.",
        "The recipient is not in the app's test number list (development mode). Add it in the Meta dashboard.",
    ),
    131047: (
        "Janela de 24h expirada — envie um template aprovado.",
        "24-hour window expired — send an approved template.",
    ),
    132001: (
        "Template não encontrado ou não aprovado nesse idioma. Sincronize os templates.",
        "Template not found or not approved in this language. Sync your templates.",
    ),
    190: (
        "Token da Meta expirado ou inválido. Reconecte em Conexões Meta.",
        "Meta token expired or invalid. Reconnect in Meta Connections.",
    ),
    131044: (
        "A conta do WhatsApp está sem forma de pagamento válida, e a Meta exige uma para as ligações.",
        "The WhatsApp account has no valid payment method, which Meta requires for calls.",
    ),
    131055: (
        "Este número usa SIP, então as ligações não funcionam pela API.",
        "This number uses SIP, so calls don't work through the API.",
    ),
    138006: (
        "O contato ainda não permitiu ligações deste número. Peça a permissão pelo WhatsApp antes de ligar.",
        "This contact hasn't allowed calls from this number yet. Ask for permission on WhatsApp before calling.",
    ),
    138037: (
        "O número atingiu o limite diário de ligações da Meta. Tente de novo mais tarde.",
        "This number reached Meta's daily call limit. Try again later.",
    ),
    138000: (
        "As ligações não estão ativas neste número. Ative em Conexões Meta → WhatsApp.",
        "Calling is not enabled on this number. Turn it on in Meta Connections → WhatsApp.",
    ),
    138002: (
        "O número atingiu o limite de chamadas simultâneas. Tente de novo em instantes.",
        "This number reached its concurrent call limit. Try again shortly.",
    ),
    138004: (
        "A chamada não conectou. Verifique a rede e tente de novo.",
        "The call failed to connect. Check your network and try again.",
    ),
    138007: (
        "O áudio não conectou a tempo e a chamada foi encerrada.",
        "The audio didn't connect in time and the call ended.",
    ),
    138014: (
        "A Meta pausou temporariamente as ligações deste número por baixa qualidade.",
        "Meta temporarily paused calling on this number due to low quality.",
    ),
    138015: (
        "A Meta só ativa ligações em contas com limite de 2.000 destinatários por dia ou mais.",
        "Meta only enables calling on accounts with a limit of 2,000 recipients per day or more.",
    ),
    138018: (
        "O app ainda não está pronto para ligações: falta assinar o webhook de chamadas.",
        "The app isn't ready for calling yet: the calls webhook isn't subscribed.",
    ),
}


def meta_send_error(resp: dict | None = None, exc: Exception | None = None) -> HTTPException:
    """HTTPException 502 com a mensagem da Meta (e uma dica quando o código é conhecido)."""
    err = (resp or {}).get("error") or {}
    code = err.get("code")
    meta_message = err.get("error_user_msg") or err.get("message") or (str(exc) if exc else "") or "unknown error"
    hint = _META_ERROR_HINTS.get(code) if isinstance(code, int) else None
    message = t(*hint) if hint else t(
        f"A Meta recusou o envio: {meta_message}", f"Meta rejected the message: {meta_message}",
    )
    return HTTPException(502, detail={
        "code": "meta_error",
        "meta_code": code,
        "meta_message": meta_message,
        "message": message,
    })
