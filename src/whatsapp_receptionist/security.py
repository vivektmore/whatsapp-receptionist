"""Security helpers for Meta webhook HMAC verification and admin API key checks."""

from __future__ import annotations

import hashlib
import hmac

from whatsapp_receptionist.errors import InvalidSignatureError, UnauthorizedError


def compute_meta_signature(raw_body: bytes, app_secret: str) -> str:
    """Compute Meta's X-Hub-Signature-256 header value for a raw webhook body."""
    digest = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_meta_signature(raw_body: bytes, signature_header: str | None, app_secret: str) -> None:
    """Validate Meta's X-Hub-Signature-256 header in constant time."""
    if not signature_header or not signature_header.startswith("sha256="):
        raise InvalidSignatureError("Missing or malformed X-Hub-Signature-256 header.")
    expected = compute_meta_signature(raw_body, app_secret)
    if not hmac.compare_digest(expected, signature_header.strip()):
        raise InvalidSignatureError("Invalid Meta webhook signature.")


def verify_admin_api_key(provided: str | None, expected: str) -> None:
    """Validate the X-API-Key header for admin inbox operations in constant time."""
    if not provided or not hmac.compare_digest(provided.strip(), expected):
        raise UnauthorizedError("Invalid or missing admin API key.")
