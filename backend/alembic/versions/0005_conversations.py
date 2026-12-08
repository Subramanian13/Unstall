"""Persist actor-owned chats, durable turns and operational updates."""
from alembic import op

from backend.app.chat.models import Conversation, Notice, Subscription, Turn

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

TABLES = (Conversation.__table__, Turn.__table__, Subscription.__table__, Notice.__table__)


def upgrade():
    for table in TABLES:
        table.create(op.get_bind())


def downgrade():
    for table in reversed(TABLES):
        table.drop(op.get_bind())
