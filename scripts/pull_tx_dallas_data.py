#!/usr/bin/env python3
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
from zipfile import ZipFile
import json
import shutil
import tempfile


@dataclass(frozen=True)
class LayerSpec:
    name: str
    query_url: str
    out_fields: str
    where: str = "1=1"
    use_bbox: bool = False


# Dallas County, TX bounding envelope (EPSG:4326)
DALLAS_BBOX = (-97.06, 32.54, -96.46, 33.03)

PARCELS = LayerSpec(
    name="parcels",
    query_url=(
        "https://services6.arcgis.com/2yF1BNcZtu43QAOt/arcgis/rest/services/"
        "Dallas_County_Parcel_Clipped/FeatureServer/0/query"
    ),
    out_fields="Prop_ID,OWNER_NAME,GIS_AREA,GIS_AREA_U,SITUS_STAT,COUNTY",
    where="SITUS_STAT = 'TX'",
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

ROADS_ZIP_URL = "https://www2.census.gov/geo/tiger/TIGER2024/ROADS/tl_2024_48113_roads.zip"
AREAWATER_ZIP_URL = (
    "https://www2.census.gov/geo/tiger/TIGER2024/AREAWATER/tl_2024_48113_areawater.zip"
)


def _http_json(url: str) -> dict:
    with urlopen(url, timeout=120) as response:  # nosec B310 - controlled URLs
        return json.loads(response.read().decode("utf-8"))


def _build_params(
    *,
    where: str,
    out_fields: str,
    return_ids_only: bool = False,
    object_ids: list[int] | None = None,
    bbox: tuple[float, float, float, float] | None = None,
) -> dict[str, str]:
    params: dict[str, str] = {
        "where": where,
        "f": "json" if return_ids_only else "geojson",
        "outFields": out_fields,
        "outSR": "4326",
    }
    if return_ids_only:
        params["returnIdsOnly"] = "true"
    if object_ids:
        params["objectIds"] = ",".join(str(value) for value in object_ids)
    if bbox:
        xmin, ymin, xmax, ymax = bbox
        params["geometry"] = f"{xmin},{ymin},{xmax},{ymax}"
        params["geometryType"] = "esriGeometryEnvelope"
        params["inSR"] = "4326"
        params["spatialRel"] = "esriSpatialRelIntersects"
    return params


def _fetch_layer(spec: LayerSpec, output_path: Path) -> None:
    bbox = DALLAS_BBOX if spec.use_bbox else None
    all_features: list[dict] = []
    chunk_size = 1000
    offset = 0
    while True:
        params = _build_params(
            where=spec.where,
            out_fields=spec.out_fields,
            bbox=bbox,
        )
        params["resultOffset"] = str(offset)
        params["resultRecordCount"] = str(chunk_size)
        query_url = f"{spec.query_url}?{urlencode(params)}"
        payload = _http_json(query_url)
        features = payload.get("features") or []
        if not features:
            break
        all_features.extend(features)
        print(f"{spec.name}: fetched {len(all_features)}")
        if len(features) < chunk_size:
            break
        offset += len(features)

    feature_collection = {"type": "FeatureCollection", "features": all_features}
    output_path.write_text(json.dumps(feature_collection), encoding="utf-8")
    print(f"{spec.name}: wrote {output_path}")


def _download_file(url: str, output_path: Path) -> None:
    with urlopen(url, timeout=240) as response:  # nosec B310 - controlled URLs
        data = response.read()
    output_path.write_bytes(data)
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
    out_dir = base_dir / "real_data" / "tx"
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
            prefix="tl_2024_48113_roads",
            rename_to="fiber",
        )
        _extract_from_zip(
            areawater_zip,
            out_dir,
            prefix="tl_2024_48113_areawater",
            rename_to="floodplain",
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
