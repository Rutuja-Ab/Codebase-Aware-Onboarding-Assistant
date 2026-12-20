"""Cryptographic primitives for sessions, OAuth state signing, and token encryption."""

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import time
from collections.abc import Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_AES_NONCE_BYTES = 12
_SESSION_TOKEN_BYTES = 32
_DEFAULT_RETURN_TO = "/repos"


class OAuthStateError(ValueError):
    """Raised when OAuth state cookie verification fails or expires."""


class TokenDecryptionError(ValueError):
    """Raised when stored token ciphertext fails authentication or key lookup."""


def generate_session_token() -> str:
    """Return a high-entropy opaque random token suitable for browser cookies."""
    return secrets.token_urlsafe(_SESSION_TOKEN_BYTES)


def hash_session_token(raw_token: str) -> bytes:
    """Return the SHA-256 digest of raw_token for database storage."""
    if not raw_token:
        raise ValueError("raw_token must not be empty")
    return hashlib.sha256(raw_token.encode("utf-8")).digest()


def validate_return_to(raw_return_to: str | None, *, default: str = _DEFAULT_RETURN_TO) -> str:
    """Allow only single-slash relative application paths (blocks open redirects, API §6.1)."""
    if not raw_return_to:
        return default
    candidate = raw_return_to.strip()
    if not candidate.startswith("/"):
        return default
    if candidate.startswith("//") or "\\" in candidate or "://" in candidate:
        return default
    if any(ord(ch) < 32 for ch in candidate):
        return default
    return candidate


def _hmac_hex(secret: str, payload_b64: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


def sign_oauth_state(
    *,
    secret: str,
    return_to: str | None,
    ttl_seconds: int = 600,
    now: int | None = None,
) -> tuple[str, str]:
    """Create (state_value, signed_cookie_value) bound to a validated return_to path."""
    if not secret or not secret.strip():
        raise ValueError("SESSION_SECRET must not be empty")
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")

    state_value = secrets.token_urlsafe(24)
    safe_return_to = validate_return_to(return_to)
    issued_at = int(time.time()) if now is None else now
    payload = {
        "state": state_value,
        "return_to": safe_return_to,
        "exp": issued_at + ttl_seconds,
    }
    raw_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(raw_bytes).decode("ascii").rstrip("=")
    signature = _hmac_hex(secret, payload_b64)
    return state_value, f"{payload_b64}.{signature}"


def verify_oauth_state_cookie(
    *,
    secret: str,
    cookie_value: str | None,
    query_state: str | None,
    now: int | None = None,
) -> str:
    """Verify signed OAuth state cookie matches query_state and is unexpired; return return_to."""
    if not secret or not secret.strip():
        raise OAuthStateError("Missing session secret")
    if not cookie_value or not query_state or "." not in cookie_value:
        raise OAuthStateError("Missing OAuth state or cookie")

    payload_b64, supplied_sig = cookie_value.rsplit(".", 1)
    expected_sig = _hmac_hex(secret, payload_b64)
    if not hmac.compare_digest(supplied_sig, expected_sig):
        raise OAuthStateError("Invalid OAuth state signature")

    padding = "=" * (-len(payload_b64) % 4)
    try:
        decoded = base64.urlsafe_b64decode((payload_b64 + padding).encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise OAuthStateError("Malformed OAuth state payload") from exc

    if not isinstance(payload, dict):
        raise OAuthStateError("Invalid OAuth state structure")

    expected_state = payload.get("state")
    exp = payload.get("exp")
    if not isinstance(expected_state, str) or not isinstance(exp, int):
        raise OAuthStateError("Incomplete OAuth state payload")

    current_time = int(time.time()) if now is None else now
    if current_time > exp:
        raise OAuthStateError("Expired OAuth state")

    if not hmac.compare_digest(expected_state, query_state):
        raise OAuthStateError("OAuth state mismatch")

    return validate_return_to(payload.get("return_to"))


def _derive_aes256_key(raw_secret: str) -> bytes:
    cleaned = raw_secret.strip()
    if not cleaned:
        raise ValueError("TOKEN_ENCRYPTION_KEY must not be empty")
    return hashlib.sha256(cleaned.encode("utf-8")).digest()


class TokenEncryptor:
    """AES-256-GCM encryptor with key versioning for GitHub OAuth tokens (DATABASE §10)."""

    def __init__(
        self,
        *,
        secret: str,
        key_version: int = 1,
        legacy_secrets: Mapping[int, str] | None = None,
    ) -> None:
        if key_version <= 0:
            raise ValueError("key_version must be positive")
        self._current_version = key_version
        self._keys: dict[int, bytes] = {key_version: _derive_aes256_key(secret)}
        if legacy_secrets:
            for ver, old_secret in legacy_secrets.items():
                if ver <= 0:
                    raise ValueError("legacy key_version must be positive")
                self._keys[ver] = _derive_aes256_key(old_secret)

    @property
    def current_version(self) -> int:
        """Active encryption key version written on new credentials."""
        return self._current_version

    def encrypt(self, plaintext: str) -> tuple[bytes, int]:
        """Encrypt plaintext token and return (nonce || ciphertext_and_tag, key_version)."""
        if not plaintext:
            raise ValueError("Cannot encrypt empty token")
        key = self._keys[self._current_version]
        nonce = os.urandom(_AES_NONCE_BYTES)
        aad = f"v{self._current_version}".encode("ascii")
        ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), aad)
        return nonce + ciphertext, self._current_version

    def decrypt(self, token_ciphertext: bytes, *, key_version: int) -> str:
        """Decrypt stored ciphertext using the recorded key_version."""
        key = self._keys.get(key_version)
        if key is None:
            raise TokenDecryptionError(f"Unknown key_version: {key_version}")
        if len(token_ciphertext) <= _AES_NONCE_BYTES:
            raise TokenDecryptionError("Ciphertext too short")

        nonce = token_ciphertext[:_AES_NONCE_BYTES]
        ciphertext = token_ciphertext[_AES_NONCE_BYTES:]
        aad = f"v{key_version}".encode("ascii")
        try:
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise TokenDecryptionError("Token authentication tag mismatch") from exc
        return plaintext.decode("utf-8")


def extract_client_ip(
    *,
    remote_addr: str | None,
    x_forwarded_for: str | None,
    trusted_proxy_hops: int,
) -> str:
    """Resolve client IP from socket peer and trusted reverse-proxy hops (API §9.2)."""
    fallback = (remote_addr or "").strip() or "0.0.0.0"
    if trusted_proxy_hops <= 0 or not x_forwarded_for or not x_forwarded_for.strip():
        return fallback

    parts = [part.strip() for part in x_forwarded_for.split(",") if part.strip()]
    if not parts:
        return fallback

    idx = max(0, len(parts) - trusted_proxy_hops)
    candidate = parts[idx]
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return fallback


def extract_request_scheme(
    *,
    raw_scheme: str,
    x_forwarded_proto: str | None,
    trusted_proxy_hops: int,
) -> str:
    """Resolve http/https scheme from the configured number of trusted reverse-proxy hops."""
    fallback = "https" if raw_scheme.strip().lower() == "https" else "http"
    if trusted_proxy_hops <= 0 or not x_forwarded_proto or not x_forwarded_proto.strip():
        return fallback

    parts = [part.strip().lower() for part in x_forwarded_proto.split(",") if part.strip()]
    if not parts:
        return fallback

    idx = max(0, len(parts) - trusted_proxy_hops)
    candidate = parts[idx]
    return candidate if candidate in ("http", "https") else fallback


def hash_client_ip(*, client_ip: str, salt: str) -> str:
    """Return salted SHA-256 hex digest of client_ip (raw IP is never stored, DATABASE §10)."""
    if not salt or not salt.strip():
        raise ValueError("IP_HASH_SALT must not be empty")
    return hashlib.sha256(f"{salt}:{client_ip}".encode()).hexdigest()
