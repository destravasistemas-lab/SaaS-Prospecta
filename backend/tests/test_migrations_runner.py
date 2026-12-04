"""
Alterações de tabela da subida da API: cada instrução numa transação curta, com limite de espera por lock,
sem tocar em coluna/índice que já existe e falhando logo (em vez de travar o deploy) se a tabela não soltar.
"""
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import DBAPIError

from app import main
from app.core import migrations


class LockTimeout(Exception):
    sqlstate = "55P03"


def lock_error() -> DBAPIError:
    return DBAPIError("ALTER TABLE", {}, LockTimeout("canceling statement due to lock timeout"))


class FakeResult:
    def __init__(self, found, row=(1,)):
        self._found, self._row = found, row

    def first(self):
        return self._row if self._found else None


class FakeEngine:
    """Registra o que cada transação executou. `busy` diz quantas vezes um ALTER bate numa tabela ocupada."""

    def __init__(self, dialect="postgresql", columns=(), indexes=(), busy=0, error: Exception | None = None,
                 states: dict | None = None):
        self.dialect = SimpleNamespace(name=dialect)
        self.transactions: list[list[str]] = []
        self.columns, self.indexes, self.busy, self.error = set(columns), set(indexes), busy, error
        self.states = states or {}  # coluna -> (is_nullable, column_default)

    @asynccontextmanager
    async def begin(self):
        log: list[str] = []
        self.transactions.append(log)
        yield FakeConn(self, log)


class FakeConn:
    def __init__(self, engine: FakeEngine, log: list[str]):
        self.engine, self.log = engine, log

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "is_nullable" in sql:
            return FakeResult(params["c"] in self.engine.states, self.engine.states.get(params["c"]))
        if "information_schema.columns" in sql:
            return FakeResult(params["c"] in self.engine.columns)
        if "pg_indexes" in sql:
            return FakeResult(params["n"] in self.engine.indexes)
        self.log.append(" ".join(sql.split()))
        if self.engine.error and sql.lstrip().upper().startswith("ALTER"):
            raise self.engine.error
        if self.engine.busy and sql.lstrip().upper().startswith("ALTER"):
            self.engine.busy -= 1
            raise lock_error()
        return FakeResult(False)


async def no_sleep(_seconds):
    return None


@pytest.mark.asyncio
async def test_existing_columns_and_indexes_are_not_touched():
    engine = FakeEngine(columns={"payment_method"}, indexes={"ix_old"})
    executed, skipped = await migrations.run_migrations(engine, [
        "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS payment_method VARCHAR(20)",
        "CREATE INDEX IF NOT EXISTS ix_old ON leads (name)",
        "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS card_label VARCHAR(40)",
    ], sleep=no_sleep)
    assert (executed, skipped) == (1, 2)
    ran = [sql for log in engine.transactions for sql in log if sql.startswith("ALTER")]
    assert ran == ["ALTER TABLE accounts ADD COLUMN IF NOT EXISTS card_label VARCHAR(40)"]  # só a coluna nova


@pytest.mark.asyncio
async def test_column_changes_already_in_place_are_not_run_again():
    engine = FakeEngine(states={
        "billing_status": ("YES", None),      # já sem default
        "use_own_key": ("NO", "false"),       # já NOT NULL e com default false
        "other_col": ("YES", None),           # ainda falta o NOT NULL
    })
    executed, skipped = await migrations.run_migrations(engine, [
        "ALTER TABLE accounts ALTER COLUMN billing_status DROP DEFAULT",
        "ALTER TABLE ai_configs ALTER COLUMN use_own_key SET DEFAULT FALSE",
        "ALTER TABLE ai_configs ALTER COLUMN use_own_key SET NOT NULL",
        "ALTER TABLE ai_configs ALTER COLUMN other_col SET NOT NULL",
        "ALTER TABLE ai_configs ALTER COLUMN missing_col SET NOT NULL",  # coluna ausente: deixa o Postgres decidir
    ], sleep=no_sleep)
    assert (executed, skipped) == (2, 3)
    ran = [sql for log in engine.transactions for sql in log if sql.startswith("ALTER")]
    assert ran == ["ALTER TABLE ai_configs ALTER COLUMN other_col SET NOT NULL",
                   "ALTER TABLE ai_configs ALTER COLUMN missing_col SET NOT NULL"]


@pytest.mark.asyncio
async def test_each_statement_has_its_own_short_transaction_with_a_lock_limit():
    engine = FakeEngine()
    await migrations.run_migrations(engine, [
        "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS a INT",
        "ALTER TABLE leads ADD COLUMN IF NOT EXISTS b INT",
    ], sleep=no_sleep)
    assert len(engine.transactions) == 2  # uma transação por instrução, não uma para todas
    for log in engine.transactions:
        assert log[0] == f"SET LOCAL lock_timeout = '{migrations.LOCK_TIMEOUT}'" and log[1].startswith("ALTER TABLE")


@pytest.mark.asyncio
async def test_busy_table_is_retried_with_growing_waits_and_then_applied():
    engine = FakeEngine(busy=2)
    waits: list[int] = []

    async def record(seconds):
        waits.append(seconds)

    executed, _ = await migrations.run_migrations(
        engine, ["ALTER TABLE accounts ADD COLUMN IF NOT EXISTS a INT"], sleep=record)
    assert executed == 1 and waits == [2, 4]


@pytest.mark.asyncio
async def test_gives_up_after_the_attempts_so_the_deploy_fails_fast():
    engine = FakeEngine(busy=99)
    waits: list[int] = []

    async def record(seconds):
        waits.append(seconds)

    with pytest.raises(DBAPIError):
        await migrations.run_migrations(engine, ["ALTER TABLE accounts ADD COLUMN IF NOT EXISTS a INT"],
                                        attempts=3, sleep=record)
    assert waits == [2, 4]  # 3 tentativas, 2 esperas


@pytest.mark.asyncio
async def test_a_real_sql_error_is_not_retried():
    boom = DBAPIError("ALTER TABLE", {}, ValueError("syntax error"))
    engine = FakeEngine(error=boom)
    with pytest.raises(DBAPIError):
        await migrations.run_migrations(engine, ["ALTER TABLE accounts ADD COLUMN IF NOT EXISTS a INT"],
                                        sleep=no_sleep)
    assert len(engine.transactions) == 1


@pytest.mark.asyncio
async def test_non_postgres_engines_just_run_the_statements():
    engine = FakeEngine(dialect="sqlite")
    executed, skipped = await migrations.run_migrations(engine, ["UPDATE leads SET name = name"], sleep=no_sleep)
    assert (executed, skipped) == (1, 0)
    assert engine.transactions == [["UPDATE leads SET name = name"]]  # sem SET LOCAL nem consulta ao catálogo


def test_lock_timeout_detection():
    assert migrations.is_lock_timeout(lock_error())
    assert migrations.is_lock_timeout(Exception("canceling statement due to lock timeout"))
    assert not migrations.is_lock_timeout(DBAPIError("x", {}, ValueError("syntax error")))


def test_every_add_column_and_index_in_the_real_list_is_recognised():
    """Se alguém escrever a instrução num formato que o executor não reconhece, ela voltaria a trancar a tabela."""
    add_columns = [s for s in main._MIGRATIONS if "ADD COLUMN IF NOT EXISTS" in s.upper()]
    indexes = [s for s in main._MIGRATIONS if "INDEX IF NOT EXISTS" in s.upper()]
    alter_column = [s for s in main._MIGRATIONS if "ALTER COLUMN" in s.upper()]
    assert len(add_columns) > 50 and len(indexes) >= 5 and len(alter_column) >= 3
    assert all(migrations._ADD_COLUMN.match(s) for s in add_columns)
    assert all(migrations._CREATE_INDEX.match(s) for s in indexes)
    assert all(migrations._DROP_DEFAULT.match(s) or migrations._SET_DEFAULT.match(s) or migrations._SET_NOT_NULL.match(s)
               for s in alter_column)
