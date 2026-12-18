"""Pure timezone-aware clinic scheduling rules for Swanvik Dental Studio."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from whatsapp_receptionist.config import ClinicFacts, ServiceInfo
from whatsapp_receptionist.errors import SchedulingError

SLOT_STEP_MINUTES = 30
WINDOW_HOURS = 24


def normalize_phone(raw: str) -> str:
    """Normalize a phone string into E.164-like digits with a leading plus."""
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) < 7 or len(digits) > 15:
        raise SchedulingError(f"Invalid phone number format: {raw!r}")
    return f"+{digits}"


def ensure_utc(dt: datetime) -> datetime:
    """Coerce a datetime into timezone-aware UTC (SQLite may return naive datetimes)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def is_within_customer_window(last_inbound_at: datetime | None, now: datetime) -> bool:
    """Return True if now is within 24 hours of the customer's last inbound message."""
    if last_inbound_at is None:
        return False
    elapsed = ensure_utc(now) - ensure_utc(last_inbound_at)
    return timedelta(0) <= elapsed <= timedelta(hours=WINDOW_HOURS)


def clinic_day_status(facts: ClinicFacts, target_date: date) -> tuple[bool, str]:
    """Return (is_open, reason) for a clinic calendar date."""
    if target_date in facts.holidays:
        return False, f"Closed for {facts.holidays[target_date]}"
    weekday = target_date.strftime("%A").lower()
    hours = facts.hours.get(weekday)
    if hours is None:
        return False, f"Closed on {target_date.strftime('%A')}s"
    return True, f"Open {hours.opens.strftime('%H:%M')}-{hours.closes.strftime('%H:%M')}"


def generate_candidate_slots(
    facts: ClinicFacts,
    target_date: date,
    service: ServiceInfo,
    timezone_name: str,
    existing_ranges_utc: list[tuple[datetime, datetime]],
    now_utc: datetime,
) -> list[datetime]:
    """Return available UTC start times for a date and service without double-booking."""
    is_open, _ = clinic_day_status(facts, target_date)
    if not is_open:
        return []

    tz = ZoneInfo(timezone_name)
    weekday = target_date.strftime("%A").lower()
    hours = facts.hours[weekday]
    assert hours is not None  # noqa: S101 - checked by clinic_day_status

    duration = timedelta(minutes=service.duration_minutes)
    step = timedelta(minutes=SLOT_STEP_MINUTES)
    cursor_local = datetime.combine(target_date, hours.opens, tzinfo=tz)
    closing_local = datetime.combine(target_date, hours.closes, tzinfo=tz)

    normalized_existing = [(ensure_utc(s), ensure_utc(e)) for s, e in existing_ranges_utc]
    now_norm = ensure_utc(now_utc)

    slots: list[datetime] = []
    while cursor_local + duration <= closing_local:
        start_utc = cursor_local.astimezone(UTC)
        end_utc = (cursor_local + duration).astimezone(UTC)
        if start_utc > now_norm and not _overlaps_any(start_utc, end_utc, normalized_existing):
            slots.append(start_utc)
        cursor_local += step
    return slots


def validate_requested_slot(
    facts: ClinicFacts,
    start_utc: datetime,
    service: ServiceInfo,
    timezone_name: str,
    existing_ranges_utc: list[tuple[datetime, datetime]],
    now_utc: datetime,
) -> datetime:
    """Validate a requested UTC slot against clinic hours, holidays, and conflicts."""
    start_norm = ensure_utc(start_utc)
    now_norm = ensure_utc(now_utc)
    if start_norm <= now_norm:
        raise SchedulingError("Requested appointment time must be in the future.")

    tz = ZoneInfo(timezone_name)
    local_start = start_norm.astimezone(tz)
    local_end = local_start + timedelta(minutes=service.duration_minutes)

    is_open, reason = clinic_day_status(facts, local_start.date())
    if not is_open:
        raise SchedulingError(
            f"Clinic is unavailable on {local_start.date().isoformat()}: {reason}."
        )

    if local_start.minute % SLOT_STEP_MINUTES != 0 or local_start.second != 0:
        raise SchedulingError("Appointments must start on the hour or half-hour.")

    weekday = local_start.strftime("%A").lower()
    hours = facts.hours[weekday]
    assert hours is not None  # noqa: S101
    opens_local = datetime.combine(local_start.date(), hours.opens, tzinfo=tz)
    closes_local = datetime.combine(local_start.date(), hours.closes, tzinfo=tz)
    if local_start < opens_local or local_end > closes_local:
        raise SchedulingError(
            f"Requested time falls outside clinic hours "
            f"({hours.opens.strftime('%H:%M')}-{hours.closes.strftime('%H:%M')})."
        )

    end_utc = local_end.astimezone(UTC)
    normalized_existing = [(ensure_utc(s), ensure_utc(e)) for s, e in existing_ranges_utc]
    if _overlaps_any(start_norm, end_utc, normalized_existing):
        raise SchedulingError("That time slot is already booked.")
    return end_utc


def parse_local_slot(date_str: str, time_str: str, timezone_name: str) -> datetime:
    """Parse YYYY-MM-DD and HH:MM in clinic local time and return UTC datetime."""
    try:
        parsed_date = date.fromisoformat(date_str.strip())
        hour_str, minute_str = time_str.strip().split(":", maxsplit=1)
        parsed_time = time(hour=int(hour_str), minute=int(minute_str))
    except ValueError as exc:
        raise SchedulingError(f"Invalid date or time: {date_str} {time_str}") from exc
    tz = ZoneInfo(timezone_name)
    return datetime.combine(parsed_date, parsed_time, tzinfo=tz).astimezone(UTC)


def format_local_slot(dt_utc: datetime, timezone_name: str) -> str:
    """Format a UTC datetime for patient-friendly WhatsApp display in clinic local time."""
    local_dt = ensure_utc(dt_utc).astimezone(ZoneInfo(timezone_name))
    return local_dt.strftime("%a %b %d, %Y at %I:%M %p %Z")


def _overlaps_any(
    start: datetime, end: datetime, existing: list[tuple[datetime, datetime]]
) -> bool:
    return any(start < ex_end and end > ex_start for ex_start, ex_end in existing)
