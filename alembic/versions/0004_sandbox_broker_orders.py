"""Create durable sandbox broker order intents and submission attempts."""

from alembic import op

revision = "0004_sandbox_broker_orders"
down_revision = "0003_paper_trading_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS broker_orders (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            exchange TEXT NOT NULL,
            environment TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL CHECK(side IN ('buy','sell')),
            order_type TEXT NOT NULL CHECK(order_type IN ('market','limit')),
            quantity REAL NOT NULL CHECK(quantity > 0),
            limit_price REAL,
            time_in_force TEXT,
            reduce_only INTEGER NOT NULL DEFAULT 0,
            client_order_id TEXT NOT NULL,
            request_fingerprint TEXT NOT NULL,
            exchange_order_id TEXT,
            status TEXT NOT NULL CHECK(status IN
                ('prepared','open','partially_filled','filled','cancelled','rejected','uncertain')),
            filled REAL NOT NULL DEFAULT 0,
            remaining REAL,
            average_price REAL,
            last_error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, exchange, client_order_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS broker_orders_user_status ON broker_orders(user_id,status,id)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS broker_order_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id TEXT NOT NULL REFERENCES broker_orders(id) ON DELETE CASCADE,
            attempt_no INTEGER NOT NULL,
            status TEXT NOT NULL CHECK(status IN
                ('prepared','acknowledged','uncertain','rejected')),
            exchange_order_id TEXT,
            error_class TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(order_id, attempt_no)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS broker_attempts_order_id ON broker_order_attempts(order_id,id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS broker_attempts_order_id")
    op.execute("DROP TABLE IF EXISTS broker_order_attempts")
    op.execute("DROP INDEX IF EXISTS broker_orders_user_status")
    op.execute("DROP TABLE IF EXISTS broker_orders")
