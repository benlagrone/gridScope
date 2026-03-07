from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry.base import BaseGeometry

from .config import AppConfig, load_config
from .enrichment.utility_capacity import write_utility_capacity_enrichment
from .filters import (
    add_nearest_distance,
    filter_parcels,
    filter_transmission_lines,
    mark_within_water_district,
    select_hundred_year_floodplain,
)
from .ingest import load_layers
from .logging_utils import setup_logging
from .mw_inference import infer_mw_banding
from .owner_classification import (
    classify_owner_series,
    normalize_owner_name,
    owner_is_corporate_series,
)
from .power_intelligence import (
    attach_substation_upgrades,
    compute_regional_pending_mw,
    derive_substation_tier,
    load_puct_transmission_projects,
)
from .substation_strength import compute_substation_strength
from .persistence import (
    compute_deltas,
    get_latest_run_timestamp,
    initialize_database,
    load_run_frame,
    persist_run,
)
from .scoring import score_parcels
from .topology import count_nearby_ehv_corridors


STATE_FIPS_TO_CODE = {
    "01": "AL",
    "02": "AK",
    "04": "AZ",
    "05": "AR",
    "06": "CA",
    "08": "CO",
    "09": "CT",
    "10": "DE",
    "11": "DC",
    "12": "FL",
    "13": "GA",
    "15": "HI",
    "16": "ID",
    "17": "IL",
    "18": "IN",
    "19": "IA",
    "20": "KS",
    "21": "KY",
    "22": "LA",
    "23": "ME",
    "24": "MD",
    "25": "MA",
    "26": "MI",
    "27": "MN",
    "28": "MS",
    "29": "MO",
    "30": "MT",
    "31": "NE",
    "32": "NV",
    "33": "NH",
    "34": "NJ",
    "35": "NM",
    "36": "NY",
    "37": "NC",
    "38": "ND",
    "39": "OH",
    "40": "OK",
    "41": "OR",
    "42": "PA",
    "44": "RI",
    "45": "SC",
    "46": "SD",
    "47": "TN",
    "48": "TX",
    "49": "UT",
    "50": "VT",
    "51": "VA",
    "53": "WA",
    "54": "WV",
    "55": "WI",
    "56": "WY",
    "60": "AS",
    "66": "GU",
    "69": "MP",
    "72": "PR",
    "78": "VI",
}


@dataclass(frozen=True)
class PipelineResult:
    run_timestamp: datetime
    processed_parcels: int
    qualifying_parcels: int
    new_opportunities: int
    dropped_opportunities: int
    ranked_output_path: str
    new_output_path: str
    dropped_output_path: str

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["run_timestamp"] = self.run_timestamp.isoformat()
        return payload


def run_pipeline(
    config_path: str,
    log_level: str = "INFO",
    state_codes_override: list[str] | None = None,
) -> PipelineResult:
    config = load_config(config_path)
    if state_codes_override:
        config = _with_state_override(config, state_codes_override)
    logger = setup_logging(log_level)
    logger.info("Starting pipeline run with config: %s", config_path)
    _validate_state_request_against_dataset(config)
    _validate_required_layer_paths(config)
    if config.state_filter.enabled:
        logger.info(
            "State filter enabled for states: %s",
            ", ".join(config.state_filter.state_codes),
        )
    return run_pipeline_with_config(config, logger)


def run_pipeline_with_config(config: AppConfig, logger: Any) -> PipelineResult:
    layers = load_layers(config, logger)
    layers = _apply_state_filter(config, layers, logger)
    parcels_raw = layers["parcels"]
    if parcels_raw is None:
        raise ValueError("Parcel layer is required.")
    parcels_raw = _ensure_owner_columns(parcels_raw, config, frame_label="Raw parcels")

    water_layer = _filter_water_layer_for_utility(config, layers["water"], logger)
    floodplain_100 = select_hundred_year_floodplain(
        layers["floodplain"],
        config.layers.floodplain,
        logger,
    )

    parcels_filtered = filter_parcels(parcels_raw, floodplain_100, config.thresholds)
    parcels_filtered = _ensure_owner_columns(parcels_filtered, config, frame_label="Filtered parcels")
    logger.info(
        "Parcels after acreage/zoning/floodplain/contiguity filters: %d of %d",
        len(parcels_filtered),
        len(parcels_raw),
    )
    parcels_filtered = _exclude_owner_types(parcels_filtered, config, logger)

    transmission_filtered = filter_transmission_lines(
        layers["transmission"],
        config.thresholds.min_voltage_kv,
    )
    logger.info(
        "Transmission lines after voltage filter >= %skV: %d of %d",
        config.thresholds.min_voltage_kv,
        len(transmission_filtered),
        len(layers["transmission"]),
    )

    centroids = _parcel_centroids(parcels_filtered)
    # Nearest joins use spatial index-backed lookups in GeoPandas.
    distance_tx = add_nearest_distance(
        centroids,
        transmission_filtered,
        distance_col="distance_transmission_m",
        target_id_col="line_id",
        target_value_cols=["voltage"],
    )
    distance_fiber = add_nearest_distance(
        centroids,
        layers["fiber"],
        distance_col="distance_fiber_m",
        target_id_col="fiber_id",
    )
    distance_substation = add_nearest_distance(
        centroids,
        layers["substation"],
        distance_col="distance_substation_m",
        target_id_col="substation_id",
        target_value_cols=["substation_kv"],
    )
    distance_backbone = add_nearest_distance(
        centroids,
        layers["ercot_backbone"],
        distance_col="distance_backbone_m",
        target_id_col="backbone_id",
    )
    substation_density = _count_substations_within_radius(
        centroids=centroids,
        substations=layers["substation"],
        radius_m=config.thresholds.substation_density_radius_m,
    )
    topology_counts = count_nearby_ehv_corridors(
        centroids=centroids,
        transmission=layers["transmission"],
        radius_m=config.thresholds.topology_radius_m,
        ehv_voltage_kv=config.thresholds.ehv_voltage_kv,
        line_id_col="line_id",
        voltage_col="voltage",
    )
    regional_pending = compute_regional_pending_mw(
        centroids=centroids,
        queue_csv_path=config.data_sources.ercot_large_load_queue,
        projected_crs=config.thresholds.projected_crs,
        radius_m=config.thresholds.regional_pending_radius_m,
        logger=logger,
    )

    water_flags = parcels_filtered[["parcel_id"]].copy()
    water_flags["within_water_district"] = mark_within_water_district(
        parcels_filtered[["parcel_id", "geometry"]],
        water_layer,
    ).values

    features = parcels_filtered.merge(
        distance_tx[
            [
                "parcel_id",
                "distance_transmission_m",
                "line_id",
                "voltage",
            ]
        ],
        on="parcel_id",
        how="left",
    )
    features = features.merge(
        distance_fiber[["parcel_id", "distance_fiber_m"]],
        on="parcel_id",
        how="left",
    )
    features = features.merge(
        distance_substation[
            [
                "parcel_id",
                "distance_substation_m",
                "substation_id",
                "substation_kv",
            ]
        ],
        on="parcel_id",
        how="left",
    )
    features = features.merge(
        distance_backbone[
            [
                "parcel_id",
                "distance_backbone_m",
            ]
        ],
        on="parcel_id",
        how="left",
    )
    features = features.merge(
        substation_density[["parcel_id", "substation_density_count"]],
        on="parcel_id",
        how="left",
    )
    features = features.merge(
        topology_counts[["parcel_id", "nearby_ehv_corridor_count"]],
        on="parcel_id",
        how="left",
    )
    features = features.merge(
        regional_pending[["parcel_id", "regional_pending_mw"]],
        on="parcel_id",
        how="left",
    )
    features = features.merge(water_flags, on="parcel_id", how="left")

    features["distance_transmission_m"] = features["distance_transmission_m"].fillna(np.inf)
    features["distance_fiber_m"] = features["distance_fiber_m"].fillna(np.inf)
    features["distance_substation_m"] = features["distance_substation_m"].fillna(np.inf)
    features["dist_to_substation_m"] = features["distance_substation_m"]
    features["distance_backbone_m"] = features["distance_backbone_m"].fillna(np.inf)
    features["dist_to_backbone_m"] = features["distance_backbone_m"]
    features["substation_density_count"] = (
        pd.to_numeric(features["substation_density_count"], errors="coerce").fillna(0).astype(int)
    )
    features["nearby_ehv_corridor_count"] = (
        pd.to_numeric(features["nearby_ehv_corridor_count"], errors="coerce").fillna(0).astype(int)
    )
    features["regional_pending_mw"] = pd.to_numeric(
        features["regional_pending_mw"], errors="coerce"
    ).fillna(0.0)
    features["nearest_transmission_id"] = features["line_id"].fillna("").astype(str).replace("", pd.NA)
    features["nearest_transmission_kv"] = pd.to_numeric(features["voltage"], errors="coerce")
    features["nearest_substation_id"] = features["substation_id"].fillna("").astype(str).replace("", pd.NA)
    features["nearest_substation_kv"] = pd.to_numeric(
        features["substation_kv"],
        errors="coerce",
    )
    features["substation_tier"] = derive_substation_tier(
        features["nearest_substation_kv"].combine_first(features["nearest_transmission_kv"])
    )
    has_substation_proxy = np.isfinite(features["distance_substation_m"])
    features["distance_power_m"] = np.where(
        has_substation_proxy,
        features["distance_substation_m"],
        features["distance_transmission_m"],
    )
    features["power_basis"] = np.where(
        has_substation_proxy,
        "Substation proxy (GIS)",
        "Power proxy (GIS)",
    )
    features = features.drop(columns=["substation_id", "substation_kv", "line_id", "voltage"], errors="ignore")
    features["within_water_district"] = features["within_water_district"].fillna(False).astype(bool)
    puct_projects = load_puct_transmission_projects(
        puct_projects_csv_path=config.data_sources.puct_transmission_projects,
        logger=logger,
    )
    features = attach_substation_upgrades(features=features, substation_projects=puct_projects)
    features["substation_upgrade_mva"] = pd.to_numeric(
        features.get("substation_upgrade_mva"),
        errors="coerce",
    )
    features["substation_upgrade_year"] = pd.to_numeric(
        features.get("substation_upgrade_year"),
        errors="coerce",
    )

    features = features.loc[
        features["distance_power_m"] <= config.thresholds.max_transmission_distance_m
    ].copy()
    logger.info(
        "Parcels after power distance filter (substation preferred) <= %.2fm: %d",
        config.thresholds.max_transmission_distance_m,
        len(features),
    )

    scored = score_parcels(
        features.drop(columns=["geometry"], errors="ignore"),
        config.scoring,
        max_power_distance_m=config.thresholds.max_transmission_distance_m,
        max_fiber_distance_m=config.thresholds.max_fiber_distance_m,
        power_distance_col="distance_power_m",
    )
    scored = compute_substation_strength(
        scored,
        scoring=config.scoring,
        current_year=datetime.now(timezone.utc).year,
    )
    scored = infer_mw_banding(scored)
    scored = _ensure_owner_columns(scored, config, frame_label="Scored frame")
    ranked = scored.sort_values("score", ascending=False).reset_index(drop=True)

    run_timestamp = datetime.now(timezone.utc)
    ranked["run_timestamp"] = run_timestamp

    engine, tables = initialize_database(
        config.database.url,
        parcels_table_name=config.database.parcels_table_name,
        runs_table_name=config.database.runs_table_name,
    )
    previous_timestamp = get_latest_run_timestamp(engine, tables)
    previous_scored = load_run_frame(engine, tables, previous_timestamp)

    # Persist current snapshot, then compute run-over-run delta outputs.
    persist_run(engine, tables, ranked, run_timestamp)
    new_df, dropped_df = compute_deltas(ranked, previous_scored)

    paths = _write_outputs(config, ranked, new_df, dropped_df)
    enrichment_path = _write_capacity_enrichment(config, paths["ranked"], logger)
    if enrichment_path:
        logger.info("Utility capacity enrichment output: %s", enrichment_path)
    logger.info(
        "Pipeline complete | qualified=%d | new=%d | dropped=%d",
        len(ranked),
        len(new_df),
        len(dropped_df),
    )

    return PipelineResult(
        run_timestamp=run_timestamp,
        processed_parcels=int(len(parcels_raw)),
        qualifying_parcels=int(len(ranked)),
        new_opportunities=int(len(new_df)),
        dropped_opportunities=int(len(dropped_df)),
        ranked_output_path=paths["ranked"],
        new_output_path=paths["new"],
        dropped_output_path=paths["dropped"],
    )


def _with_state_override(config: AppConfig, state_codes: list[str]) -> AppConfig:
    normalized_codes = sorted({code.strip().upper() for code in state_codes if code.strip()})
    if not normalized_codes:
        return config

    if not config.state_filter.boundaries_path and not config.state_filter.dataset_state_code:
        raise ValueError(
            "CLI --state override requires state_filter.boundaries_path or "
            "state_filter.dataset_state_code in the config."
        )

    state_filter = replace(
        config.state_filter,
        enabled=True,
        state_codes=normalized_codes,
    )
    return replace(config, state_filter=state_filter)


def _validate_state_request_against_dataset(config: AppConfig) -> None:
    state_filter = config.state_filter
    if not state_filter.enabled:
        return

    selected_codes = sorted(
        {
            code.strip().upper()
            for code in state_filter.state_codes
            if isinstance(code, str) and code.strip()
        }
    )
    if not selected_codes:
        return

    dataset_code_raw = state_filter.dataset_state_code
    dataset_code = dataset_code_raw.strip().upper() if dataset_code_raw else ""

    inferred_codes, inferred_evidence = _infer_state_codes_from_layer_paths(config)
    boundaries_path = state_filter.boundaries_path
    has_boundaries_layer = bool(boundaries_path and Path(boundaries_path).exists())

    if dataset_code and not has_boundaries_layer and not inferred_codes:
        raise ValueError(
            "Cannot verify dataset state in fallback mode. "
            "Provide a valid state_filter.boundaries_path or use source filenames that include "
            "a recognizable TIGER state/county token (for example tl_2024_48***_*.shp)."
        )

    if dataset_code and inferred_codes and dataset_code not in inferred_codes:
        raise ValueError(
            "Config state does not match detected state hints in layer filenames. "
            f"state_filter.dataset_state_code={dataset_code}, "
            f"detected={inferred_codes}. "
            f"Hints: {', '.join(inferred_evidence)}"
        )

    if dataset_code and dataset_code not in selected_codes:
        raise ValueError(
            "Requested states do not match this dataset. "
            f"state_filter.dataset_state_code={dataset_code}, "
            f"requested={selected_codes}. "
            "Use matching --state values or a multi-state dataset with a valid "
            "state_filter.boundaries_path."
        )

    if not dataset_code and inferred_codes and not set(selected_codes).intersection(inferred_codes):
        raise ValueError(
            "Requested states do not match detected state hints in layer filenames. "
            f"requested={selected_codes}, detected={inferred_codes}. "
            f"Hints: {', '.join(inferred_evidence)}"
        )


def _validate_required_layer_paths(config: AppConfig) -> None:
    required_paths: list[tuple[str, str]] = [
        ("layers.parcels.path", config.layers.parcels.path),
        ("layers.transmission.path", config.layers.transmission.path),
        ("layers.floodplain.path", config.layers.floodplain.path),
        ("layers.fiber.path", config.layers.fiber.path),
        ("layers.water_districts.path", config.layers.water_districts.path),
    ]

    if (
        config.state_filter.enabled
        and config.state_filter.boundaries_path
        and not config.state_filter.dataset_state_code
    ):
        required_paths.append(("state_filter.boundaries_path", config.state_filter.boundaries_path))

    missing: list[str] = []
    for label, raw_path in required_paths:
        if "://" in raw_path:
            continue
        if not Path(raw_path).exists():
            missing.append(f"{label}: {raw_path}")

    if missing:
        formatted = "\n".join(f"- {item}" for item in missing)
        raise FileNotFoundError(
            "Missing required input files in the active config:\n"
            f"{formatted}\n"
            "Add these files or update your config paths."
        )


def _infer_state_codes_from_layer_paths(config: AppConfig) -> tuple[list[str], list[str]]:
    paths = [
        config.layers.parcels.path,
        config.layers.transmission.path,
        config.layers.floodplain.path,
        config.layers.fiber.path,
        config.layers.water_districts.path,
    ]
    if config.layers.substation.path:
        paths.append(config.layers.substation.path)
    if config.layers.ercot_backbone.path:
        paths.append(config.layers.ercot_backbone.path)
    if config.data_sources.ercot_large_load_queue:
        paths.append(config.data_sources.ercot_large_load_queue)
    if config.data_sources.puct_transmission_projects:
        paths.append(config.data_sources.puct_transmission_projects)
    if config.data_sources.utility_feasibility_requests:
        paths.append(config.data_sources.utility_feasibility_requests)
    if config.state_filter.boundaries_path:
        paths.append(config.state_filter.boundaries_path)

    inferred_codes: set[str] = set()
    evidence: list[str] = []
    county_pattern = re.compile(r"tl_\d{4}_(\d{2})\d{3}_[^/\\]+", flags=re.IGNORECASE)
    state_pattern = re.compile(r"tl_\d{4}_(\d{2})_[^/\\]+", flags=re.IGNORECASE)

    for raw_path in paths:
        filename = Path(raw_path).name
        match = county_pattern.search(filename) or state_pattern.search(filename)
        if not match:
            continue
        fips = match.group(1)
        code = STATE_FIPS_TO_CODE.get(fips)
        if not code:
            continue
        inferred_codes.add(code)
        evidence.append(f"{filename}->{code}")

    return sorted(inferred_codes), evidence


def _apply_state_filter(
    config: AppConfig,
    layers: dict[str, gpd.GeoDataFrame | None],
    logger: Any,
) -> dict[str, gpd.GeoDataFrame | None]:
    state_filter = config.state_filter
    if not state_filter.enabled:
        return layers

    selected_codes = sorted(
        {
            code.strip().upper()
            for code in state_filter.state_codes
            if isinstance(code, str) and code.strip()
        }
    )
    if not selected_codes:
        raise ValueError("state_filter.enabled=true requires at least one state code.")

    boundaries_path = state_filter.boundaries_path
    if not boundaries_path:
        if state_filter.dataset_state_code:
            return _apply_dataset_state_code_filter(
                layers=layers,
                selected_codes=selected_codes,
                dataset_state_code=state_filter.dataset_state_code,
                logger=logger,
            )
        raise ValueError(
            "state_filter.enabled=true requires state_filter.boundaries_path or "
            "state_filter.dataset_state_code."
        )

    boundaries_file = Path(boundaries_path)
    if not boundaries_file.exists():
        if state_filter.dataset_state_code:
            logger.warning(
                "State boundaries file not found at '%s'; falling back to "
                "state_filter.dataset_state_code='%s'.",
                boundaries_path,
                state_filter.dataset_state_code,
            )
            return _apply_dataset_state_code_filter(
                layers=layers,
                selected_codes=selected_codes,
                dataset_state_code=state_filter.dataset_state_code,
                logger=logger,
            )
        raise FileNotFoundError(
            "State boundaries file not found. Set state_filter.boundaries_path to an existing "
            f"layer or set state_filter.dataset_state_code. Missing path: {boundaries_path}"
        )

    state_boundaries = gpd.read_file(boundaries_path)
    if state_boundaries.empty:
        raise ValueError(f"State boundaries layer is empty: {boundaries_path}")
    if state_boundaries.crs is None:
        raise ValueError(f"State boundaries layer has no CRS: {boundaries_path}")
    if state_filter.state_code_field not in state_boundaries.columns:
        raise ValueError(
            f"state_filter.state_code_field '{state_filter.state_code_field}' was not found in "
            f"state boundaries columns: {list(state_boundaries.columns)}"
        )

    boundary_codes = (
        state_boundaries[state_filter.state_code_field]
        .fillna("")
        .astype(str)
        .str.strip()
        .str.upper()
    )
    selected_states = state_boundaries.loc[boundary_codes.isin(selected_codes), ["geometry"]].copy()
    if selected_states.empty:
        raise ValueError(
            "No state boundary polygons matched state_filter.state_codes: "
            f"{selected_codes}"
        )

    if str(selected_states.crs) != config.thresholds.projected_crs:
        selected_states = selected_states.to_crs(config.thresholds.projected_crs)

    selected_states = selected_states.loc[
        selected_states.geometry.notna() & ~selected_states.geometry.is_empty
    ].copy()
    if selected_states.empty:
        raise ValueError("Selected state boundaries have no valid geometries after filtering.")

    state_geometry = selected_states.geometry.unary_union
    filtered_layers: dict[str, gpd.GeoDataFrame | None] = {}
    for layer_name, gdf in layers.items():
        if gdf is None:
            filtered_layers[layer_name] = None
            continue

        before_count = len(gdf)
        filtered = _subset_layer_to_geometry(gdf, state_geometry)
        logger.info(
            "State filter layer '%s': %d -> %d features",
            layer_name,
            before_count,
            len(filtered),
        )
        filtered_layers[layer_name] = filtered

    return filtered_layers


def _apply_dataset_state_code_filter(
    layers: dict[str, gpd.GeoDataFrame | None],
    selected_codes: list[str],
    dataset_state_code: str,
    logger: Any,
) -> dict[str, gpd.GeoDataFrame | None]:
    normalized_dataset_code = dataset_state_code.strip().upper()
    if not normalized_dataset_code:
        raise ValueError("state_filter.dataset_state_code cannot be blank when state filtering is enabled.")

    if normalized_dataset_code in selected_codes:
        logger.info(
            "State filter fallback matched dataset state '%s'; no geometry clipping required.",
            normalized_dataset_code,
        )
        return layers

    raise ValueError(
        "Requested states do not match this dataset. "
        f"state_filter.dataset_state_code={normalized_dataset_code}, "
        f"requested={selected_codes}. "
        "Use matching --state values or a multi-state dataset with a valid "
        "state_filter.boundaries_path."
    )


def _subset_layer_to_geometry(
    gdf: gpd.GeoDataFrame,
    mask_geometry: BaseGeometry,
) -> gpd.GeoDataFrame:
    if gdf.empty:
        return gdf.copy()

    try:
        candidate_idx = gdf.sindex.query(mask_geometry, predicate="intersects")
        if len(candidate_idx) == 0:
            return gdf.iloc[0:0].copy()
        subset = gdf.iloc[np.unique(candidate_idx)].copy()
    except Exception:  # noqa: BLE001
        subset = gdf.loc[gdf.geometry.intersects(mask_geometry)].copy()

    return subset.reset_index(drop=True)


def _parcel_centroids(parcels: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    centroids = gpd.GeoDataFrame(
        parcels[["parcel_id"]].copy(),
        geometry=parcels.geometry.centroid,
        crs=parcels.crs,
    )
    return centroids


def _count_substations_within_radius(
    centroids: gpd.GeoDataFrame,
    substations: gpd.GeoDataFrame | None,
    radius_m: float,
) -> pd.DataFrame:
    counts = centroids[["parcel_id"]].copy()
    counts["substation_density_count"] = 0
    if substations is None or substations.empty or centroids.empty:
        return counts

    buffers = centroids[["parcel_id", "geometry"]].copy()
    buffers["geometry"] = buffers.geometry.buffer(float(radius_m))
    buffers = buffers.loc[buffers.geometry.notna() & ~buffers.geometry.is_empty].copy()
    if buffers.empty:
        return counts

    try:
        hits = gpd.sjoin(
            substations[["geometry"]],
            buffers[["parcel_id", "geometry"]],
            how="inner",
            predicate="within",
        )
    except Exception:  # noqa: BLE001
        return counts

    if hits.empty:
        return counts

    grouped = (
        hits.groupby("parcel_id", as_index=False)
        .size()
        .rename(columns={"size": "substation_density_count"})
    )
    out = counts.merge(grouped, on="parcel_id", how="left", suffixes=("", "_new"))
    out["substation_density_count"] = (
        pd.to_numeric(out["substation_density_count_new"], errors="coerce")
        .fillna(pd.to_numeric(out["substation_density_count"], errors="coerce").fillna(0))
        .fillna(0)
        .astype(int)
    )
    return out[["parcel_id", "substation_density_count"]]


def _filter_water_layer_for_utility(
    config: AppConfig,
    water: gpd.GeoDataFrame,
    logger: Any,
) -> gpd.GeoDataFrame:
    utility_name = config.utility_territory_name
    if not utility_name:
        return water

    if "district_name" not in water.columns:
        logger.warning(
            "utility_territory_name was provided but water district name field is unavailable; using all districts."
        )
        return water

    mask = water["district_name"].fillna("").astype(str).str.contains(
        re.escape(utility_name),
        case=False,
        regex=True,
    )
    subset = water.loc[mask].copy()
    if subset.empty:
        logger.warning(
            "No water districts matched utility_territory_name '%s'; using all districts.",
            utility_name,
        )
        return water

    logger.info(
        "Filtered water districts for utility territory '%s': %d of %d features.",
        utility_name,
        len(subset),
        len(water),
    )
    return subset


def _write_outputs(
    config: AppConfig,
    ranked: pd.DataFrame,
    new_df: pd.DataFrame,
    dropped_df: pd.DataFrame,
) -> dict[str, str]:
    output_dir = Path(config.output.directory)
    output_dir.mkdir(parents=True, exist_ok=True)

    ranked_path = output_dir / config.output.ranked_filename
    new_path = output_dir / config.output.new_filename
    dropped_path = output_dir / config.output.dropped_filename

    ranked_output = _ensure_owner_columns(ranked, config, frame_label="Ranked output")
    new_output = _ensure_owner_columns(new_df, config, frame_label="New output")
    dropped_output = _ensure_owner_columns(dropped_df, config, frame_label="Dropped output")

    ranked_output.sort_values("score", ascending=False).to_csv(ranked_path, index=False)
    new_output.sort_values("score", ascending=False).to_csv(new_path, index=False)
    dropped_output.sort_values("score", ascending=False).to_csv(dropped_path, index=False)

    return {
        "ranked": str(ranked_path),
        "new": str(new_path),
        "dropped": str(dropped_path),
    }


def _write_capacity_enrichment(
    config: AppConfig,
    ranked_csv_path: str,
    logger: Any,
) -> str | None:
    output_dir = Path(config.output.directory)
    ranked_stem = Path(config.output.ranked_filename).stem
    enrichment_path = output_dir / f"utility_capacity_enrichment_{ranked_stem}.csv"
    default_enrichment_path = output_dir / "utility_capacity_enrichment.csv"
    manual_overrides_path = Path(config.layers.parcels.path).resolve().parent / "manual_capacity_overrides.csv"
    utility_studies_path = Path(config.layers.parcels.path).resolve().parent / "utility_capacity_studies.csv"
    default_feasibility_path = Path(config.layers.parcels.path).resolve().parent / "utility_feasibility_requests.csv"
    feasibility_requests_path = (
        Path(config.data_sources.utility_feasibility_requests)
        if config.data_sources.utility_feasibility_requests
        else default_feasibility_path
    )
    try:
        output_paths = [enrichment_path]
        if default_enrichment_path != enrichment_path:
            output_paths.append(default_enrichment_path)
        for output_path in output_paths:
            write_utility_capacity_enrichment(
                ranked_csv_path=ranked_csv_path,
                output_csv_path=output_path,
                utility_name=config.utility_territory_name,
                utility_studies_path=utility_studies_path if utility_studies_path.exists() else None,
                manual_overrides_path=manual_overrides_path if manual_overrides_path.exists() else None,
                feasibility_requests_path=(
                    feasibility_requests_path if feasibility_requests_path.exists() else None
                ),
                target_capacity_mw=25.0,
            )
        return str(enrichment_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Unable to generate utility capacity enrichment CSV: %s", exc)
        return None


def _exclude_owner_types(
    df: pd.DataFrame,
    config: AppConfig,
    logger: Any,
) -> pd.DataFrame:
    excluded_owner_types = [
        str(value).strip().upper()
        for value in config.filters.exclude_owner_types
        if str(value).strip()
    ]
    if not excluded_owner_types:
        return df
    if "owner_type" not in df.columns:
        logger.warning("owner_type column missing; owner exclusion filter skipped.")
        return df

    before_count = len(df)
    filtered = df.loc[
        ~df["owner_type"].fillna("").astype(str).str.upper().isin(excluded_owner_types)
    ].copy()
    removed_count = before_count - len(filtered)
    logger.info(
        "Parcels after owner-type exclusions (%s): %d of %d (removed %d)",
        ", ".join(excluded_owner_types),
        len(filtered),
        before_count,
        removed_count,
    )
    return filtered


def _ensure_owner_columns(
    df: pd.DataFrame,
    config: AppConfig,
    *,
    frame_label: str,
) -> pd.DataFrame:
    parcel_field = str(config.layers.parcels.parcel_id_field or "").strip()
    parcel_candidates = ["parcel_id"]
    if parcel_field:
        parcel_candidates.append(parcel_field)
    parcel_candidates.extend(["PARCEL_ID", "Parcel_ID", "parcelid", "Prop_ID", "HCAD_NUM"])
    parcel_candidates = list(dict.fromkeys(parcel_candidates))

    owner_field = str(config.layers.parcels.owner_name_field or "").strip()
    owner_candidates = ["owner_name"]
    if owner_field:
        owner_candidates.append(owner_field)
    owner_candidates.extend(["OWNER_NAME", "owner"])
    owner_candidates = list(dict.fromkeys(owner_candidates))

    parcel_available = [candidate for candidate in parcel_candidates if candidate in df.columns]
    owner_available = [candidate for candidate in owner_candidates if candidate in df.columns]
    if not parcel_available:
        raise RuntimeError(
            f"{frame_label} missing parcel field. Expected one of: {parcel_candidates}"
        )
    if not owner_available:
        raise RuntimeError(
            f"{frame_label} missing owner field. Expected one of: {owner_candidates}"
        )

    out = df.copy()
    parcel_values = pd.Series(pd.NA, index=out.index, dtype="string")
    for parcel_col in parcel_available:
        candidate = (
            out[parcel_col]
            .fillna("")
            .astype(str)
            .str.strip()
            .replace("", pd.NA)
            .astype("string")
        )
        parcel_values = parcel_values.combine_first(candidate)
    parcel_values = parcel_values.fillna("").astype(str)
    out["parcel_id"] = parcel_values
    if parcel_field and parcel_field != "parcel_id":
        out[parcel_field] = parcel_values

    owner_values = pd.Series(pd.NA, index=out.index, dtype="string")
    for owner_col in owner_available:
        candidate = (
            out[owner_col]
            .fillna("")
            .astype(str)
            .str.strip()
            .replace("", pd.NA)
            .astype("string")
        )
        owner_values = owner_values.combine_first(candidate)
    owner_values = owner_values.fillna("").astype(str)
    out["owner_name"] = owner_values
    if owner_field and owner_field != "owner_name":
        out[owner_field] = owner_values
    if owner_field.upper() == "OWNER_NAME" or "OWNER_NAME" in out.columns:
        out["OWNER_NAME"] = owner_values

    inferred_mw = (
        out.get("inferred_mw_band", pd.Series("", index=out.index))
        .fillna("")
        .astype(str)
        .str.strip()
        .str.upper()
    )
    existing_mw = (
        out.get("mw_likelihood", pd.Series(pd.NA, index=out.index))
        .replace("", pd.NA)
        .astype("string")
    )
    out["mw_likelihood"] = (
        existing_mw.combine_first(inferred_mw.astype("string"))
        .fillna("")
        .astype(str)
        .str.strip()
        .str.upper()
    )
    existing_area = pd.to_numeric(
        out.get("GIS_AREA", pd.Series(np.nan, index=out.index)),
        errors="coerce",
    )
    acreage_area = pd.to_numeric(
        out.get("acreage", pd.Series(np.nan, index=out.index)),
        errors="coerce",
    )
    out["GIS_AREA"] = existing_area.combine_first(acreage_area)

    out["owner_normalized"] = owner_values.map(normalize_owner_name)
    out["owner_type"] = classify_owner_series(owner_values)
    out["owner_is_corporate"] = owner_is_corporate_series(out["owner_normalized"])

    if owner_field and owner_field not in out.columns:
        raise RuntimeError(
            f"{frame_label} missing configured owner field '{owner_field}' after normalization."
        )
    if parcel_field and parcel_field not in out.columns:
        raise RuntimeError(
            f"{frame_label} missing configured parcel field '{parcel_field}' after normalization."
        )
    if "parcel_id" not in out.columns:
        raise RuntimeError(f"{frame_label} missing canonical parcel_id column.")
    if "owner_name" not in out.columns:
        raise RuntimeError(f"{frame_label} missing canonical owner_name column.")
    return out
