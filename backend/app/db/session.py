import os
from functools import lru_cache

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session


def database_url() -> str:
    return os.environ["DATABASE_URL"]


@lru_cache
def engine():
    return create_engine(database_url(), pool_pre_ping=True, connect_args={"connect_timeout": 3})


def session() -> Session:
    return Session(engine())


def database_ready() -> bool:
    try:
        with engine().connect() as connection:
            return inspect(connection).has_table("alembic_version") and bool(
                connection.scalar(text("SELECT version_num FROM alembic_version"))
            )
    except (KeyError, SQLAlchemyError):
        return False
