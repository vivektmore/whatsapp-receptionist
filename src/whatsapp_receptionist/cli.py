"""Command-line entry point for Swanvik WhatsApp Receptionist."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import uvicorn

from whatsapp_receptionist.api import create_app
from whatsapp_receptionist.bootstrap import bootstrap
from whatsapp_receptionist.config import Settings
from whatsapp_receptionist.db import build_engine, build_session_factory
from whatsapp_receptionist.eval_runner import (
    DEFAULT_RESULTS_PATH,
    DEFAULT_SCENARIOS_PATH,
    run_eval_suite,
    save_eval_results,
)
from whatsapp_receptionist.providers import build_provider
from whatsapp_receptionist.service import WhatsAppService, configure_logging
from whatsapp_receptionist.transport import build_transport


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="whatsapp-receptionist",
        description="Swanvik WhatsApp Receptionist service CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("serve", help="Run the FastAPI HTTP server")
    sub.add_parser("bootstrap", help="Run migrations, role setup, and synthetic seed")

    rem = sub.add_parser("reminders", help="Appointment reminder commands")
    rem_sub = rem.add_subparsers(dest="rem_command", required=True)
    rem_run = rem_sub.add_parser("run", help="Send due template reminders")
    rem_run.add_argument("--horizon-hours", type=int, default=48)

    ev = sub.add_parser("eval", help="Run scripted multi-turn evaluations")
    ev.add_argument("--offline", action="store_true", help="Use deterministic fake provider")
    ev.add_argument("--live", action="store_true", help="Use configured live provider")
    ev.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS_PATH)
    ev.add_argument("--output", type=Path, default=DEFAULT_RESULTS_PATH)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    configure_logging(settings.log_level)

    if args.command == "bootstrap":
        bootstrap(settings)
        return 0

    if args.command == "serve":
        app = create_app(settings=settings)
        uvicorn.run(
            app,
            host=settings.host,
            port=settings.port,
            log_config=None,
        )
        return 0

    if args.command == "reminders" and args.rem_command == "run":
        engine = build_engine(settings.effective_app_database_url)
        try:
            service = WhatsAppService(
                session_factory=build_session_factory(engine),
                provider=build_provider(settings),
                transport=build_transport(settings),
                settings=settings,
            )
            result = service.run_due_reminders(horizon_hours=args.horizon_hours)
            print(result.model_dump_json(indent=2))
        finally:
            engine.dispose()
        return 0

    if args.command == "eval":
        offline = not args.live
        results = run_eval_suite(
            scenarios_path=args.scenarios,
            offline=offline,
            settings=settings,
        )
        save_eval_results(results, args.output)
        print(json.dumps(results, indent=2))
        return 0 if results["passed"] == results["total"] else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
