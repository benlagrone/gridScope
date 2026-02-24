#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


DEFAULT_ENDPOINT = "https://overpass-api.de/api/interpreter"
# Texas bounding box (south,west,north,east) for Overpass.
DEFAULT_BBOX = "25.84,-106.65,36.50,-93.51"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch OSM substations via Overpass API and write GeoJSON.",
    )
    parser.add_argument(
        "--output",
        default="real_data/tx/substations.geojson",
        help="Output GeoJSON path.",
    )
    parser.add_argument(
        "--bbox",
        default=DEFAULT_BBOX,
        help="Overpass bbox in south,west,north,east format.",
    )
    parser.add_argument(
        "--endpoint",
        default=DEFAULT_ENDPOINT,
        help="Overpass API endpoint.",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=180,
        help="Overpass query timeout seconds.",
    )
    return parser.parse_args()


def _parse_bbox(raw_bbox: str) -> tuple[float, float, float, float]:
    parts = [part.strip() for part in raw_bbox.split(",")]
    if len(parts) != 4:
        raise ValueError("bbox must be 'south,west,north,east'")
    south, west, north, east = (float(part) for part in parts)
    if not (south < north and west < east):
        raise ValueError("bbox must satisfy south < north and west < east")
    return south, west, north, east


def _build_overpass_query(
    south: float,
    west: float,
    north: float,
    east: float,
    timeout_seconds: int,
) -> str:
    bbox = f"{south},{west},{north},{east}"
    return (
        f"[out:json][timeout:{timeout_seconds}];"
        "("
        f'node["power"="substation"]({bbox});'
        f'way["power"="substation"]({bbox});'
        f'relation["power"="substation"]({bbox});'
        ");"
        "out center tags;"
    )


def _extract_kv(voltage_value: str | None) -> float | None:
    if not voltage_value:
        return None
    numbers = re.findall(r"\d+(?:\.\d+)?", voltage_value)
    if not numbers:
        return None
    parsed: list[float] = []
    for token in numbers:
        value = float(token)
        if value > 2000:
            # OSM voltage tags are often in volts (e.g. 138000).
            value = value / 1000.0
        parsed.append(value)
    if not parsed:
        return None
    return max(parsed)


def _fetch_overpass_json(endpoint: str, query: str) -> dict:
    payload = query.encode("utf-8")
    req = Request(
        endpoint,
        data=payload,
        headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "User-Agent": "GridScopeSubstationFetcher/1.0",
        },
        method="POST",
    )
    with urlopen(req, timeout=240) as resp:  # nosec B310 - explicit external endpoint.
        return json.loads(resp.read().decode("utf-8"))


def _element_point(element: dict) -> tuple[float, float] | None:
    if "lat" in element and "lon" in element:
        return float(element["lon"]), float(element["lat"])
    center = element.get("center")
    if isinstance(center, dict) and "lat" in center and "lon" in center:
        return float(center["lon"]), float(center["lat"])
    return None


def _to_feature(element: dict) -> dict | None:
    point = _element_point(element)
    if point is None:
        return None
    lon, lat = point
    tags = element.get("tags") or {}
    voltage_raw = tags.get("voltage")
    kv = _extract_kv(voltage_raw)
    osm_type = str(element.get("type", ""))
    osm_id = str(element.get("id", ""))
    substation_id = f"{osm_type}/{osm_id}" if osm_type and osm_id else osm_id
    name = tags.get("name") or tags.get("ref") or substation_id
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {
            # Canonical fields expected by pipeline config examples.
            "NAME": name,
            "KV": kv,
            "substation_id": substation_id,
            "name": name,
            "operator": tags.get("operator"),
            "voltage": voltage_raw,
            "kv": kv,
            "osm_type": osm_type,
            "osm_id": osm_id,
            "source": "osm_overpass",
        },
    }


def main() -> int:
    args = _parse_args()
    try:
        south, west, north, east = _parse_bbox(args.bbox)
        query = _build_overpass_query(
            south=south,
            west=west,
            north=north,
            east=east,
            timeout_seconds=args.timeout_seconds,
        )
        payload = _fetch_overpass_json(args.endpoint, query)
    except (ValueError, HTTPError, URLError, TimeoutError) as exc:
        print(f"Failed to fetch substations: {exc}")
        return 1

    elements = payload.get("elements") or []
    features: list[dict] = []
    for element in elements:
        feature = _to_feature(element)
        if feature is not None:
            features.append(feature)

    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    geojson = {"type": "FeatureCollection", "features": features}
    out_path.write_text(json.dumps(geojson), encoding="utf-8")
    print(f"Wrote {len(features)} substations to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
