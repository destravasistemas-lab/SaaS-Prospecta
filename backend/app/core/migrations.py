"""
Alterações de tabela que rodam a cada subida da API (a lista _MIGRATIONS de main.py).

Antes, as 81 instruções rodavam juntas numa transação só. O primeiro ALTER TABLE em uma tabela
a segurava até o fim; se um ALTER seguinte esperasse uma conexão antiga soltar outra tabela, todas as
requisições da versão velha (que continua atendendo durante o deploy) ficavam presas atrás dele, e o
deploy ficava 15 minutos sem subir.

Agora cada instrução roda sozinha, numa transação curta e com limite de espera por lock; se estourar,
tenta de novo e, esgotadas as tentativas, a subida falha logo (o Render mantém a versão anterior no ar).
Coluna ou índice que já existe nem é tocado: a consulta ao catálogo não trava ninguém.
"""
import asyncio
import logging
import re

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

logger = logging.getLogger(__name__)

LOCK_TIMEOUT = "5s"   # quanto cada instrução espera por uma tabela ocupada antes de desistir da tentativa
ATTEMPTS = 6          # tentativas por instrução, com espera crescente entre elas

_ADD_COLUMN = re.compile(r"^\s*ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+(\w+)", re.I)
_CREATE_INDEX = re.compile(r"^\s*CREATE\s+(?:UNIQUE\s+)?INDEX\s+IF\s+NOT\s+EXISTS\s+(\w+)", re.I)
_DROP_DEFAULT = re.compile(r"^\s*ALTER\s+TABLE\s+(\w+)\s+ALTER\s+COLUMN\s+(\w+)\s+DROP\s+DEFAULT\s*$", re.I)
_SET_DEFAULT = re.compile(r"^\s*ALTER\s+TABLE\s+(\w+)\s+ALTER\s+COLUMN\s+(\w+)\s+SET\s+DEFAULT\s+(.+?)\s*$", re.I | re.S)
_SET_NOT_NULL = re.compile(r"^\s*ALTER\s+TABLE\s+(\w+)\s+ALTER\s+COLUMN\s+(\w+)\s+SET\s+NOT\s+NULL\s*$", re.I)


def is_lock_timeout(exc: BaseException) -> bool:
    """Estouro do lock_timeout do Postgres (SQLSTATE 55P03)."""
    orig = getattr(exc, "orig", exc)
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return code == "55P03" or "lock timeout" in str(exc).lower()


async def _column_state(conn, table: str, column: str):
    """(is_nullable, column_default) da coluna, ou None se ela não existe."""
    found = await conn.execute(
        text("SELECT is_nullable, column_default FROM information_schema.columns "
             "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table.lower(), "c": column.lower()},
    )
    return found.first()


async def _already_applied(conn, sql: str) -> bool:
    """O que a instrução faria já está feito? Só lê o catálogo, sem trancar a tabela."""
    if m := _DROP_DEFAULT.match(sql):
        state = await _column_state(conn, m[1], m[2])
        return state is not None and state[1] is None
    if m := _SET_NOT_NULL.match(sql):
        state = await _column_state(conn, m[1], m[2])
        return state is not None and state[0] == "NO"
    if m := _SET_DEFAULT.match(sql):
        state = await _column_state(conn, m[1], m[2])
        return state is not None and state[1] is not None and state[1].lower() == m[3].lower()
    if m := _ADD_COLUMN.match(sql):
        found = await conn.execute(
            text("SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
                 "AND table_name = :t AND column_name = :c"),
            {"t": m[1].lower(), "c": m[2].lower()},
        )
        return found.first() is not None
    if m := _CREATE_INDEX.match(sql):
        found = await conn.execute(
            text("SELECT 1 FROM pg_indexes WHERE schemaname = current_schema() AND indexname = :n"),
            {"n": m[1].lower()},
        )
        return found.first() is not None
    return False


async def run_migrations(engine, statements: list[str], *, lock_timeout: str = LOCK_TIMEOUT,
                         attempts: int = ATTEMPTS, sleep=asyncio.sleep) -> tuple[int, int]:
    """Roda as instruções em ordem. Devolve (executadas, puladas por já existirem)."""
    postgres = engine.dialect.name == "postgresql"
    executed = skipped = 0
    for sql in statements:
        for attempt in range(1, attempts + 1):
            try:
                async with engine.begin() as conn:
                    if postgres:
                        if await _already_applied(conn, sql):
                            skipped += 1
                            break
                        await conn.execute(text(f"SET LOCAL lock_timeout = '{lock_timeout}'"))
                    await conn.execute(text(sql))
                executed += 1
                break
            except DBAPIError as exc:
                if not is_lock_timeout(exc) or attempt == attempts:
                    raise
                logger.warning("Migração esperando outra conexão soltar a tabela (tentativa %d/%d): %s",
                               attempt, attempts, " ".join(sql.split())[:90])
                await sleep(2 * attempt)
    logger.info("Migrações: %d executadas, %d puladas (já aplicadas)", executed, skipped)
    return executed, skipped
