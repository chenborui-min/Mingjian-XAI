"""Track acknowledged publication time for durable queued-intent reconciliation."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("outbox")}
    if "delivered_at" not in columns:
        op.add_column("outbox", sa.Column("delivered_at", sa.Float(), nullable=True))


def downgrade():
    raise RuntimeError("Delivery history is retained; downgrade requires an explicit migration")
