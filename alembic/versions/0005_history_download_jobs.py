"""Create persistent CCXT history download jobs."""

from alembic import op

revision = "0005_history_download_jobs"
down_revision = "0004_sandbox_broker_orders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS history_download_jobs (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            exchange TEXT NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            cursor_at TEXT,
            status TEXT NOT NULL CHECK(status IN
                ('queued','running','cancelling','cancelled','completed','failed')),
            page_size INTEGER NOT NULL CHECK(page_size BETWEEN 1 AND 1000),
            rows_downloaded INTEGER NOT NULL DEFAULT 0,
            pages_downloaded INTEGER NOT NULL DEFAULT 0,
            error_code TEXT,
            error_message TEXT,
            cancel_requested INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS history_jobs_user_created "
        "ON history_download_jobs(user_id,created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS history_jobs_status_created "
        "ON history_download_jobs(status,created_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS history_jobs_status_created")
    op.execute("DROP INDEX IF EXISTS history_jobs_user_created")
    op.execute("DROP TABLE IF EXISTS history_download_jobs")
