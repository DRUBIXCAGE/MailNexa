from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken


class CryptoConfigurationError(RuntimeError):
    """Raised when the Fernet encryption key is missing or invalid."""


class SecretDecryptionError(RuntimeError):
    """Raised when an encrypted secret cannot be decrypted with the active key."""


def _get_fernet(key: str) -> Fernet:
    cleaned = (key or "").strip()
    if not cleaned or cleaned.startswith("CHANGE_ME"):
        raise CryptoConfigurationError(
            "MAILNEXA_ENCRYPTION_KEY is not configured. Generate one with Fernet.generate_key()."
        )
    try:
        return Fernet(cleaned.encode("utf-8"))
    except Exception as exc:  # pragma: no cover - defensive guard
        raise CryptoConfigurationError("MAILNEXA_ENCRYPTION_KEY is not a valid Fernet key.") from exc


def encrypt_secret(plaintext: str, key: str) -> str:
    fernet = _get_fernet(key)
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str, key: str) -> str:
    fernet = _get_fernet(key)
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretDecryptionError(
            "Stored SMTP password could not be decrypted with the current MAILNEXA_ENCRYPTION_KEY."
        ) from exc
