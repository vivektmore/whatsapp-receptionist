"""Unit tests for pure scheduling rules and 24-hour window enforcement."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from whatsapp_receptionist.config import load_clinic_facts
from whatsapp_receptionist.errors import SchedulingError
from whatsapp_receptionist.scheduling import (
    clinic_day_status,
    format_local_slot,
    generate_candidate_slots,
    is_within_customer_window,
    normalize_phone,
    parse_local_slot,
    validate_requested_slot,
)

NOW = datetime(2026, 12, 16, 14, 0, 0, tzinfo=UTC)


def test_normalize_phone_valid_and_invalid() -> None:
    assert normalize_phone("+1 (555) 010-1") == "+15550101"
    with pytest.raises(SchedulingError):
        normalize_phone("123")


def test_customer_window_boundaries() -> None:
    assert is_within_customer_window(None, NOW) is False
    assert is_within_customer_window(NOW - timedelta(hours=23, minutes=59), NOW) is True
    assert is_within_customer_window(NOW - timedelta(hours=24, seconds=1), NOW) is False


def test_clinic_day_status_weekday_weekend_and_holiday() -> None:
    facts = load_clinic_facts()
    assert clinic_day_status(facts, date(2026, 12, 21))[0] is True
    assert clinic_day_status(facts, date(2026, 12, 20))[0] is False
    open_flag, reason = clinic_day_status(facts, date(2026, 12, 25))
    assert open_flag is False
    assert "Christmas" in reason


def test_generate_candidate_slots_excludes_existing_conflict() -> None:
    facts = load_clinic_facts()
    svc = facts.service_by_code("checkup")
    assert svc is not None
    booked_start = parse_local_slot("2026-12-21", "09:00", "America/New_York")
    booked_end = booked_start + timedelta(minutes=30)
    slots = generate_candidate_slots(
        facts,
        date(2026, 12, 21),
        svc,
        "America/New_York",
        [(booked_start, booked_end)],
        NOW,
    )
    assert booked_start not in slots
    assert len(slots) > 5


def test_validate_requested_slot_rejects_past_offgrid_and_after_hours() -> None:
    facts = load_clinic_facts()
    svc = facts.service_by_code("checkup")
    assert svc is not None

    # Past slot
    with pytest.raises(SchedulingError, match="future"):
        validate_requested_slot(facts, NOW - timedelta(hours=1), svc, "America/New_York", [], NOW)

    # Off half-hour grid
    off_grid = parse_local_slot("2026-12-21", "09:15", "America/New_York")
    with pytest.raises(SchedulingError, match="half-hour"):
        validate_requested_slot(facts, off_grid, svc, "America/New_York", [], NOW)

    # Friday after 14:00
    late_fri = parse_local_slot("2026-12-18", "15:00", "America/New_York")
    with pytest.raises(SchedulingError, match="outside clinic hours"):
        validate_requested_slot(facts, late_fri, svc, "America/New_York", [], NOW)

    # Holiday
    xmas = parse_local_slot("2026-12-25", "10:00", "America/New_York")
    with pytest.raises(SchedulingError, match="Christmas"):
        validate_requested_slot(facts, xmas, svc, "America/New_York", [], NOW)

    # Overlap
    good = parse_local_slot("2026-12-21", "10:00", "America/New_York")
    end = validate_requested_slot(facts, good, svc, "America/New_York", [], NOW)
    assert "Dec 21" in format_local_slot(good, "America/New_York")
    with pytest.raises(SchedulingError, match="already booked"):
        validate_requested_slot(facts, good, svc, "America/New_York", [(good, end)], NOW)
