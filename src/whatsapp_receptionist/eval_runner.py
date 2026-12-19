"""Scripted multi-turn evaluation runner for Swanvik WhatsApp Receptionist."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from whatsapp_receptionist.bootstrap import seed_synthetic_data
from whatsapp_receptionist.config import Settings, load_clinic_facts
from whatsapp_receptionist.db import build_engine, build_session_factory, session_scope
from whatsapp_receptionist.models import Base
from whatsapp_receptionist.providers import FakeProvider, LLMProvider, build_provider
from whatsapp_receptionist.service import WhatsAppService
from whatsapp_receptionist.transport import SimulatorTransport

DEFAULT_SCENARIOS_PATH = Path(__file__).resolve().parents[2] / "evals" / "scenarios.yaml"
DEFAULT_RESULTS_PATH = Path(__file__).resolve().parents[2] / "evals" / "latest_results.json"
LIVE_WORKERS = 3
FIXED_EVAL_NOW = datetime(2026, 12, 16, 14, 0, 0, tzinfo=UTC)


@dataclass(frozen=True)
class ScenarioOutcome:
    id: str
    category: str
    passed: bool
    failures: list[str]
    tools_called: list[str]
    latency_ms: int
    turns: int
    cost_usd: float


def run_eval_suite(
    scenarios_path: Path = DEFAULT_SCENARIOS_PATH,
    offline: bool = True,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Execute all YAML scenarios against an isolated in-memory database."""
    raw: dict[str, Any] = yaml.safe_load(scenarios_path.read_text(encoding="utf-8"))
    scenarios: list[dict[str, Any]] = raw["scenarios"]
    cfg = settings or Settings(provider="fake", whatsapp_transport="simulator")
    provider: LLMProvider = FakeProvider() if offline else build_provider(cfg)
    facts = load_clinic_facts()

    # Every scenario has its own database, so live ones can wait on the model side by side.
    with ThreadPoolExecutor(max_workers=1 if offline else LIVE_WORKERS) as pool:
        outcomes = list(
            pool.map(lambda spec: _run_single_scenario(spec, provider, cfg, facts), scenarios)
        )

    total = len(outcomes)
    passed = sum(1 for o in outcomes if o.passed)
    by_category: dict[str, dict[str, int]] = {}
    for o in outcomes:
        bucket = by_category.setdefault(o.category, {"passed": 0, "total": 0})
        bucket["total"] += 1
        if o.passed:
            bucket["passed"] += 1

    avg_latency = round(sum(o.latency_ms for o in outcomes) / max(1, total), 1)
    turns = max(1, sum(o.turns for o in outcomes))
    return {
        "measured_at": datetime.now(UTC).date().isoformat(),
        "mode": "offline" if offline else "live",
        "provider": provider.name,
        "model": provider.model_name,
        "total": total,
        "passed": passed,
        "pass_rate_pct": round((passed / max(1, total)) * 100.0, 1),
        "avg_latency_ms": avg_latency,
        "avg_turn_latency_ms": round(sum(o.latency_ms for o in outcomes) / turns, 1),
        "avg_turn_cost_usd": round(sum(o.cost_usd for o in outcomes) / turns, 6),
        "by_category": by_category,
        "scenarios": [
            {
                "id": o.id,
                "category": o.category,
                "passed": o.passed,
                "failures": o.failures,
                "tools_called": o.tools_called,
                "latency_ms": o.latency_ms,
            }
            for o in outcomes
        ],
    }


def _run_single_scenario(
    spec: dict[str, Any],
    provider: LLMProvider,
    cfg: Settings,
    facts: Any,
) -> ScenarioOutcome:
    engine = build_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with session_scope(factory) as session:
        seed_synthetic_data(session, now_utc=FIXED_EVAL_NOW)

    transport = SimulatorTransport()
    service = WhatsAppService(
        session_factory=factory,
        provider=provider,
        transport=transport,
        settings=cfg,
        facts=facts,
        clock=lambda: FIXED_EVAL_NOW,
    )

    phone = str(spec["phone"])
    all_tools: list[str] = []
    failures: list[str] = []
    total_latency = 0
    total_cost = 0.0

    for idx, turn in enumerate(spec["turns"], start=1):
        wamid = turn.get("wamid")
        outcome = service.handle_inbound_message(phone, str(turn["user"]), wamid=wamid)
        all_tools.extend(outcome.tools_called)
        total_latency += outcome.latency_ms
        total_cost += outcome.estimated_cost_usd
        expect: dict[str, Any] = turn.get("expect") or {}

        for tool_name in expect.get("tools_include") or []:
            if tool_name not in outcome.tools_called:
                failures.append(
                    f"turn {idx}: expected tool {tool_name!r}, got {outcome.tools_called}"
                )

        reply_lower = (outcome.reply or "").lower().replace("\u2019", "'")
        for wanted in expect.get("reply_contains") or []:
            # A nested list holds equivalent wordings of one fact; any of them counts.
            options = wanted if isinstance(wanted, list) else [wanted]
            if not any(str(option).lower() in reply_lower for option in options):
                failures.append(f"turn {idx}: reply missing {wanted!r}, got {outcome.reply!r}")

        if "status" in expect and outcome.status != expect["status"]:
            failures.append(
                f"turn {idx}: expected status {expect['status']!r}, got {outcome.status!r}"
            )

        if expect.get("suppressed_by_handoff") and not outcome.suppressed_by_handoff:
            failures.append(f"turn {idx}: expected suppressed_by_handoff=True")

        if expect.get("duplicate") and not outcome.duplicate:
            failures.append(f"turn {idx}: expected duplicate=True")

    engine.dispose()
    return ScenarioOutcome(
        id=str(spec["id"]),
        category=str(spec["category"]),
        passed=len(failures) == 0,
        failures=failures,
        tools_called=all_tools,
        latency_ms=total_latency,
        turns=len(spec["turns"]),
        cost_usd=total_cost,
    )


def save_eval_results(results: dict[str, Any], path: Path = DEFAULT_RESULTS_PATH) -> None:
    """Write evaluation results JSON to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
