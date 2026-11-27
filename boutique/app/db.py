"""Pool de connexions PostgreSQL, ouvert une seule fois au démarrage."""
from pathlib import Path

from fastapi import Request
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config


def creer_pool() -> ConnectionPool:
    # conninfo vide : libpq lit PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD
    pool = ConnectionPool(
        conninfo="",
        min_size=config.POOL_MIN,
        max_size=config.POOL_MAX,
        kwargs={"row_factory": dict_row},
        open=False,
    )
    pool.open(wait=True, timeout=30)
    return pool


def initialiser_schema(pool: ConnectionPool) -> None:
    sql = (Path(__file__).parent / "schema.sql").read_text()
    with pool.connection() as conn:
        conn.execute(sql)


def connexion_db(request: Request):
    """Dépendance FastAPI : une connexion du pool pour la durée de la requête.

    Commit si la route se termine normalement, rollback si elle lève une exception.
    """
    with request.app.state.pool.connection() as conn:
        yield conn
