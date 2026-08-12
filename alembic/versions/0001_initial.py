"""Create users, sessions, and the original exchange credential schema."""

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # IF NOT EXISTS makes the baseline safe for pre-Alembic QuantCanvas databases.
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'user')),
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            last_login_at TEXT
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            csrf_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS sessions_user_id ON sessions(user_id)")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS exchange_credentials (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            exchange TEXT NOT NULL,
            environment TEXT NOT NULL,
            api_key_encrypted BLOB NOT NULL,
            api_secret_encrypted BLOB NOT NULL,
            api_passphrase_encrypted BLOB,
            api_key_hint TEXT NOT NULL,
            verified_at TEXT,
            verification_status TEXT NOT NULL DEFAULT 'unverified',
            verification_message TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, exchange)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS exchange_credentials")
    op.execute("DROP INDEX IF EXISTS sessions_user_id")
    op.execute("DROP TABLE IF EXISTS sessions")
    op.execute("DROP TABLE IF EXISTS users")
