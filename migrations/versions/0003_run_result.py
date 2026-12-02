"""Save the worker's support result on each run."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_run_result"
down_revision = "0002_run_events"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("runs", sa.Column("result", postgresql.JSONB(), nullable=True))


def downgrade():
    op.drop_column("runs", "result")
