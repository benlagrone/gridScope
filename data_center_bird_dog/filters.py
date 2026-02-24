from __future__ import annotations

import re
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd

from .config import FloodplainLayerConfig, ThresholdConfig


def select_hundred_year_floodplain(
    floodplain: gpd.GeoDataFrame,
    config: FloodplainLayerConfig,
    logger: Any,
) -> gpd.GeoDataFrame:
    if floodplain.empty:
        return floodplain.copy()

    zone_field = "flood_zone"
    if zone_field not in floodplain.columns:
        logger.warning("Floodplain zone column not found; using full floodplain layer.")
        return floodplain.copy()

    if config.zone_field is None:
        logger.warning(
            "Floodplain zone field is not configured; using full floodplain layer as 100-year floodplain."
        )
        return floodplain.copy()

    zone_values = floodplain[zone_field].fillna("").astype(str).str.upper().str.strip()
    exact_codes = {code.upper().strip() for code in config.hundred_year_values}
    exact_match = zone_values.isin(exact_codes)

    contains_match = pd.Series(False, index=floodplain.index)
    for token in config.hundred_year_contains:
        contains_match = contains_match | zone_values.str.contains(
            re.escape(token.upper()),
            regex=True,
            na=False,
        )

    selected = floodplain.loc[exact_match | contains_match].copy()
    logger.info(
        "Selected %d features as 100-year floodplain from %d total.",
        len(selected),
        len(floodplain),
    )
    return selected


def filter_transmission_lines(
    transmission: gpd.GeoDataFrame,
    min_voltage_kv: float,
) -> gpd.GeoDataFrame:
    return transmission.loc[transmission["voltage"] >= min_voltage_kv].copy()


def filter_parcels(
    parcels: gpd.GeoDataFrame,
    floodplain_100: gpd.GeoDataFrame,
    thresholds: ThresholdConfig,
) -> gpd.GeoDataFrame:
    filtered = parcels.loc[
        (parcels["acreage"] >= thresholds.min_acreage)
        & (parcels["acreage"] <= thresholds.max_acreage)
    ].copy()

    zoning_mask = _allowed_zoning_mask(
        filtered["zoning"],
        thresholds.accepted_zoning_keywords,
    )
    filtered = filtered.loc[zoning_mask].copy()

    overlap_df = compute_floodplain_overlap_pct(filtered, floodplain_100)
    filtered = filtered.merge(overlap_df, on="parcel_id", how="left")
    filtered["floodplain_overlap_pct"] = filtered["floodplain_overlap_pct"].fillna(0.0)
    filtered = filtered.loc[
        filtered["floodplain_overlap_pct"] <= thresholds.max_floodplain_overlap_pct
    ].copy()

    ratio_df = compute_largest_fragment_ratio(filtered)
    filtered = filtered.merge(ratio_df, on="parcel_id", how="left")
    filtered["largest_fragment_ratio"] = filtered["largest_fragment_ratio"].fillna(0.0)
    filtered = filtered.loc[
        filtered["largest_fragment_ratio"] >= thresholds.multipolygon_contiguous_ratio
    ].copy()

    return filtered.reset_index(drop=True)


def compute_floodplain_overlap_pct(
    parcels: gpd.GeoDataFrame,
    floodplain_100: gpd.GeoDataFrame,
) -> pd.DataFrame:
    result = parcels[["parcel_id", "geometry"]].copy()
    result["parcel_area_m2"] = result.geometry.area

    if floodplain_100.empty:
        result["floodplain_overlap_pct"] = 0.0
        return result[["parcel_id", "floodplain_overlap_pct"]]

    # Overlay computes parcel/flood intersections in a vectorized pass.
    intersections = gpd.overlay(
        result[["parcel_id", "geometry"]],
        floodplain_100[["geometry"]],
        how="intersection",
        keep_geom_type=False,
    )
    if intersections.empty:
        result["floodplain_overlap_pct"] = 0.0
        return result[["parcel_id", "floodplain_overlap_pct"]]

    intersections["overlap_area_m2"] = intersections.geometry.area.clip(lower=0.0)
    overlap = (
        intersections.groupby("parcel_id", as_index=False)["overlap_area_m2"]
        .sum()
        .rename(columns={"overlap_area_m2": "floodplain_overlap_area_m2"})
    )
    merged = result.merge(overlap, on="parcel_id", how="left")
    merged["floodplain_overlap_area_m2"] = merged["floodplain_overlap_area_m2"].fillna(0.0)

    area = merged["parcel_area_m2"].replace({0.0: np.nan})
    merged["floodplain_overlap_pct"] = (
        (merged["floodplain_overlap_area_m2"] / area) * 100.0
    ).fillna(0.0)
    return merged[["parcel_id", "floodplain_overlap_pct"]]


def compute_largest_fragment_ratio(parcels: gpd.GeoDataFrame) -> pd.DataFrame:
    # Explode multipolygons and compare largest fragment area to total parcel area.
    exploded = parcels[["parcel_id", "geometry"]].explode(index_parts=False)
    exploded["fragment_area_m2"] = exploded.geometry.area.clip(lower=0.0)

    agg = exploded.groupby("parcel_id", as_index=False).agg(
        total_area_m2=("fragment_area_m2", "sum"),
        largest_fragment_m2=("fragment_area_m2", "max"),
    )
    agg["largest_fragment_ratio"] = np.where(
        agg["total_area_m2"] > 0.0,
        agg["largest_fragment_m2"] / agg["total_area_m2"],
        0.0,
    )
    return agg[["parcel_id", "largest_fragment_ratio"]]


def add_nearest_distance(
    centroids: gpd.GeoDataFrame,
    targets: gpd.GeoDataFrame | None,
    distance_col: str,
    target_id_col: str | None = None,
    target_value_cols: list[str] | None = None,
) -> pd.DataFrame:
    requested_value_cols = target_value_cols or []
    selected_value_cols = [col for col in requested_value_cols if targets is not None and col in targets.columns]
    if targets is None or targets.empty:
        fallback = centroids[["parcel_id"]].copy()
        fallback[distance_col] = np.inf
        if target_id_col:
            fallback[target_id_col] = pd.NA
        for col in requested_value_cols:
            fallback[col] = pd.NA
        return fallback

    keep_cols = ["geometry"]
    if target_id_col and target_id_col in targets.columns:
        keep_cols.append(target_id_col)
    keep_cols.extend(selected_value_cols)

    joined = gpd.sjoin_nearest(
        centroids[["parcel_id", "geometry"]],
        targets[keep_cols],
        how="left",
        distance_col=distance_col,
    )
    # Keep first instance for any duplicate column labels from upstream normalization.
    joined = joined.loc[:, ~joined.columns.duplicated(keep="first")]
    # Deterministic tie-break for equidistant targets.
    joined = joined.sort_values(["parcel_id", distance_col]).drop_duplicates(
        subset=["parcel_id"],
        keep="first",
    )

    output_cols = ["parcel_id", distance_col]
    if target_id_col and target_id_col in joined.columns:
        output_cols.append(target_id_col)
    for col in requested_value_cols:
        if col not in joined.columns:
            joined[col] = pd.NA
    output_cols.extend(requested_value_cols)
    output_cols = list(dict.fromkeys(output_cols))
    return joined[output_cols]


def mark_within_water_district(
    parcels_geom: gpd.GeoDataFrame,
    water_districts: gpd.GeoDataFrame | None,
) -> pd.Series:
    if water_districts is None or water_districts.empty:
        return pd.Series(False, index=parcels_geom.index)

    hits = gpd.sjoin(
        parcels_geom[["parcel_id", "geometry"]],
        water_districts[["geometry"]],
        how="left",
        predicate="within",
    )
    matched_ids = hits.loc[hits["index_right"].notna(), "parcel_id"].unique()
    return parcels_geom["parcel_id"].isin(matched_ids)


def _allowed_zoning_mask(zoning: pd.Series, keywords: list[str]) -> pd.Series:
    null_or_blank = zoning.isna() | zoning.astype(str).str.strip().eq("")
    if not keywords:
        return null_or_blank

    pattern = "|".join(re.escape(token) for token in keywords if token)
    if not pattern:
        return null_or_blank

    keyword_match = zoning.fillna("").astype(str).str.contains(pattern, case=False, regex=True)
    return null_or_blank | keyword_match
