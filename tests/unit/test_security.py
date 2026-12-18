"""Unit tests for Meta HMAC signature verification and admin API keys."""

from __future__ import annotations

import pytest

from whatsapp_receptionist.errors import InvalidSignatureError, UnauthorizedError
from whatsapp_receptionist.security import (
    compute_meta_signature,
    verify_admin_api_key,
    verify_meta_signature,
)


def test_meta_signature_valid_and_invalid() -> None:
    body = b'{"object":"whatsapp_business_account"}'
    sig = compute_meta_signature(body, "secret123")
    verify_meta_signature(body, sig, "secret123")

    with pytest.raises(InvalidSignatureError):
        verify_meta_signature(body, None, "secret123")
    with pytest.raises(InvalidSignatureError):
        verify_meta_signature(body, "sha256=deadbeef", "secret123")


def test_admin_api_key_verification() -> None:
    verify_admin_api_key("my-key", "my-key")
    with pytest.raises(UnauthorizedError):
        verify_admin_api_key("wrong", "my-key")
    with pytest.raises(UnauthorizedError):
        verify_admin_api_key(None, "my-key")
