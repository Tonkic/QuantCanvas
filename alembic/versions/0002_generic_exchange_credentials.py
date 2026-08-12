"""Store arbitrary CCXT credentials as one encrypted JSON payload."""

import json

import sqlalchemy as sa

from alembic import op

revision = "0002_generic_exchange_credentials"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def _columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {column["name"] for column in inspector.get_columns("exchange_credentials")}


def _create_generic_table() -> None:
    op.execute(
        """
        CREATE TABLE exchange_credentials (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            exchange TEXT NOT NULL,
            environment TEXT NOT NULL,
            credentials_encrypted BLOB NOT NULL,
            api_key_hint TEXT NOT NULL,
            verified_at TEXT,
            verification_status TEXT NOT NULL DEFAULT 'unverified',
            verification_message TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, exchange)
        )
        """
    )


def upgrade() -> None:
    columns = _columns()
    if "credentials_encrypted" in columns:
        return

    connection = op.get_bind()
    rows = connection.execute(sa.text("SELECT * FROM exchange_credentials")).mappings().all()
    op.rename_table("exchange_credentials", "exchange_credentials_legacy")
    _create_generic_table()

    from quantcanvas.auth.security import decrypt_secret, encrypt_secret

    insert = sa.text(
        """INSERT INTO exchange_credentials
        (id,user_id,exchange,environment,credentials_encrypted,api_key_hint,verified_at,
         verification_status,verification_message,updated_at)
        VALUES(:id,:user_id,:exchange,:environment,:credentials_encrypted,:api_key_hint,
         :verified_at,:verification_status,:verification_message,:updated_at)"""
    )
    for row in rows:
        credentials = {
            "apiKey": decrypt_secret(row["api_key_encrypted"]),
            "secret": decrypt_secret(row["api_secret_encrypted"]),
        }
        passphrase = row.get("api_passphrase_encrypted")
        if passphrase:
            credentials["password"] = decrypt_secret(passphrase)
        connection.execute(
            insert,
            {
                **{
                    key: row[key]
                    for key in (
                        "id",
                        "user_id",
                        "exchange",
                        "environment",
                        "api_key_hint",
                        "verified_at",
                        "verification_status",
                        "verification_message",
                        "updated_at",
                    )
                },
                "credentials_encrypted": encrypt_secret(
                    json.dumps(credentials, separators=(",", ":"))
                ),
            },
        )
    op.drop_table("exchange_credentials_legacy")


def downgrade() -> None:
    if "credentials_encrypted" not in _columns():
        return
    connection = op.get_bind()
    rows = connection.execute(sa.text("SELECT * FROM exchange_credentials")).mappings().all()
    op.rename_table("exchange_credentials", "exchange_credentials_generic")
    op.execute(
        """CREATE TABLE exchange_credentials (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            exchange TEXT NOT NULL, environment TEXT NOT NULL,
            api_key_encrypted BLOB NOT NULL, api_secret_encrypted BLOB NOT NULL,
            api_passphrase_encrypted BLOB, api_key_hint TEXT NOT NULL, verified_at TEXT,
            verification_status TEXT NOT NULL DEFAULT 'unverified', verification_message TEXT,
            updated_at TEXT NOT NULL, UNIQUE(user_id, exchange))"""
    )
    from quantcanvas.auth.security import decrypt_secret, encrypt_secret

    for row in rows:
        credentials = json.loads(decrypt_secret(row["credentials_encrypted"]))
        connection.execute(
            sa.text("""INSERT INTO exchange_credentials VALUES
            (:id,:user_id,:exchange,:environment,:api_key,:secret,:password,:hint,
             :verified_at,:status,:message,:updated_at)"""),
            {
                "id": row["id"],
                "user_id": row["user_id"],
                "exchange": row["exchange"],
                "environment": row["environment"],
                "api_key": encrypt_secret(credentials.get("apiKey", "")),
                "secret": encrypt_secret(credentials.get("secret", "")),
                "password": encrypt_secret(credentials["password"])
                if credentials.get("password")
                else None,
                "hint": row["api_key_hint"],
                "verified_at": row["verified_at"],
                "status": row["verification_status"],
                "message": row["verification_message"],
                "updated_at": row["updated_at"],
            },
        )
    op.drop_table("exchange_credentials_generic")
