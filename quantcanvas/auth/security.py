from __future__ import annotations

import hashlib
import os
import secrets

from cryptography.fernet import Fernet
from pwdlib import PasswordHash

from .database import data_directory

password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    return password_hash.verify(password, encoded)


def random_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def credential_cipher() -> Fernet:
    environment_key = os.getenv("QUANTCANVAS_MASTER_KEY")
    if environment_key:
        return Fernet(environment_key.encode())
    key_path = data_directory() / ".master-key"
    if not key_path.exists():
        key_path.write_bytes(Fernet.generate_key())
        try:
            key_path.chmod(0o600)
        except OSError:
            pass
    return Fernet(key_path.read_bytes().strip())


def encrypt_secret(value: str) -> bytes:
    return credential_cipher().encrypt(value.encode())


def decrypt_secret(value: bytes) -> str:
    return credential_cipher().decrypt(value).decode()


def key_hint(value: str) -> str:
    if len(value) <= 8:
        return "•" * len(value)
    return f"{value[:4]}{'•' * 8}{value[-4:]}"
