from __future__ import annotations

import geopandas as gpd
import pandas as pd


def count_nearby_ehv_corridors(
    centroids: gpd.GeoDataFrame,
    transmission: gpd.GeoDataFrame | None,
    radius_m: float,
    ehv_voltage_kv: float,
    line_id_col: str = "line_id",
    voltage_col: str = "voltage",
) -> pd.DataFrame:
    out = centroids[["parcel_id"]].copy()
    out["nearby_ehv_corridor_count"] = 0
    if centroids.empty or transmission is None or transmission.empty:
        return out
    if voltage_col not in transmission.columns:
        return out

    ehv_lines = transmission.loc[
        pd.to_numeric(transmission[voltage_col], errors="coerce") >= float(ehv_voltage_kv)
    ].copy()
    if ehv_lines.empty:
        return out
    if line_id_col not in ehv_lines.columns:
        ehv_lines[line_id_col] = ehv_lines.index.astype(str)

    buffers = centroids[["parcel_id", "geometry"]].copy()
    buffers["geometry"] = buffers.geometry.buffer(float(radius_m))
    buffers = buffers.loc[buffers.geometry.notna() & ~buffers.geometry.is_empty].copy()
    if buffers.empty:
        return out

    try:
        hits = gpd.sjoin(
            ehv_lines[[line_id_col, "geometry"]],
            buffers[["parcel_id", "geometry"]],
            how="inner",
            predicate="intersects",
        )
    except Exception:  # noqa: BLE001
        return out

    if hits.empty:
        return out

    counts = (
        hits.groupby("parcel_id", as_index=False)[line_id_col]
        .nunique()
        .rename(columns={line_id_col: "nearby_ehv_corridor_count"})
    )
    merged = out.merge(counts, on="parcel_id", how="left", suffixes=("", "_new"))
    merged["nearby_ehv_corridor_count"] = (
        pd.to_numeric(merged["nearby_ehv_corridor_count_new"], errors="coerce")
        .fillna(pd.to_numeric(merged["nearby_ehv_corridor_count"], errors="coerce").fillna(0))
        .fillna(0)
        .astype(int)
    )
    return merged[["parcel_id", "nearby_ehv_corridor_count"]]
