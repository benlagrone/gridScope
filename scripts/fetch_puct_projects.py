#!/usr/bin/env python3
from __future__ import annotations

import argparse
from io import StringIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pandas as pd


DEFAULT_OUTPUT = "data_sources/puct_transmission_projects.csv"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch/normalize PUCT transmission project data into GridScope schema.",
    )
    parser.add_argument(
        "--source-csv",
        default="",
        help="Existing CSV file to normalize.",
    )
    parser.add_argument(
        "--source-url",
        default="",
        help="HTTP(S) CSV URL to normalize.",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        help=f"Output CSV path (default: {DEFAULT_OUTPUT}).",
    )
    return parser.parse_args()


def _read_source(source_csv: str, source_url: str) -> pd.DataFrame:
    if source_csv.strip():
        return pd.read_csv(Path(source_csv).expanduser().resolve(), dtype=str)
    if source_url.strip():
        req = Request(source_url, headers={"User-Agent": "GridScopePUCTFetcher/1.0"})  # nosec B310
        with urlopen(req, timeout=180) as response:  # nosec B310
            payload = response.read().decode("utf-8", errors="replace")
        return pd.read_csv(StringIO(payload), dtype=str)
    raise ValueError("Provide either --source-csv or --source-url.")


def _first_existing_column(df: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    for col in candidates:
        if col in df.columns:
            return col
    return None


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    mappings: dict[str, tuple[str, ...]] = {
        "project_id": ("project_id", "id"),
        "substation_name": ("substation_name", "substation", "nearest_substation"),
        "county": ("county", "county_name"),
        "voltage_kv": ("voltage_kv", "kv", "voltage"),
        "upgrade_mva": ("upgrade_mva", "added_mva", "capacity_mva"),
        "in_service_year": ("in_service_year", "service_year", "target_year"),
        "status": ("status", "project_status"),
        "latitude": ("latitude", "lat", "y"),
        "longitude": ("longitude", "lon", "lng", "x"),
    }
    for target_col, source_candidates in mappings.items():
        source_col = _first_existing_column(df, source_candidates)
        out[target_col] = df[source_col] if source_col else ""

    out["voltage_kv"] = pd.to_numeric(out["voltage_kv"], errors="coerce")
    out["upgrade_mva"] = pd.to_numeric(out["upgrade_mva"], errors="coerce")
    out["in_service_year"] = pd.to_numeric(out["in_service_year"], errors="coerce")
    out["latitude"] = pd.to_numeric(out["latitude"], errors="coerce")
    out["longitude"] = pd.to_numeric(out["longitude"], errors="coerce")
    return out


def main() -> int:
    args = _parse_args()
    try:
        raw = _read_source(args.source_csv, args.source_url)
    except (ValueError, FileNotFoundError, HTTPError, URLError) as exc:
        print(f"Failed to read source: {exc}")
        return 1

    normalized = _normalize(raw)
    output_path = Path(args.output).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    normalized.to_csv(output_path, index=False)
    print(f"Wrote {len(normalized)} rows to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
