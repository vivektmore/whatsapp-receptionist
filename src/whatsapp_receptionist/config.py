"""Application settings and clinic configuration loader."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_DIR = Path(__file__).resolve().parent
CLINIC_YAML_PATH = PACKAGE_DIR / "clinic.yaml"
SYSTEM_PROMPT_PATH = PACKAGE_DIR / "prompts" / "system.md"
STATIC_DIR = PACKAGE_DIR / "static"


def find_project_dir(working_dir: Path) -> Path:
    """Folder with alembic.ini, migrations/ and evals/: the working directory, else the checkout.

    In the container the package is installed in site-packages, away from those files.
    """
    if (working_dir / "alembic.ini").is_file():
        return working_dir
    return PACKAGE_DIR.parents[1]


PROJECT_DIR = find_project_dir(Path.cwd())

# Public local-only defaults; production and the live Meta transport refuse them.
LOCAL_ADMIN_API_KEY = "wrc_local_development_key_not_secret"
LOCAL_VERIFY_TOKEN = "wrc_local_verify_token_not_secret"  # noqa: S105
LOCAL_APP_SECRET = "wrc_local_app_secret_not_secret"  # noqa: S105
LOCAL_DB_APP_PASSWORD = "local-app-pw"  # noqa: S105


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["local", "production"] = "local"
    provider: Literal["fake", "ollama", "azure"] = "fake"
    whatsapp_transport: Literal["simulator", "meta"] = "simulator"

    database_url_admin: str = "sqlite:///./whatsapp_receptionist.db"
    database_url_app: str = ""
    postgres_app_password: SecretStr = SecretStr(LOCAL_DB_APP_PASSWORD)

    admin_api_key: SecretStr = SecretStr(LOCAL_ADMIN_API_KEY)

    whatsapp_verify_token: SecretStr = SecretStr(LOCAL_VERIFY_TOKEN)
    whatsapp_app_secret: SecretStr = SecretStr(LOCAL_APP_SECRET)
    whatsapp_access_token: SecretStr = SecretStr("")
    whatsapp_phone_number_id: str = ""
    whatsapp_graph_api_version: str = "v21.0"

    azure_openai_endpoint: str = ""
    azure_openai_api_key: SecretStr = SecretStr("")
    azure_openai_deployment: str = "gpt-4o-mini"
    azure_openai_api_version: str = "2024-10-21"
    # Sent only when set; some reasoning models accept tools only with "none".
    azure_openai_reasoning_effort: str = ""

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2"

    # Kill switch: true hands every new chat to the front desk instead of the AI, and stops
    # reminder sends, without a redeploy.
    automation_paused: bool = False

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"
    clinic_timezone: str = "America/New_York"

    # Approximate USD per 1M tokens for audit cost tracking (gpt-4o-mini baseline)
    input_cost_per_million: float = 0.15
    output_cost_per_million: float = 0.60

    @model_validator(mode="after")
    def _fail_fast_on_unsafe_settings(self) -> Settings:
        problems: list[str] = []
        if self.app_env == "production":
            if self.admin_api_key.get_secret_value() in ("", LOCAL_ADMIN_API_KEY):
                problems.append("ADMIN_API_KEY must be set to a non-default value")
            if self.postgres_app_password.get_secret_value() in ("", LOCAL_DB_APP_PASSWORD):
                problems.append("POSTGRES_APP_PASSWORD must be set to a non-default value")
        if self.whatsapp_transport == "meta":
            if self.whatsapp_verify_token.get_secret_value() in ("", LOCAL_VERIFY_TOKEN):
                problems.append("WHATSAPP_VERIFY_TOKEN must be set to a non-default value")
            if self.whatsapp_app_secret.get_secret_value() in ("", LOCAL_APP_SECRET):
                problems.append("WHATSAPP_APP_SECRET must be set to a non-default value")
            if not (
                self.whatsapp_access_token.get_secret_value() and self.whatsapp_phone_number_id
            ):
                problems.append("WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID are required")
        if self.provider == "azure" and not (
            self.azure_openai_endpoint and self.azure_openai_api_key.get_secret_value()
        ):
            problems.append("AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY are required")
        if problems:
            raise ValueError("Invalid settings: " + "; ".join(problems))
        return self

    @property
    def effective_app_database_url(self) -> str:
        """Return app DB URL, falling back to admin URL when unset."""
        return self.database_url_app or self.database_url_admin


@dataclass(frozen=True)
class DayHours:
    opens: time
    closes: time


@dataclass(frozen=True)
class ServiceInfo:
    code: str
    name: str
    duration_minutes: int
    price_usd: int


@dataclass(frozen=True)
class ClinicFacts:
    name: str
    address: str
    phone: str
    email: str
    hours: dict[str, DayHours | None]
    services: tuple[ServiceInfo, ...]
    accepted_plans: tuple[str, ...]
    holidays: dict[date, str]
    emergency_keywords: tuple[str, ...]

    def service_by_code(self, code: str) -> ServiceInfo | None:
        normalized = code.strip().lower()
        for svc in self.services:
            if svc.code == normalized:
                return svc
        return None


def _parse_hhmm(value: str) -> time:
    hour_str, minute_str = value.split(":", maxsplit=1)
    return time(hour=int(hour_str), minute=int(minute_str))


@lru_cache(maxsize=1)
def load_clinic_facts(path: Path = CLINIC_YAML_PATH) -> ClinicFacts:
    """Load static clinic facts from clinic.yaml."""
    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))

    hours: dict[str, DayHours | None] = {}
    for day, spec in raw["hours"].items():
        if spec is None:
            hours[day.lower()] = None
        else:
            hours[day.lower()] = DayHours(
                opens=_parse_hhmm(spec["opens"]),
                closes=_parse_hhmm(spec["closes"]),
            )

    services = tuple(
        ServiceInfo(
            code=item["code"],
            name=item["name"],
            duration_minutes=int(item["duration_minutes"]),
            price_usd=int(item["price_usd"]),
        )
        for item in raw["services"]
    )

    holidays: dict[date, str] = {}
    for raw_date, label in raw.get("holidays", {}).items():
        parsed_date = raw_date if isinstance(raw_date, date) else date.fromisoformat(str(raw_date))
        holidays[parsed_date] = str(label)

    return ClinicFacts(
        name=str(raw["name"]),
        address=str(raw["address"]),
        phone=str(raw["phone"]),
        email=str(raw["email"]),
        hours=hours,
        services=services,
        accepted_plans=tuple(str(p) for p in raw["accepted_plans"]),
        holidays=holidays,
        emergency_keywords=tuple(str(k).lower() for k in raw.get("emergency_keywords", [])),
    )


def render_system_prompt(facts: ClinicFacts, today: date, timezone_name: str) -> str:
    """Hydrate the system prompt strictly from clinic.yaml and today's date."""
    template = SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")

    day_order = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    hours_parts: list[str] = []
    for day in day_order:
        slot = facts.hours.get(day)
        if slot is None:
            hours_parts.append(f"{day.title()}: Closed")
        else:
            hours_parts.append(
                f"{day.title()}: {slot.opens.strftime('%H:%M')}-{slot.closes.strftime('%H:%M')}"
            )

    services_summary = "; ".join(
        f"{s.name} ({s.code}, {s.duration_minutes}m, ${s.price_usd})" for s in facts.services
    )
    insurance_summary = ", ".join(facts.accepted_plans)
    upcoming_holidays = [
        f"{d.isoformat()} ({label})" for d, label in sorted(facts.holidays.items()) if d >= today
    ][:6]
    holidays_summary = ", ".join(upcoming_holidays) if upcoming_holidays else "None scheduled"

    return template.format(
        clinic_name=facts.name,
        today_date=today.strftime("%A %Y-%m-%d"),
        timezone=timezone_name,
        address=facts.address,
        phone=facts.phone,
        hours_summary="; ".join(hours_parts),
        services_summary=services_summary,
        insurance_summary=insurance_summary,
        holidays_summary=holidays_summary,
    )
