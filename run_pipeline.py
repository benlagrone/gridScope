#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import traceback

from data_center_bird_dog.env_loader import load_project_dotenv
from data_center_bird_dog.pipeline import run_pipeline

load_project_dotenv()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the 25MW data center parcel discovery pipeline.",
    )
    parser.add_argument(
        "--config",
        required=True,
        help="Path to YAML config file.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        help="Logging level (DEBUG, INFO, WARNING, ERROR).",
    )
    parser.add_argument(
        "--state",
        action="append",
        default=[],
        help=(
            "State code filter override (repeatable, supports comma-separated values). "
            "Example: --state OR --state WA,ID"
        ),
    )
    return parser.parse_args()


def _parse_state_codes(raw_values: list[str]) -> list[str]:
    codes: list[str] = []
    for raw in raw_values:
        for token in raw.split(","):
            code = token.strip().upper()
            if code:
                codes.append(code)
    return sorted(set(codes))


def main() -> int:
    args = _parse_args()
    try:
        state_codes = _parse_state_codes(args.state)
        result = run_pipeline(
            config_path=args.config,
            log_level=args.log_level,
            state_codes_override=state_codes or None,
        )
        print(json.dumps(result.to_dict(), indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"Pipeline failed: {exc}")
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
