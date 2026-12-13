"""Unit tests for Phase 10 cryptographic security primitives and session rules."""

import time

import pytest

from app.core.security import (
    OAuthStateError,
    TokenDecryptionError,
    TokenEncryptor,
    generate_session_token,
    hash_session_token,
    sign_oauth_state,
    validate_return_to,
    verify_oauth_state_cookie,
)


def test_session_token_generation_and_hashing() -> None:
    token_a = generate_session_token()
    token_b = generate_session_token()
    assert token_a != token_b
    assert len(token_a) >= 32

    digest = hash_session_token(token_a)
    assert len(digest) == 32
    assert digest == hash_session_token(token_a)
    assert digest != token_a.encode("utf-8")


def test_token_encryptor_uses_random_nonce_and_supports_key_rotation() -> None:
    enc_v1 = TokenEncryptor(secret="dev-secret-key-1", key_version=1)
    ct1, ver1 = enc_v1.encrypt("gho_fake_token_value")
    ct2, ver2 = enc_v1.encrypt("gho_fake_token_value")

    assert ver1 == 1 and ver2 == 1
    assert ct1 != ct2  # Random 96-bit nonce produces distinct ciphertexts.
    assert b"gho_fake_token_value" not in ct1
    assert enc_v1.decrypt(ct1, key_version=ver1) == "gho_fake_token_value"

    # Key rotation: v2 encryptor can still decrypt v1 rows via legacy_secrets.
    enc_v2 = TokenEncryptor(
        secret="dev-secret-key-2",
        key_version=2,
        legacy_secrets={1: "dev-secret-key-1"},
    )
    assert enc_v2.decrypt(ct1, key_version=1) == "gho_fake_token_value"

    tampered = bytearray(ct1)
    tampered[-1] ^= 0xFF
    with pytest.raises(TokenDecryptionError):
        enc_v2.decrypt(bytes(tampered), key_version=1)


def test_validate_return_to_blocks_open_redirects() -> None:
    assert validate_return_to("/repos/123") == "/repos/123"
    assert validate_return_to(None) == "/repos"
    assert validate_return_to("https://evil.com") == "/repos"
    assert validate_return_to("//evil.com/phish") == "/repos"
    assert validate_return_to("/\\evil.com") == "/repos"
    assert validate_return_to("http://localhost:8000/x") == "/repos"


def test_oauth_state_signing_verification_mismatch_and_expiry() -> None:
    now = int(time.time())
    state, cookie = sign_oauth_state(
        secret="oauth-signing-secret",
        return_to="/repos/my-repo",
        ttl_seconds=600,
        now=now,
    )
    assert verify_oauth_state_cookie(
        secret="oauth-signing-secret",
        cookie_value=cookie,
        query_state=state,
        now=now + 60,
    ) == "/repos/my-repo"

    with pytest.raises(OAuthStateError, match="mismatch"):
        verify_oauth_state_cookie(
            secret="oauth-signing-secret",
            cookie_value=cookie,
            query_state="wrong-state",
            now=now + 60,
        )

    with pytest.raises(OAuthStateError, match="Expired"):
        verify_oauth_state_cookie(
            secret="oauth-signing-secret",
            cookie_value=cookie,
            query_state=state,
            now=now + 601,
        )
