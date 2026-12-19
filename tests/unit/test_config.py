"""Settings fail fast on unsafe production or live-transport configuration."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from whatsapp_receptionist.config import Settings, find_project_dir


def test_local_defaults_start_and_hide_secrets() -> None:
    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    assert cfg.app_env == "local"
    assert "wrc_local" not in repr(cfg)


def test_production_refuses_public_default_keys() -> None:
    with pytest.raises(ValidationError, match="ADMIN_API_KEY"):
        Settings(_env_file=None, app_env="production")  # type: ignore[call-arg]


def test_meta_transport_refuses_default_webhook_secrets() -> None:
    with pytest.raises(ValidationError, match="WHATSAPP_APP_SECRET"):
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            whatsapp_transport="meta",
            whatsapp_access_token="t" * 20,
            whatsapp_phone_number_id="1555",
        )


def test_meta_transport_starts_with_real_secrets() -> None:
    cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        whatsapp_transport="meta",
        whatsapp_verify_token="v" * 20,
        whatsapp_app_secret="s" * 20,
        whatsapp_access_token="t" * 20,
        whatsapp_phone_number_id="1555",
    )
    assert cfg.whatsapp_app_secret.get_secret_value() == "s" * 20


def test_project_files_are_found_from_the_working_directory_or_the_checkout(tmp_path: Path) -> None:
    assert (find_project_dir(tmp_path) / "migrations").is_dir()
    (tmp_path / "alembic.ini").touch()
    assert find_project_dir(tmp_path) == tmp_path
