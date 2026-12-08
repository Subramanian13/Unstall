from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from sqlalchemy.engine import make_url

from backend.app.db.session import database_url


def checkpoint_dsn() -> str:
    return make_url(database_url()).set(drivername="postgresql").render_as_string(hide_password=False)


def checkpoint_saver():
    return AsyncPostgresSaver.from_conn_string(checkpoint_dsn())


@asynccontextmanager
async def execution_lock(investigation_id):
    async with await AsyncConnection.connect(
        checkpoint_dsn(), autocommit=True, connect_timeout=3,
    ) as connection:
        cursor = await connection.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))",
            (f"unstall/investigation/{investigation_id}",),
        )
        locked = (await cursor.fetchone())[0]
        yield locked
