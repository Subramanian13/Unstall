from alembic import context
from sqlalchemy import create_engine, pool

from backend.app.chat import models as chat_models  # Register chat tables for metadata comparison.
from backend.app.db.session import database_url
from backend.app.models.entities import Base

CHECKPOINT_TABLES = {"checkpoint_migrations", "checkpoints", "checkpoint_blobs", "checkpoint_writes"}


def include_name(name, kind, _parents):
    return kind != "table" or name not in CHECKPOINT_TABLES


if context.is_offline_mode():
    context.configure(url=database_url(), target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, include_name=include_name)
        with context.begin_transaction():
            context.run_migrations()
