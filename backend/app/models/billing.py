"""Planos do Prospecta (editáveis pelo super admin)."""
from datetime import date, datetime, timezone

import uuid

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Plan(Base):
    __tablename__ = "plans"

    code: Mapped[str] = mapped_column(String(30), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    price_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    # {"users": 5, "clients": 0, "ai_tokens": 3000000}; None/ausente = sem limite
    limits: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # Módulos incluídos (whatsapp, instagram, ads, ia)
    modules: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # Itens extras de texto livre mostrados no card
    extras: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    highlight: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # company: plano de uma empresa (página de preços); sub_account: plano de subconta de agência
    audience: Mapped[str] = mapped_column(String(20), nullable=False, default="company")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class SubAccountOrder(Base):
    """Pedido de subconta da agência. A subconta só é criada quando o Asaas confirma o pagamento."""

    __tablename__ = "sub_account_orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    parent_account_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    plan_code: Mapped[str] = mapped_column(String(30), nullable=False)
    brand_name: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    username: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    # Só o hash: a senha em texto nunca fica guardada enquanto o pagamento não chega
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    asaas_subscription_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    asaas_payment_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")  # pending | paid | canceled | failed
    account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIPackPurchase(Base):
    """Pacote extra de atendimentos com IA, pago por Pix no Asaas."""

    __tablename__ = "ai_pack_purchases"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")  # pending | paid | canceled
    asaas_payment_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BillingPayment(Base):
    """Cada cobrança do Asaas que o sistema viu (webhook, conferência na tela ou sincronização).

    É o histórico de pagamentos do super admin: mensalidades, pacotes de IA e cobranças
    criadas direto no Asaas. Uma linha por cobrança, atualizada a cada aviso.
    """

    __tablename__ = "billing_payments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    asaas_payment_id: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    # Sem FK: o histórico fica mesmo se a conta for apagada
    account_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="other")  # subscription | ai_pack | other
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    billing_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    paid_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    invoice_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_event: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # Paga pelo débito do Pix Automático (o Asaas não marca isso na cobrança)
    pix_automatic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # O Asaas avisou que a cobrança no cartão foi recusada
    card_refused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (Index("ix_billing_payments_status_paid", "status", "paid_on"),)
