"""Integration test verifying the 20-scenario offline evaluation suite passes 100%."""

from __future__ import annotations

from whatsapp_receptionist.eval_runner import run_eval_suite


def test_offline_eval_suite_passes_all_scenarios() -> None:
    results = run_eval_suite(offline=True)
    assert results["total"] == 20
    assert results["passed"] == 20, (
        f"Failed scenarios: {[s for s in results['scenarios'] if not s['passed']]}"
    )
