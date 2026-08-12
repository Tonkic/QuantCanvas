"""Persist the public market exchange used by each paper run."""

from alembic import op

revision = "0006_paper_market_exchange"
down_revision = "0005_history_download_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE paper_runs ADD COLUMN market_exchange TEXT NOT NULL DEFAULT 'binance'")


def downgrade() -> None:
    with op.batch_alter_table("paper_runs") as batch:
        batch.drop_column("market_exchange")
