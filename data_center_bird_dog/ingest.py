from __future__ import annotations

from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd

from .config import AppConfig


def load_layers(config: AppConfig, logger: Any) -> dict[str, gpd.GeoDataFrame | None]:
    logger.info("Loading parcel layer: %s", config.layers.parcels.path)
    parcels = _load_parcels(config)

    logger.info("Loading transmission layer: %s", config.layers.transmission.path)
    transmission = _load_transmission(config)

    logger.info("Loading floodplain layer: %s", config.layers.floodplain.path)
    floodplain = _load_floodplain(config)

    logger.info("Loading fiber layer: %s", config.layers.fiber.path)
    fiber = _load_fiber(config)

    logger.info("Loading water district layer: %s", config.layers.water_districts.path)
    water = _load_water_districts(config)

    substation = None
    if config.layers.substation.path:
        substation_path = Path(config.layers.substation.path)
        if substation_path.exists():
            logger.info("Loading substation layer: %s", config.layers.substation.path)
            substation = _load_substations(config)
        else:
            logger.warning(
                "Configured substation layer not found at '%s'; using transmission-only power proxy fallback.",
                config.layers.substation.path,
            )
    else:
        logger.info("Substation layer omitted by config; substation distances will be null.")

    ercot_backbone = None
    if config.layers.ercot_backbone.path:
        backbone_path = Path(config.layers.ercot_backbone.path)
        if backbone_path.exists():
            logger.info("Loading ERCOT backbone layer: %s", config.layers.ercot_backbone.path)
            ercot_backbone = _load_ercot_backbone(config)
        else:
            logger.warning(
                "Configured ERCOT backbone layer not found at '%s'; backbone distance will be null.",
                config.layers.ercot_backbone.path,
            )
    else:
        logger.info("ERCOT backbone layer omitted by config; backbone distances will be null.")

    target_crs = config.thresholds.projected_crs
    layers = {
        "parcels": _to_target_crs(parcels, target_crs),
        "transmission": _to_target_crs(transmission, target_crs),
        "floodplain": _to_target_crs(floodplain, target_crs),
        "fiber": _to_target_crs(fiber, target_crs),
        "water": _to_target_crs(water, target_crs),
        "substation": _to_target_crs(substation, target_crs) if substation is not None else None,
        "ercot_backbone": _to_target_crs(ercot_backbone, target_crs)
        if ercot_backbone is not None
        else None,
    }
    return layers


def _load_parcels(config: AppConfig) -> gpd.GeoDataFrame:
    gdf = _read_geodataframe(config.layers.parcels.path, "parcels")
    owner_field = config.layers.parcels.owner_name_field
    if owner_field not in gdf.columns:
        raise ValueError(
            "Configured parcel owner field "
            f"'{owner_field}' not found in parcel layer columns."
        )
    mapping = {
        "parcel_id": config.layers.parcels.parcel_id_field,
        "owner_name": owner_field,
        "acreage": config.layers.parcels.acreage_field,
    }
    if config.layers.parcels.zoning_field:
        mapping["zoning"] = config.layers.parcels.zoning_field
    standardized = _standardize_columns(gdf, mapping, "parcels", optional=("zoning",))
    if "zoning" not in standardized.columns:
        standardized["zoning"] = pd.NA

    standardized["parcel_id"] = standardized["parcel_id"].astype(str)
    standardized["owner_name"] = standardized["owner_name"].fillna("").astype(str)
    standardized["acreage"] = pd.to_numeric(standardized["acreage"], errors="coerce")
    standardized = standardized.dropna(subset=["parcel_id", "acreage"])
    return _sanitize_geometry(standardized)


def _load_transmission(config: AppConfig) -> gpd.GeoDataFrame:
    gdf = _read_geodataframe(config.layers.transmission.path, "transmission")
    mapping = {
        "line_id": config.layers.transmission.line_id_field,
        "voltage": config.layers.transmission.voltage_field,
    }
    standardized = _standardize_columns(gdf, mapping, "transmission")
    standardized["line_id"] = standardized["line_id"].astype(str)
    standardized["voltage"] = pd.to_numeric(standardized["voltage"], errors="coerce")
    standardized = standardized.dropna(subset=["voltage"])
    return _sanitize_geometry(standardized)


def _load_substations(config: AppConfig) -> gpd.GeoDataFrame:
    if not config.layers.substation.path:
        raise ValueError("Substation path is empty.")
    gdf = _read_geodataframe(config.layers.substation.path, "substation")
    standardized = gdf.copy()
    id_field = config.layers.substation.id_field
    if id_field and id_field in gdf.columns:
        standardized["substation_id"] = gdf[id_field]
    elif "substation_id" in gdf.columns:
        standardized["substation_id"] = gdf["substation_id"]
    else:
        standardized["substation_id"] = standardized.index.astype(str)
    standardized["substation_id"] = standardized["substation_id"].fillna("").astype(str)
    standardized["substation_id"] = standardized["substation_id"].replace("", pd.NA)
    standardized["substation_id"] = standardized["substation_id"].fillna(
        standardized.index.to_series().astype(str)
    )
    voltage_field = config.layers.substation.voltage_field
    if voltage_field and voltage_field in standardized.columns:
        standardized["substation_kv"] = pd.to_numeric(standardized[voltage_field], errors="coerce")
    elif voltage_field and voltage_field in gdf.columns:
        standardized["substation_kv"] = pd.to_numeric(gdf[voltage_field], errors="coerce")
    elif "substation_kv" in standardized.columns:
        standardized["substation_kv"] = pd.to_numeric(standardized["substation_kv"], errors="coerce")
    else:
        standardized["substation_kv"] = pd.NA

    standardized = standardized.loc[:, ~standardized.columns.duplicated(keep="first")]
    standardized = standardized[["substation_id", "substation_kv", "geometry"]].copy()
    non_point_mask = ~standardized.geometry.geom_type.isin(["Point", "MultiPoint"])
    if non_point_mask.any():
        # Use representative points for polygon/line substation geometries to keep distance logic consistent.
        standardized.loc[non_point_mask, "geometry"] = standardized.loc[
            non_point_mask, "geometry"
        ].representative_point()
    return _sanitize_geometry(standardized)


def _load_ercot_backbone(config: AppConfig) -> gpd.GeoDataFrame:
    if not config.layers.ercot_backbone.path:
        raise ValueError("ERCOT backbone path is empty.")
    gdf = _read_geodataframe(config.layers.ercot_backbone.path, "ercot_backbone")
    id_field = config.layers.ercot_backbone.id_field
    if id_field and id_field in gdf.columns:
        standardized = gdf.rename(columns={id_field: "backbone_id"})[["backbone_id", "geometry"]].copy()
        standardized["backbone_id"] = standardized["backbone_id"].fillna("").astype(str)
        standardized["backbone_id"] = standardized["backbone_id"].replace("", pd.NA)
        standardized["backbone_id"] = standardized["backbone_id"].fillna(
            standardized.index.to_series().astype(str)
        )
    else:
        standardized = gdf[["geometry"]].copy()
        standardized["backbone_id"] = standardized.index.astype(str)
    return _sanitize_geometry(standardized)


def _load_floodplain(config: AppConfig) -> gpd.GeoDataFrame:
    gdf = _read_geodataframe(config.layers.floodplain.path, "floodplain")
    zone_field = config.layers.floodplain.zone_field
    if zone_field:
        if zone_field not in gdf.columns:
            raise ValueError(
                f"Configured floodplain zone field '{zone_field}' not found in floodplain layer."
            )
        standardized = gdf.rename(columns={zone_field: "flood_zone"})[
            ["flood_zone", "geometry"]
        ].copy()
    else:
        standardized = gdf[["geometry"]].copy()
        standardized["flood_zone"] = pd.NA
    return _sanitize_geometry(standardized)


def _load_fiber(config: AppConfig) -> gpd.GeoDataFrame:
    gdf = _read_geodataframe(config.layers.fiber.path, "fiber")
    id_field = config.layers.fiber.id_field
    if id_field and id_field in gdf.columns:
        standardized = gdf.rename(columns={id_field: "fiber_id"})[["fiber_id", "geometry"]].copy()
        standardized["fiber_id"] = standardized["fiber_id"].astype(str)
    else:
        standardized = gdf[["geometry"]].copy()
        standardized["fiber_id"] = standardized.index.astype(str)
    return _sanitize_geometry(standardized)


def _load_water_districts(config: AppConfig) -> gpd.GeoDataFrame:
    gdf = _read_geodataframe(config.layers.water_districts.path, "water_districts")
    name_field = config.layers.water_districts.name_field
    if name_field and name_field in gdf.columns:
        standardized = gdf.rename(columns={name_field: "district_name"})[["district_name", "geometry"]].copy()
    else:
        standardized = gdf[["geometry"]].copy()
        standardized["district_name"] = pd.NA
    return _sanitize_geometry(standardized)


def _read_geodataframe(path: str, layer_name: str) -> gpd.GeoDataFrame:
    gdf = gpd.read_file(path)
    if gdf.empty:
        raise ValueError(f"{layer_name} layer is empty: {path}")
    if gdf.crs is None:
        raise ValueError(f"{layer_name} layer has no CRS: {path}")
    return gdf


def _standardize_columns(
    gdf: gpd.GeoDataFrame,
    mapping: dict[str, str],
    layer_name: str,
    optional: tuple[str, ...] = (),
) -> gpd.GeoDataFrame:
    missing_required = [
        source
        for normalized, source in mapping.items()
        if normalized not in optional and source not in gdf.columns
    ]
    if missing_required:
        raise ValueError(f"{layer_name} missing required columns: {missing_required}")

    rename_map = {
        source: normalized
        for normalized, source in mapping.items()
        if source in gdf.columns
    }
    keep_cols = list(rename_map.keys()) + ["geometry"]
    standardized = gdf[keep_cols].rename(columns=rename_map).copy()
    return standardized


def _sanitize_geometry(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    out = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    return out.reset_index(drop=True)


def _to_target_crs(gdf: gpd.GeoDataFrame, target_crs: str) -> gpd.GeoDataFrame:
    if gdf.crs and str(gdf.crs) == target_crs:
        return gdf
    return gdf.to_crs(target_crs)
