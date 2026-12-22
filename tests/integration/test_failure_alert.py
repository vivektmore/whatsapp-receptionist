"""The failure alert in infra/main.tf must find the line the running server logs for a crash."""

from __future__ import annotations

import re
import socket
import subprocess
import sys
import threading
from pathlib import Path

import httpx

ADMIN_KEY = "test-admin-key"
ALERT_FILE = Path(__file__).resolve().parents[2] / "infra" / "main.tf"
TIMEOUT_SECONDS = 30


def _alert_search_texts() -> list[str]:
    """Return the texts the alert query looks for in the container log."""
    return re.findall(r"Log_s contains '([^']+)'", ALERT_FILE.read_text(encoding="utf-8"))


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def _log_of_crashing_request(working_dir: Path) -> str:
    """Run the real `serve` command, crash one request, and return what the server logged.

    The server is a separate process, as in the container, so this test process keeps its own
    logging setup. The database has no tables, so the leads query raises an unhandled error.
    """
    port = _free_port()
    with subprocess.Popen(
        [sys.executable, "-m", "whatsapp_receptionist.cli", "serve"],
        cwd=working_dir,  # no .env file here
        env={
            "PORT": str(port),
            "ADMIN_API_KEY": ADMIN_KEY,
            "DATABASE_URL_ADMIN": f"sqlite:///{working_dir / 'empty.db'}",
        },
        stderr=subprocess.PIPE,
        text=True,
    ) as server:
        assert server.stderr is not None
        # If the server hangs, killing it ends the reads below and the test fails.
        watchdog = threading.Timer(TIMEOUT_SECONDS, server.kill)
        watchdog.start()
        try:
            startup = ""
            for line in server.stderr:
                startup += line
                if "Uvicorn running on" in line:
                    break
            else:
                raise AssertionError(f"The server did not start:\n{startup}")

            response = httpx.get(
                f"http://127.0.0.1:{port}/api/admin/leads",
                headers={"X-Api-Key": ADMIN_KEY},
                timeout=TIMEOUT_SECONDS,
                trust_env=False,
            )
            assert response.status_code == 500

            # A normal stop lets the request finish logging before the output ends.
            server.terminate()
            return server.stderr.read()
        finally:
            watchdog.cancel()
            server.kill()


def test_failure_alert_finds_the_log_line_of_a_crashing_request(tmp_path: Path) -> None:
    search_texts = _alert_search_texts()
    log_lines = _log_of_crashing_request(tmp_path).splitlines()

    # Azure stores each line as its own row, so one line must hold the whole text.
    assert any(text in line for text in search_texts for line in log_lines), (
        f"The alert searches for {search_texts}, but the crash logged:\n" + "\n".join(log_lines)
    )
