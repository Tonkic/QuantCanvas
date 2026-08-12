"""Create the persistent paper trading ledger."""

from alembic import op

revision = "0003_paper_trading_ledger"
down_revision = "0002_generic_exchange_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS paper_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            strategy_id TEXT NOT NULL,
            strategy_version TEXT NOT NULL,
            strategy_config TEXT NOT NULL,
            initial_cash REAL NOT NULL CHECK(initial_cash > 0),
            fee_rate REAL NOT NULL CHECK(fee_rate >= 0),
            slippage_rate REAL NOT NULL CHECK(slippage_rate >= 0),
            risk_fraction REAL NOT NULL CHECK(risk_fraction > 0 AND risk_fraction <= 1),
            max_position_fraction REAL NOT NULL CHECK(max_position_fraction > 0),
            status TEXT NOT NULL DEFAULT 'stopped'
                CHECK(status IN ('stopped', 'running', 'failed')),
            last_error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            started_at TEXT,
            stopped_at TEXT,
            activation_timestamp INTEGER
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS paper_runs_user_id ON paper_runs(user_id, id)")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS paper_bars (
            run_id INTEGER NOT NULL REFERENCES paper_runs(id) ON DELETE CASCADE,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            timestamp INTEGER NOT NULL,
            open REAL NOT NULL,
            high REAL NOT NULL,
            low REAL NOT NULL,
            close REAL NOT NULL,
            volume REAL NOT NULL,
            PRIMARY KEY(run_id, timestamp)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS paper_orders (
            id TEXT PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES paper_runs(id) ON DELETE CASCADE,
            sequence INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            action TEXT NOT NULL CHECK(action IN ('enter_long', 'enter_short', 'exit')),
            requested_quantity REAL,
            stop_loss REAL,
            take_profit REAL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('pending', 'filled', 'cancelled')),
            signal_timestamp INTEGER NOT NULL,
            fill_id TEXT REFERENCES paper_fills(id),
            UNIQUE(run_id, sequence)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS paper_orders_run_id ON paper_orders(run_id, sequence)")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS paper_fills (
            id TEXT PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES paper_runs(id) ON DELETE CASCADE,
            sequence INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL CHECK(side IN ('buy', 'sell')),
            quantity REAL NOT NULL CHECK(quantity > 0),
            price REAL NOT NULL CHECK(price > 0),
            fee REAL NOT NULL CHECK(fee >= 0),
            reason TEXT NOT NULL,
            timestamp INTEGER NOT NULL,
            UNIQUE(run_id, sequence)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS paper_fills_run_id ON paper_fills(run_id, sequence)")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS paper_account_snapshots (
            run_id INTEGER NOT NULL REFERENCES paper_runs(id) ON DELETE CASCADE,
            timestamp INTEGER NOT NULL,
            cash REAL NOT NULL,
            equity REAL NOT NULL,
            position_quantity REAL NOT NULL,
            average_price REAL NOT NULL,
            PRIMARY KEY(run_id, timestamp)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS paper_account_snapshots")
    op.execute("DROP INDEX IF EXISTS paper_fills_run_id")
    op.execute("DROP TABLE IF EXISTS paper_fills")
    op.execute("DROP INDEX IF EXISTS paper_orders_run_id")
    op.execute("DROP TABLE IF EXISTS paper_orders")
    op.execute("DROP TABLE IF EXISTS paper_bars")
    op.execute("DROP INDEX IF EXISTS paper_runs_user_id")
    op.execute("DROP TABLE IF EXISTS paper_runs")
