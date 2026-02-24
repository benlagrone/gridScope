from __future__ import annotations

from pathlib import Path
import re
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd


_INACTIVE_QUEUE_STATUSES = {
    "withdrawn",
    "rejected",
    "cancelled",
    "canceled",
    "inactive",
}


def _first_existing_column(df: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    for name in candidates:
        if name in df.columns:
            return name
    return None


def _normalize_key(value: object) -> str:
    text = str(value or "").strip().upper()
    text = re.sub(r"[^A-Z0-9]+", "", text)
    return text


def derive_substation_tier(voltage_kv: pd.Series) -> pd.Series:
    kv = pd.to_numeric(voltage_kv, errors="coerce")
    return pd.Series(
        np.select(
            [
                kv >= 345.0,
                kv >= 138.0,
            ],
            [
                "EHV",
                "HV",
            ],
            default="Distribution",
        ),
        index=voltage_kv.index,
        dtype="string",
    )


def compute_regional_pending_mw(
    centroids: gpd.GeoDataFrame,
    queue_csv_path: str | None,
    projected_crs: str,
    radius_m: float,
    logger: Any,
) -> pd.DataFrame:
    out = centroids[["parcel_id"]].copy()
    out["regional_pending_mw"] = 0.0
    if centroids.empty or not queue_csv_path:
        return out

    queue_path = Path(queue_csv_path)
    if not queue_path.exists():
        logger.info("ERCOT large load queue file not found at '%s'; regional_pending_mw defaults to 0.", queue_path)
        return out

    try:
        raw = pd.read_csv(queue_path, dtype=str)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Unable to read ERCOT queue file '%s': %s", queue_path, exc)
        return out
    if raw.empty:
        return out

    mw_col = _first_existing_column(raw, ("requested_mw", "requested_mva", "mw", "load_mw"))
    lat_col = _first_existing_column(raw, ("latitude", "lat", "y"))
    lon_col = _first_existing_column(raw, ("longitude", "lon", "lng", "x"))
    status_col = _first_existing_column(raw, ("status", "request_status"))

    if not mw_col or not lat_col or not lon_col:
        logger.warning(
            "ERCOT queue file '%s' is missing required columns. Expected requested_mw + latitude + longitude.",
            queue_path,
        )
        return out

    queue = raw.copy()
    queue["requested_mw"] = pd.to_numeric(queue[mw_col], errors="coerce")
    queue["latitude"] = pd.to_numeric(queue[lat_col], errors="coerce")
    queue["longitude"] = pd.to_numeric(queue[lon_col], errors="coerce")
    queue = queue.loc[
        queue["requested_mw"].notna() & queue["latitude"].notna() & queue["longitude"].notna()
    ].copy()
    if status_col:
        queue["_status_norm"] = queue[status_col].fillna("").astype(str).str.strip().str.lower()
        queue = queue.loc[~queue["_status_norm"].isin(_INACTIVE_QUEUE_STATUSES)].copy()
    if queue.empty:
        return out

    queue_points = gpd.GeoDataFrame(
        queue[["requested_mw"]].copy(),
        geometry=gpd.points_from_xy(queue["longitude"], queue["latitude"]),
        crs="EPSG:4326",
    )
    queue_points = queue_points.to_crs(projected_crs)

    buffers = centroids[["parcel_id", "geometry"]].copy()
    buffers["geometry"] = buffers.geometry.buffer(float(radius_m))
    buffers = buffers.loc[buffers.geometry.notna() & ~buffers.geometry.is_empty].copy()
    if buffers.empty:
        return out

    try:
        hits = gpd.sjoin(
            queue_points[["requested_mw", "geometry"]],
            buffers[["parcel_id", "geometry"]],
            how="inner",
            predicate="within",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed spatial join for ERCOT queue aggregation: %s", exc)
        return out

    if hits.empty:
        return out

    grouped = (
        hits.groupby("parcel_id", as_index=False)["requested_mw"]
        .sum()
        .rename(columns={"requested_mw": "regional_pending_mw"})
    )
    merged = out.merge(grouped, on="parcel_id", how="left", suffixes=("", "_new"))
    merged["regional_pending_mw"] = pd.to_numeric(
        merged["regional_pending_mw_new"], errors="coerce"
    ).combine_first(pd.to_numeric(merged["regional_pending_mw"], errors="coerce")).fillna(0.0)
    return merged[["parcel_id", "regional_pending_mw"]]


def load_puct_transmission_projects(
    puct_projects_csv_path: str | None,
    logger: Any,
) -> pd.DataFrame:
    columns = ["substation_key", "substation_upgrade_mva", "substation_upgrade_year"]
    if not puct_projects_csv_path:
        return pd.DataFrame(columns=columns)

    path = Path(puct_projects_csv_path)
    if not path.exists():
        logger.info("PUCT transmission project file not found at '%s'; substation upgrade fields will be null.", path)
        return pd.DataFrame(columns=columns)

    try:
        raw = pd.read_csv(path, dtype=str)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Unable to read PUCT project file '%s': %s", path, exc)
        return pd.DataFrame(columns=columns)
    if raw.empty:
        return pd.DataFrame(columns=columns)

    substation_col = _first_existing_column(raw, ("substation_name", "nearest_substation_id", "substation"))
    if not substation_col:
        logger.warning("PUCT project file '%s' has no substation name column.", path)
        return pd.DataFrame(columns=columns)

    status_col = _first_existing_column(raw, ("status", "project_status"))
    year_col = _first_existing_column(raw, ("in_service_year", "service_year", "planned_in_service_year"))
    mva_col = _first_existing_column(raw, ("upgrade_mva", "added_mva", "capacity_mva"))

    projects = raw.copy()
    projects["substation_key"] = projects[substation_col].map(_normalize_key)
    projects = projects.loc[projects["substation_key"].ne("")].copy()
    if status_col:
        projects["_status_norm"] = projects[status_col].fillna("").astype(str).str.strip().str.lower()
        projects = projects.loc[~projects["_status_norm"].isin(_INACTIVE_QUEUE_STATUSES)].copy()
    if projects.empty:
        return pd.DataFrame(columns=columns)

    projects["substation_upgrade_mva"] = (
        pd.to_numeric(projects[mva_col], errors="coerce") if mva_col else np.nan
    )
    projects["substation_upgrade_year"] = (
        pd.to_numeric(projects[year_col], errors="coerce") if year_col else np.nan
    )
    projects = projects.loc[
        projects["substation_upgrade_mva"].notna() | projects["substation_upgrade_year"].notna()
    ].copy()
    if projects.empty:
        return pd.DataFrame(columns=columns)

    grouped = projects.groupby("substation_key", as_index=False).agg(
        substation_upgrade_mva=("substation_upgrade_mva", "max"),
        substation_upgrade_year=("substation_upgrade_year", "min"),
    )
    return grouped


def attach_substation_upgrades(
    features: pd.DataFrame,
    substation_projects: pd.DataFrame,
) -> pd.DataFrame:
    out = features.copy()
    out["substation_upgrade_mva"] = np.nan
    out["substation_upgrade_year"] = np.nan

    if out.empty or substation_projects.empty:
        return out

    out["_substation_key"] = out.get("nearest_substation_id", pd.Series("", index=out.index)).map(_normalize_key)
    merged = out.merge(substation_projects, left_on="_substation_key", right_on="substation_key", how="left")
    merged["substation_upgrade_mva"] = pd.to_numeric(
        merged.get("substation_upgrade_mva_y", merged.get("substation_upgrade_mva")),
        errors="coerce",
    ).combine_first(pd.to_numeric(merged.get("substation_upgrade_mva_x"), errors="coerce"))
    merged["substation_upgrade_year"] = pd.to_numeric(
        merged.get("substation_upgrade_year_y", merged.get("substation_upgrade_year")),
        errors="coerce",
    ).combine_first(pd.to_numeric(merged.get("substation_upgrade_year_x"), errors="coerce"))
    return merged.drop(
        columns=[
            "_substation_key",
            "substation_key",
            "substation_upgrade_mva_x",
            "substation_upgrade_mva_y",
            "substation_upgrade_year_x",
            "substation_upgrade_year_y",
        ],
        errors="ignore",
    )
