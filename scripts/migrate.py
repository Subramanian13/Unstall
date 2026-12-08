import asyncio

from alembic import command
from alembic.config import Config

from backend.app.agent.checkpoints import checkpoint_saver


async def setup_checkpointer():
    async with checkpoint_saver() as saver:
        await saver.setup()


if __name__ == "__main__":
    command.upgrade(Config("alembic.ini"), "head")
    asyncio.run(setup_checkpointer())
