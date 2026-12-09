from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.core.crypto import (
    CryptoConfigurationError,
    SecretDecryptionError,
    decrypt_secret,
    encrypt_secret,
)


def test_encrypt_and_decrypt_roundtrip() -> None:
    key = Fernet.generate_key().decode("utf-8")
    secret = "s3cr3t-smtp-password!"
    token = encrypt_secret(secret, key)
    assert token != secret
    assert secret not in token
    assert decrypt_secret(token, key) == secret


def test_decrypt_with_wrong_key_raises() -> None:
    key1 = Fernet.generate_key().decode("utf-8")
    key2 = Fernet.generate_key().decode("utf-8")
    token = encrypt_secret("my-pass", key1)
    with pytest.raises(SecretDecryptionError):
        decrypt_secret(token, key2)


def test_missing_or_placeholder_key_raises() -> None:
    with pytest.raises(CryptoConfigurationError):
        encrypt_secret("secret", "")
    with pytest.raises(CryptoConfigurationError):
        encrypt_secret("secret", "CHANGE_ME_GENERATE_WITH_FERNET_KEY_COMMAND")
