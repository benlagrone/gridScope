#!/usr/bin/env python3
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from zipfile import ZipFile
import json
import socket
import shutil
import tempfile
import time


@dataclass(frozen=True)
class LayerSpec:
    name: str
    query_url: str
    out_fields: str
    where: str = "1=1"
    use_bbox: bool = False


# Houston metro envelope proxy (EPSG:4326), broad enough for 1-hour ring.
HOUSTON_BBOX = (-96.8, 28.7, -94.0, 31.0)

PARCELS = LayerSpec(
    name="parcels",
    query_url=(
        "https://arcweb.hcad.org/server/rest/services/public/public_query/MapServer/0/query"
    ),
    out_fields="HCAD_NUM,owner,state_class,Shape.STArea()",
    where="Shape.STArea() >= 435600 AND Shape.STArea() <= 1742400",
    use_bbox=True,
)

TRANSMISSION = LayerSpec(
    name="transmission",
    query_url=(
        "https://services2.arcgis.com/1cdV1mIckpAyI7Wo/arcgis/rest/services/"
        "Electric_Power_Transmission_Lines/FeatureServer/0/query"
    ),
    out_fields="ID,VOLTAGE,OWNER,STATUS",
    use_bbox=True,
)

WATER = LayerSpec(
    name="water_districts",
    query_url=(
        "https://services2.arcgis.com/82iS1Pc7dgs3LFZv/arcgis/rest/services/"
        "Texas_Water_Service_Boundaries/FeatureServer/0/query"
    ),
    out_fields="PWSId,pwsName,Status",
    use_bbox=True,
)

ROADS_ZIP_URL = "https://www2.census.gov/geo/tiger/TIGER2024/ROADS/tl_2024_48201_roads.zip"
AREAWATER_ZIP_URL = (
    "https://www2.census.gov/geo/tiger/TIGER2024/AREAWATER/tl_2024_48201_areawater.zip"
)
PARCEL_TILE_SIZE_DEGREES = 0.2


def _http_json(url: str) -> dict:
    with urlopen(url, timeout=30) as response:  # nosec B310 - controlled URLs
        return json.loads(response.read().decode("utf-8"))


def _build_params(
    *,
    where: str,
    out_fields: str,
    bbox: tuple[float, float, float, float] | None = None,
) -> dict[str, str]:
    params: dict[str, str] = {
        "where": where,
        "f": "geojson",
        "outFields": out_fields,
        "outSR": "4326",
    }
    if bbox:
        xmin, ymin, xmax, ymax = bbox
        params["geometry"] = f"{xmin},{ymin},{xmax},{ymax}"
        params["geometryType"] = "esriGeometryEnvelope"
        params["inSR"] = "4326"
        params["spatialRel"] = "esriSpatialRelIntersects"
    return params


def _iter_tiles(
    bbox: tuple[float, float, float, float], tile_size_degrees: float
) -> list[tuple[float, float, float, float]]:
    xmin, ymin, xmax, ymax = bbox
    tiles: list[tuple[float, float, float, float]] = []
    x = xmin
    while x < xmax:
        next_x = min(x + tile_size_degrees, xmax)
        y = ymin
        while y < ymax:
            next_y = min(y + tile_size_degrees, ymax)
            tiles.append((x, y, next_x, next_y))
            y = next_y
        x = next_x
    return tiles


def _load_resume_state(state_path: Path) -> tuple[int, int]:
    if not state_path.exists():
        return 0, 0
    data = json.loads(state_path.read_text(encoding="utf-8"))
    return int(data.get("tile_index", 0)), int(data.get("offset", 0))


def _write_resume_state(state_path: Path, tile_index: int, offset: int) -> None:
    state_path.write_text(
        json.dumps({"tile_index": tile_index, "offset": offset}),
        encoding="utf-8",
    )


def _fetch_layer(spec: LayerSpec, output_path: Path) -> None:
    bbox = HOUSTON_BBOX if spec.use_bbox else None
    is_resumable = spec.name == "parcels"
    jsonl_path = output_path.with_suffix(".jsonl")
    state_path = output_path.with_suffix(".state.json")
    all_features: list[dict] = []
    if is_resumable:
        tiles = _iter_tiles(HOUSTON_BBOX, PARCEL_TILE_SIZE_DEGREES)
        seen_ids: set[str] = set()
        if jsonl_path.exists():
            with jsonl_path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        feature = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    parcel_id = (feature.get("properties") or {}).get("HCAD_NUM")
                    if parcel_id:
                        seen_ids.add(str(parcel_id))
        tile_index, offset = _load_resume_state(state_path)
        print(
            f"{spec.name}: resuming at tile {tile_index + 1}/{len(tiles)}, offset {offset}",
            flush=True,
        )
        chunk_size = 200
        for idx in range(tile_index, len(tiles)):
            tile_bbox = tiles[idx]
            current_offset = offset if idx == tile_index else 0
            while True:
                params = _build_params(
                    where=spec.where,
                    out_fields=spec.out_fields,
                    bbox=tile_bbox,
                )
                params["resultOffset"] = str(current_offset)
                params["resultRecordCount"] = str(chunk_size)
                query_url = f"{spec.query_url}?{urlencode(params)}"
                payload: dict | None = None
                for attempt in range(7):
                    try:
                        payload = _http_json(query_url)
                        break
                    except (HTTPError, URLError, socket.timeout, TimeoutError) as exc:
                        if attempt >= 6:
                            raise
                        wait_s = 2.0 * (attempt + 1)
                        print(
                            (
                                f"{spec.name}: tile {idx + 1}/{len(tiles)} offset {current_offset} "
                                f"retry {attempt + 1}/7 after error: {exc}"
                            ),
                            flush=True,
                        )
                        time.sleep(wait_s)
                if payload is None:
                    raise RuntimeError(f"{spec.name}: failed to fetch query page")
                if payload.get("error"):
                    raise RuntimeError(
                        f"{spec.name}: query error at tile {idx + 1}, offset {current_offset}: {payload['error']}"
                    )
                features = payload.get("features") or []
                if not features:
                    break

                kept_features: list[dict] = []
                for feature in features:
                    props = feature.get("properties") or {}
                    parcel_id = props.get("HCAD_NUM")
                    parcel_id_key = str(parcel_id) if parcel_id is not None else None
                    if parcel_id_key and parcel_id_key in seen_ids:
                        continue
                    area_sqft = props.get("Shape.STArea()")
                    if isinstance(area_sqft, (int, float)):
                        props["ACREAGE"] = float(area_sqft) / 43560.0
                    kept_features.append(feature)
                    if parcel_id_key:
                        seen_ids.add(parcel_id_key)

                if kept_features:
                    with jsonl_path.open("a", encoding="utf-8") as out_fh:
                        for feature in kept_features:
                            out_fh.write(json.dumps(feature))
                            out_fh.write("\n")

                current_offset += len(features)
                _write_resume_state(state_path, idx, current_offset)
                print(
                    (
                        f"{spec.name}: tile {idx + 1}/{len(tiles)} "
                        f"fetched {current_offset} features (kept {len(kept_features)})"
                    ),
                    flush=True,
                )
                if len(features) < chunk_size:
                    break

            _write_resume_state(state_path, idx + 1, 0)
            print(f"{spec.name}: completed tile {idx + 1}/{len(tiles)}", flush=True)
        if state_path.exists():
            state_path.unlink()
    else:
        offset = 0
        chunk_size = 1000
        while True:
            params = _build_params(
                where=spec.where,
                out_fields=spec.out_fields,
                bbox=bbox,
            )
            params["resultOffset"] = str(offset)
            params["resultRecordCount"] = str(chunk_size)
            query_url = f"{spec.query_url}?{urlencode(params)}"
            payload: dict | None = None
            for attempt in range(5):
                try:
                    payload = _http_json(query_url)
                    break
                except (HTTPError, URLError, socket.timeout, TimeoutError) as exc:
                    if attempt >= 4:
                        raise
                    wait_s = 1.5 * (attempt + 1)
                    print(f"{spec.name}: retry {attempt + 1}/5 after error: {exc}", flush=True)
                    time.sleep(wait_s)
            if payload is None:
                raise RuntimeError(f"{spec.name}: failed to fetch query page")
            if payload.get("error"):
                raise RuntimeError(f"{spec.name}: query error {payload['error']}")
            features = payload.get("features") or []
            if not features:
                break
            all_features.extend(features)
            print(f"{spec.name}: fetched {offset + len(features)}", flush=True)
            if len(features) < chunk_size:
                break
            offset += len(features)

    if is_resumable:
        merged_features: list[dict] = []
        with jsonl_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                merged_features.append(json.loads(line))
        feature_collection = {"type": "FeatureCollection", "features": merged_features}
    else:
        feature_collection = {"type": "FeatureCollection", "features": all_features}
    output_path.write_text(json.dumps(feature_collection), encoding="utf-8")
    print(f"{spec.name}: wrote {output_path}")


def _download_file(url: str, output_path: Path) -> None:
    with urlopen(url, timeout=240) as response:  # nosec B310 - controlled URLs
        output_path.write_bytes(response.read())
    print(f"downloaded {url} -> {output_path}")


def _extract_from_zip(zip_path: Path, output_dir: Path, prefix: str, rename_to: str) -> None:
    allowed_suffixes = {".shp", ".shx", ".dbf", ".prj", ".cpg"}
    with ZipFile(zip_path) as archive:
        members = [
            name
            for name in archive.namelist()
            if name.startswith(prefix) and Path(name).suffix.lower() in allowed_suffixes
        ]
        if not members:
            raise ValueError(f"No members with prefix '{prefix}' in {zip_path}")
        for member in members:
            suffix = Path(member).suffix
            target = output_dir / f"{rename_to}{suffix}"
            with archive.open(member) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            print(f"extracted {member} -> {target}")


def main() -> int:
    base_dir = Path(__file__).resolve().parents[1]
    out_dir = base_dir / "real_data" / "tx_houston"
    out_dir.mkdir(parents=True, exist_ok=True)

    _fetch_layer(PARCELS, out_dir / "parcels.geojson")
    _fetch_layer(TRANSMISSION, out_dir / "transmission.geojson")
    _fetch_layer(WATER, out_dir / "water_districts.geojson")

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        roads_zip = tmp / "roads.zip"
        areawater_zip = tmp / "areawater.zip"
        _download_file(ROADS_ZIP_URL, roads_zip)
        _download_file(AREAWATER_ZIP_URL, areawater_zip)
        _extract_from_zip(
            roads_zip,
            out_dir,
            prefix="tl_2024_48201_roads",
            rename_to="fiber",
        )
        _extract_from_zip(
            areawater_zip,
            out_dir,
            prefix="tl_2024_48201_areawater",
            rename_to="floodplain",
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
