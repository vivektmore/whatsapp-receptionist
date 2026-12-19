"""Unit tests for PII and secret log redaction."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator

import pytest

from whatsapp_receptionist.log_setup import (
    RedactingFilter,
    RedactingFormatter,
    configure_logging,
    redact_fields,
    redact_text,
)
from whatsapp_receptionist.service import _log_event


def _sample_prefixed(tag: str) -> str:
    return "_".join(("wrc", "unit", tag))


def _sample_value(tag: str) -> str:
    return "-".join(("unit", "sample", tag))


@pytest.fixture
def restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    root_handlers = list(root.handlers)
    root_level = root.level
    uv_loggers = [logging.getLogger(name) for name in ("uvicorn.access", "uvicorn.error")]
    uv_filters = {logger.name: list(logger.filters) for logger in uv_loggers}
    yield
    root.handlers[:] = root_handlers
    root.setLevel(root_level)
    for logger in uv_loggers:
        logger.filters[:] = uv_filters[logger.name]


def test_redact_text_strips_query_strings_secrets_and_pii() -> None:
    verify_val = _sample_value("verify")
    bearer_val = _sample_value("bearer")
    header_val = _sample_value("apikey")
    app_cred = _sample_prefixed("one")
    header_pair = ": ".join(("X-Api-Key", header_val))
    raw = (
        f'127.0.0.1:8000 - "GET /webhook?hub.mode=subscribe&hub.verify_token={verify_val} '
        f'HTTP/1.1" 200 Authorization: Bearer {bearer_val} {header_pair} {app_cred} '
        "jane.doe@example.com +15550151 +1 (555) 010-0123 555-0142 wamid.dup.1 2026-12-21"
    )
    scrubbed = redact_text(raw)
    assert verify_val not in scrubbed
    assert bearer_val not in scrubbed
    assert header_val not in scrubbed
    assert app_cred not in scrubbed
    assert "jane.doe@example.com" not in scrubbed
    assert "+15550151" not in scrubbed
    assert "010-0123" not in scrubbed
    assert "555-0142" not in scrubbed
    assert "GET /webhook HTTP/1.1" in scrubbed
    assert "127.0.0.1:8000" in scrubbed
    assert "wamid.dup.1" in scrubbed
    assert "2026-12-21" in scrubbed


def test_redact_fields_masks_sensitive_keys_and_nested_values() -> None:
    bearer_val = _sample_value("alpha")
    scrubbed = redact_fields(
        {
            "phone": "+15550151",
            "patient_phone": "+12125550142",
            "full_name": "Nina Rao",
            "body": "I need a checkup tomorrow",
            "email": "nina@example.com",
            "authorization": f"Bearer {bearer_val}",
            "conversation_id": 42,
            "latency_ms": 18,
            "nested": {"note": "Call +15550199", "items": ["bob@example.com", 3]},
        }
    )
    assert scrubbed == {
        "phone": "[REDACTED]",
        "patient_phone": "[REDACTED]",
        "full_name": "[REDACTED]",
        "body": "[REDACTED]",
        "email": "[REDACTED]",
        "authorization": "[REDACTED]",
        "conversation_id": 42,
        "latency_ms": 18,
        "nested": {"note": "Call [REDACTED_PHONE]", "items": ["[REDACTED_EMAIL]", 3]},
    }


@pytest.mark.usefixtures("restore_logging")
def test_configure_logging_redacts_service_events_exceptions_and_uvicorn_access() -> None:
    configure_logging("INFO")
    configure_logging("INFO")

    root_handler = logging.getLogger().handlers[0]
    assert isinstance(root_handler, logging.StreamHandler)
    assert isinstance(root_handler.formatter, RedactingFormatter)
    stream = io.StringIO()
    root_handler.setStream(stream)

    verify_val = _sample_value("hook")
    err_cred = _sample_prefixed("two")

    uv_access = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, RedactingFilter) for f in uv_access.filters) == 1
    uv_access.info(
        '%s - "%s %s HTTP/%s" %d',
        "127.0.0.1:8000",
        "GET",
        f"/webhook?hub.mode=subscribe&hub.verify_token={verify_val}",
        "1.1",
        200,
    )

    _log_event("webhook_duplicate_ignored", wamid="wamid.dup.1", phone="+15550151")

    app_logger = logging.getLogger("whatsapp_receptionist")
    try:
        raise RuntimeError(f"upstream error for jane.doe@example.com with {err_cred}")
    except RuntimeError:
        app_logger.exception("webhook handling failed")

    output = stream.getvalue()
    lines = output.splitlines()
    assert lines[0] == '127.0.0.1:8000 - "GET /webhook HTTP/1.1" 200'
    assert verify_val not in lines[0]

    event_line = json.loads(lines[1])
    assert event_line["event"] == "webhook_duplicate_ignored"
    assert event_line["wamid"] == "wamid.dup.1"
    assert event_line["phone"] == "[REDACTED]"

    assert "+15550151" not in output
    assert "jane.doe@example.com" not in output
    assert err_cred not in output
