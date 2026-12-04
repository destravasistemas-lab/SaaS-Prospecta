"""
Franquia de IA da agência e das subcontas: subconta com plano próprio gasta só a franquia dela;
empresa-filha antiga (sem plano próprio) continua dividindo a franquia da agência.
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.account import Account
from app.models.ai import AIConfig
from app.services import ai_platform
from app.services.billing import seed_plans


async def _setup(db_session, *, sub_plan: str | None):
    await seed_plans(db_session)
    paid_until = datetime.now(timezone.utc) + timedelta(days=20)
    agency = Account(id=str(uuid.uuid4()), brand_name="Agencia", billing_status="active",
                     billing_plan="agencia", paid_until=paid_until)
    child = Account(id=str(uuid.uuid4()), brand_name="Cliente", parent_account_id=agency.id,
                    plan_type="dependente", billing_plan=sub_plan,
                    billing_status="active" if sub_plan else None,
                    paid_until=paid_until if sub_plan else None)
    db_session.add_all([agency, child])
    await db_session.flush()
    month = ai_platform.month_ref()
    db_session.add(AIConfig(account_id=agency.id, month_ref=month, platform_tokens_month=1_000_000))
    db_session.add(AIConfig(account_id=child.id, month_ref=month, platform_tokens_month=5_000_000))
    await db_session.flush()
    return agency, child


@pytest.mark.asyncio
async def test_paid_subaccount_usage_is_not_charged_to_the_agency(db_session):
    agency, sub = await _setup(db_session, sub_plan="sub_pro")

    a = await ai_platform.allowance(db_session, agency.id)
    assert (a.included, a.used) == (60_000_000, 1_000_000)  # só o que a própria agência gastou

    s = await ai_platform.allowance(db_session, sub.id)
    assert (s.included, s.used, s.billing_account_id) == (6_000_000, 5_000_000, sub.id)
    assert s.remaining == 1_000_000


@pytest.mark.asyncio
async def test_legacy_child_still_shares_the_agency_franchise(db_session):
    agency, legacy = await _setup(db_session, sub_plan=None)

    a = await ai_platform.allowance(db_session, agency.id)
    assert a.used == 6_000_000  # agência 1 milhão + filha antiga 5 milhões

    child = await ai_platform.allowance(db_session, legacy.id)  # a filha antiga vê a franquia da agência
    assert (child.included, child.used, child.billing_account_id) == (60_000_000, 6_000_000, agency.id)


@pytest.mark.asyncio
async def test_empty_string_plan_counts_as_no_plan(db_session):
    agency, child = await _setup(db_session, sub_plan=None)
    child.billing_plan = ""  # billing_account() trata vazio como sem plano
    await db_session.flush()

    assert (await ai_platform.allowance(db_session, agency.id)).used == 6_000_000
