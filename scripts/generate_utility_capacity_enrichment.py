#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data_center_bird_dog.config import load_config
from data_center_bird_dog.enrichment.utility_capacity import write_utility_capacity_enrichment


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate utility capacity enrichment CSV for ranked parcel outputs.",
    )
    parser.add_argument(
        "--config",
        required=True,
        help="Pipeline config file used to resolve default output paths.",
    )
    parser.add_argument(
        "--ranked-csv",
        default="",
        help="Optional ranked CSV override. Defaults to config output ranked file.",
    )
    parser.add_argument(
        "--output-csv",
        default="",
        help="Optional enrichment output override. Defaults to <output_dir>/utility_capacity_enrichment.csv.",
    )
    parser.add_argument(
        "--manual-overrides",
        default="",
        help=(
            "Optional manual capacity override CSV. "
            "Defaults to <parcel_layer_dir>/manual_capacity_overrides.csv when present."
        ),
    )
    parser.add_argument(
        "--utility-studies",
        default="",
        help=(
            "Optional utility study CSV. "
            "Defaults to <parcel_layer_dir>/utility_capacity_studies.csv when present."
        ),
    )
    parser.add_argument(
        "--feasibility-requests",
        default="",
        help=(
            "Optional utility feasibility CSV. "
            "Defaults to data_sources.utility_feasibility_requests when configured, "
            "otherwise <parcel_layer_dir>/utility_feasibility_requests.csv when present."
        ),
    )
    parser.add_argument(
        "--target-mw",
        type=float,
        default=25.0,
        help="Capacity target MW used for derived status fields.",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    config = load_config(args.config)

    output_dir = Path(config.output.directory)
    ranked_csv = (
        Path(args.ranked_csv).expanduser().resolve()
        if args.ranked_csv.strip()
        else (output_dir / config.output.ranked_filename)
    )
    enrichment_csv = (
        Path(args.output_csv).expanduser().resolve()
        if args.output_csv.strip()
        else (output_dir / "utility_capacity_enrichment.csv")
    )

    if args.manual_overrides.strip():
        manual_path: str | Path | None = Path(args.manual_overrides).expanduser().resolve()
    else:
        inferred_manual_path = Path(config.layers.parcels.path).resolve().parent / "manual_capacity_overrides.csv"
        manual_path = inferred_manual_path if inferred_manual_path.exists() else None

    if args.utility_studies.strip():
        studies_path: str | Path | None = Path(args.utility_studies).expanduser().resolve()
    else:
        inferred_studies_path = Path(config.layers.parcels.path).resolve().parent / "utility_capacity_studies.csv"
        studies_path = inferred_studies_path if inferred_studies_path.exists() else None

    if args.feasibility_requests.strip():
        feasibility_path: str | Path | None = Path(args.feasibility_requests).expanduser().resolve()
    else:
        configured_feasibility = config.data_sources.utility_feasibility_requests
        if configured_feasibility:
            configured_feasibility_path = Path(configured_feasibility).resolve()
            feasibility_path = (
                configured_feasibility_path if configured_feasibility_path.exists() else None
            )
        else:
            inferred_feasibility_path = (
                Path(config.layers.parcels.path).resolve().parent / "utility_feasibility_requests.csv"
            )
            feasibility_path = inferred_feasibility_path if inferred_feasibility_path.exists() else None

    enrichment = write_utility_capacity_enrichment(
        ranked_csv_path=ranked_csv,
        output_csv_path=enrichment_csv,
        utility_name=config.utility_territory_name,
        utility_studies_path=studies_path,
        manual_overrides_path=manual_path,
        feasibility_requests_path=feasibility_path,
        target_capacity_mw=float(args.target_mw),
    )
    confirmed_count = int(enrichment["utility_meets_target_mw"].fillna(False).sum())
    print(f"Enrichment rows: {len(enrichment)}")
    print(f"Utility confirmed >= {int(args.target_mw)}MW: {confirmed_count}")
    print(f"Wrote: {enrichment_csv}")
    if manual_path:
        print(f"Manual overrides source: {manual_path}")
    if studies_path:
        print(f"Utility studies source: {studies_path}")
    if feasibility_path:
        print(f"Feasibility source: {feasibility_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
