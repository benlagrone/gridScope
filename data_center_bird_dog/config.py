from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .owner_classification import (
    DEFAULT_EXCLUDED_OWNER_TYPES,
    OWNER_TYPES,
    normalize_owner_type,
)


@dataclass(frozen=True)
class ParcelLayerConfig:
    path: str
    parcel_id_field: str = "parcel_id"
    owner_name_field: str = "owner_name"
    acreage_field: str = "acreage"
    zoning_field: str | None = "zoning"


@dataclass(frozen=True)
class TransmissionLayerConfig:
    path: str
    voltage_field: str = "voltage"
    line_id_field: str = "line_id"


@dataclass(frozen=True)
class SubstationLayerConfig:
    path: str | None = None
    id_field: str | None = None
    voltage_field: str | None = None


@dataclass(frozen=True)
class ErcotBackboneLayerConfig:
    path: str | None = None
    id_field: str | None = None


@dataclass(frozen=True)
class FloodplainLayerConfig:
    path: str
    zone_field: str | None = None
    hundred_year_values: list[str] = field(
        default_factory=lambda: ["A", "AE", "AH", "AO", "A99", "V", "VE"]
    )
    hundred_year_contains: list[str] = field(
        default_factory=lambda: [
            "1 PCT ANNUAL CHANCE",
            "100 YEAR",
            "100-YEAR",
        ]
    )


@dataclass(frozen=True)
class FiberLayerConfig:
    path: str
    id_field: str | None = None


@dataclass(frozen=True)
class WaterDistrictLayerConfig:
    path: str
    name_field: str | None = None


@dataclass(frozen=True)
class LayersConfig:
    parcels: ParcelLayerConfig
    transmission: TransmissionLayerConfig
    substation: SubstationLayerConfig
    ercot_backbone: ErcotBackboneLayerConfig
    floodplain: FloodplainLayerConfig
    fiber: FiberLayerConfig
    water_districts: WaterDistrictLayerConfig


@dataclass(frozen=True)
class DataSourcesConfig:
    ercot_large_load_queue: str | None = None
    puct_transmission_projects: str | None = None
    utility_feasibility_requests: str | None = None


@dataclass(frozen=True)
class ThresholdConfig:
    projected_crs: str = "EPSG:3857"
    min_acreage: float = 10.0
    max_acreage: float = 40.0
    min_voltage_kv: float = 138.0
    max_transmission_distance_m: float = 3218.0
    max_fiber_distance_m: float = 3218.0
    substation_density_radius_m: float = 2000.0
    regional_pending_radius_m: float = 50000.0
    topology_radius_m: float = 1000.0
    ehv_voltage_kv: float = 345.0
    max_floodplain_overlap_pct: float = 10.0
    multipolygon_contiguous_ratio: float = 0.7
    accepted_zoning_keywords: list[str] = field(
        default_factory=lambda: ["industrial", "unrestricted"]
    )


@dataclass(frozen=True)
class ScoringConfig:
    power_near_m: float = 500.0
    power_mid_m: float = 1600.0
    power_near_points: int = 40
    power_mid_points: int = 30
    power_far_points: int = 15

    fiber_near_m: float = 500.0
    fiber_mid_m: float = 1600.0
    fiber_near_points: int = 30
    fiber_mid_points: int = 20
    fiber_far_points: int = 10

    acreage_ideal_min: float = 15.0
    acreage_ideal_max: float = 30.0
    acreage_edge_points: int = 8
    acreage_ideal_points: int = 15

    water_inside_points: int = 10

    floodplain_zero_points: int = 5
    floodplain_partial_points: int = 2
    high_voltage_bonus_points: int = 10
    low_voltage_penalty_points: int = -15
    substation_density_mid_count: int = 3
    substation_density_high_count: int = 5
    substation_density_mid_points: int = 5
    substation_density_high_points: int = 10
    backbone_near_m: float = 2000.0
    backbone_bonus_points: int = 8
    congestion_penalty_mid_mw: float = 300.0
    congestion_penalty_high_mw: float = 800.0
    congestion_penalty_mid_points: int = -5
    congestion_penalty_high_points: int = -10
    upgrade_near_years: int = 3
    upgrade_year_bonus_points: int = 5
    upgrade_mva_threshold: float = 200.0
    upgrade_mva_bonus_points: int = 5
    ehv_tier_points: int = 8
    hv_tier_points: int = 3
    distribution_tier_points: int = -20


@dataclass(frozen=True)
class DatabaseConfig:
    url: str = "sqlite:///site_scoring.db"
    parcels_table_name: str = "parcels_scored"
    runs_table_name: str = "pipeline_runs"


@dataclass(frozen=True)
class OutputConfig:
    directory: str = "outputs"
    ranked_filename: str = "ranked_parcels.csv"
    new_filename: str = "new_opportunities.csv"
    dropped_filename: str = "dropped_opportunities.csv"


@dataclass(frozen=True)
class ScheduleConfig:
    enabled: bool = False
    cron: str = "0 6 * * *"
    timezone: str = "UTC"


@dataclass(frozen=True)
class StateFilterConfig:
    enabled: bool = False
    state_codes: list[str] = field(default_factory=list)
    boundaries_path: str | None = None
    state_code_field: str = "STUSPS"
    dataset_state_code: str | None = None


@dataclass(frozen=True)
class FiltersConfig:
    exclude_owner_types: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED_OWNER_TYPES))


@dataclass(frozen=True)
class AppConfig:
    utility_territory_name: str | None
    layers: LayersConfig
    data_sources: DataSourcesConfig
    thresholds: ThresholdConfig
    scoring: ScoringConfig
    database: DatabaseConfig
    output: OutputConfig
    schedule: ScheduleConfig
    state_filter: StateFilterConfig
    filters: FiltersConfig


def load_config(path: str) -> AppConfig:
    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with config_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    base_dir = config_path.parent
    layers_raw = raw.get("layers", {})
    if not layers_raw:
        raise ValueError("Config must include a top-level 'layers' section.")

    parcels_raw = _require_section(layers_raw, "parcels")
    transmission_raw = _require_section(layers_raw, "transmission")
    floodplain_raw = _require_section(layers_raw, "floodplain")
    fiber_raw = _require_section(layers_raw, "fiber")
    water_raw = _require_section(layers_raw, "water_districts")

    parcels = ParcelLayerConfig(
        path=_resolve_path(base_dir, _require_key(parcels_raw, "path", "layers.parcels.path")),
        parcel_id_field=parcels_raw.get("parcel_id_field", "parcel_id"),
        owner_name_field=parcels_raw.get("owner_name_field", "owner_name"),
        acreage_field=parcels_raw.get("acreage_field", "acreage"),
        zoning_field=parcels_raw.get("zoning_field", "zoning"),
    )

    transmission = TransmissionLayerConfig(
        path=_resolve_path(
            base_dir, _require_key(transmission_raw, "path", "layers.transmission.path")
        ),
        voltage_field=transmission_raw.get("voltage_field", "voltage"),
        line_id_field=transmission_raw.get("line_id_field", "line_id"),
    )

    substation_raw = layers_raw.get("substation", {})
    substation_path = substation_raw.get("path")
    substation = SubstationLayerConfig(
        path=_resolve_path(base_dir, substation_path) if substation_path else None,
        id_field=substation_raw.get("id_field"),
        voltage_field=substation_raw.get("voltage_field"),
    )

    ercot_backbone_raw = layers_raw.get("ercot_backbone", {})
    ercot_backbone_path = ercot_backbone_raw.get("path")
    ercot_backbone = ErcotBackboneLayerConfig(
        path=_resolve_path(base_dir, ercot_backbone_path) if ercot_backbone_path else None,
        id_field=ercot_backbone_raw.get("id_field"),
    )

    floodplain = FloodplainLayerConfig(
        path=_resolve_path(
            base_dir, _require_key(floodplain_raw, "path", "layers.floodplain.path")
        ),
        zone_field=floodplain_raw.get("zone_field"),
        hundred_year_values=floodplain_raw.get(
            "hundred_year_values", ["A", "AE", "AH", "AO", "A99", "V", "VE"]
        ),
        hundred_year_contains=floodplain_raw.get(
            "hundred_year_contains",
            ["1 PCT ANNUAL CHANCE", "100 YEAR", "100-YEAR"],
        ),
    )

    fiber = FiberLayerConfig(
        path=_resolve_path(base_dir, _require_key(fiber_raw, "path", "layers.fiber.path")),
        id_field=fiber_raw.get("id_field"),
    )

    water = WaterDistrictLayerConfig(
        path=_resolve_path(base_dir, _require_key(water_raw, "path", "layers.water_districts.path")),
        name_field=water_raw.get("name_field"),
    )

    data_sources_raw = raw.get("data_sources", {})
    ercot_large_load_queue_path = data_sources_raw.get("ercot_large_load_queue")
    puct_transmission_projects_path = data_sources_raw.get("puct_transmission_projects")
    utility_feasibility_requests_path = data_sources_raw.get("utility_feasibility_requests")
    data_sources = DataSourcesConfig(
        ercot_large_load_queue=(
            _resolve_path(base_dir, ercot_large_load_queue_path)
            if ercot_large_load_queue_path not in (None, "")
            else _resolve_path(base_dir, "data_sources/ercot_large_load_queue.csv")
        ),
        puct_transmission_projects=(
            _resolve_path(base_dir, puct_transmission_projects_path)
            if puct_transmission_projects_path not in (None, "")
            else _resolve_path(base_dir, "data_sources/puct_transmission_projects.csv")
        ),
        utility_feasibility_requests=(
            _resolve_path(base_dir, utility_feasibility_requests_path)
            if utility_feasibility_requests_path not in (None, "")
            else None
        ),
    )

    thresholds_raw = raw.get("thresholds", {})
    thresholds = ThresholdConfig(
        projected_crs=thresholds_raw.get("projected_crs", "EPSG:3857"),
        min_acreage=float(thresholds_raw.get("min_acreage", 10.0)),
        max_acreage=float(thresholds_raw.get("max_acreage", 40.0)),
        min_voltage_kv=float(thresholds_raw.get("min_voltage_kv", 138.0)),
        max_transmission_distance_m=float(thresholds_raw.get("max_transmission_distance_m", 3218.0)),
        max_fiber_distance_m=float(thresholds_raw.get("max_fiber_distance_m", 3218.0)),
        substation_density_radius_m=float(thresholds_raw.get("substation_density_radius_m", 2000.0)),
        regional_pending_radius_m=float(thresholds_raw.get("regional_pending_radius_m", 50000.0)),
        topology_radius_m=float(thresholds_raw.get("topology_radius_m", 1000.0)),
        ehv_voltage_kv=float(thresholds_raw.get("ehv_voltage_kv", 345.0)),
        max_floodplain_overlap_pct=float(thresholds_raw.get("max_floodplain_overlap_pct", 10.0)),
        multipolygon_contiguous_ratio=float(
            thresholds_raw.get("multipolygon_contiguous_ratio", 0.7)
        ),
        accepted_zoning_keywords=list(
            thresholds_raw.get("accepted_zoning_keywords", ["industrial", "unrestricted"])
        ),
    )

    scoring_raw = raw.get("scoring", {})
    scoring = ScoringConfig(
        power_near_m=float(scoring_raw.get("power_near_m", 500.0)),
        power_mid_m=float(scoring_raw.get("power_mid_m", 1600.0)),
        power_near_points=int(scoring_raw.get("power_near_points", 40)),
        power_mid_points=int(scoring_raw.get("power_mid_points", 30)),
        power_far_points=int(scoring_raw.get("power_far_points", 15)),
        fiber_near_m=float(scoring_raw.get("fiber_near_m", 500.0)),
        fiber_mid_m=float(scoring_raw.get("fiber_mid_m", 1600.0)),
        fiber_near_points=int(scoring_raw.get("fiber_near_points", 30)),
        fiber_mid_points=int(scoring_raw.get("fiber_mid_points", 20)),
        fiber_far_points=int(scoring_raw.get("fiber_far_points", 10)),
        acreage_ideal_min=float(scoring_raw.get("acreage_ideal_min", 15.0)),
        acreage_ideal_max=float(scoring_raw.get("acreage_ideal_max", 30.0)),
        acreage_edge_points=int(scoring_raw.get("acreage_edge_points", 8)),
        acreage_ideal_points=int(scoring_raw.get("acreage_ideal_points", 15)),
        water_inside_points=int(scoring_raw.get("water_inside_points", 10)),
        floodplain_zero_points=int(scoring_raw.get("floodplain_zero_points", 5)),
        floodplain_partial_points=int(scoring_raw.get("floodplain_partial_points", 2)),
        high_voltage_bonus_points=int(scoring_raw.get("high_voltage_bonus_points", 10)),
        low_voltage_penalty_points=int(scoring_raw.get("low_voltage_penalty_points", -15)),
        substation_density_mid_count=int(scoring_raw.get("substation_density_mid_count", 3)),
        substation_density_high_count=int(scoring_raw.get("substation_density_high_count", 5)),
        substation_density_mid_points=int(scoring_raw.get("substation_density_mid_points", 5)),
        substation_density_high_points=int(scoring_raw.get("substation_density_high_points", 10)),
        backbone_near_m=float(scoring_raw.get("backbone_near_m", 2000.0)),
        backbone_bonus_points=int(scoring_raw.get("backbone_bonus_points", 8)),
        congestion_penalty_mid_mw=float(scoring_raw.get("congestion_penalty_mid_mw", 300.0)),
        congestion_penalty_high_mw=float(scoring_raw.get("congestion_penalty_high_mw", 800.0)),
        congestion_penalty_mid_points=int(scoring_raw.get("congestion_penalty_mid_points", -5)),
        congestion_penalty_high_points=int(scoring_raw.get("congestion_penalty_high_points", -10)),
        upgrade_near_years=int(scoring_raw.get("upgrade_near_years", 3)),
        upgrade_year_bonus_points=int(scoring_raw.get("upgrade_year_bonus_points", 5)),
        upgrade_mva_threshold=float(scoring_raw.get("upgrade_mva_threshold", 200.0)),
        upgrade_mva_bonus_points=int(scoring_raw.get("upgrade_mva_bonus_points", 5)),
        ehv_tier_points=int(scoring_raw.get("ehv_tier_points", 8)),
        hv_tier_points=int(scoring_raw.get("hv_tier_points", 3)),
        distribution_tier_points=int(scoring_raw.get("distribution_tier_points", -20)),
    )

    database_raw = raw.get("database", {})
    database = DatabaseConfig(
        url=database_raw.get("url", "sqlite:///site_scoring.db"),
        parcels_table_name=database_raw.get("parcels_table_name", "parcels_scored"),
        runs_table_name=database_raw.get("runs_table_name", "pipeline_runs"),
    )

    output_raw = raw.get("output", {})
    output = OutputConfig(
        directory=_resolve_path(base_dir, output_raw.get("directory", "outputs")),
        ranked_filename=output_raw.get("ranked_filename", "ranked_parcels.csv"),
        new_filename=output_raw.get("new_filename", "new_opportunities.csv"),
        dropped_filename=output_raw.get("dropped_filename", "dropped_opportunities.csv"),
    )

    schedule_raw = raw.get("schedule", {})
    schedule = ScheduleConfig(
        enabled=bool(schedule_raw.get("enabled", False)),
        cron=str(schedule_raw.get("cron", "0 6 * * *")),
        timezone=str(schedule_raw.get("timezone", "UTC")),
    )

    state_filter_raw = raw.get("state_filter", {})
    raw_codes = state_filter_raw.get("state_codes", [])
    if isinstance(raw_codes, str):
        raw_codes = [raw_codes]
    state_codes = []
    for code in raw_codes:
        text = str(code).strip().upper()
        if text:
            state_codes.append(text)

    boundaries_path = state_filter_raw.get("boundaries_path")
    dataset_state_code_raw = state_filter_raw.get("dataset_state_code")
    dataset_state_code = (
        str(dataset_state_code_raw).strip().upper()
        if dataset_state_code_raw not in (None, "")
        else None
    )
    state_filter = StateFilterConfig(
        enabled=bool(state_filter_raw.get("enabled", False)),
        state_codes=state_codes,
        boundaries_path=_resolve_path(base_dir, boundaries_path) if boundaries_path else None,
        state_code_field=str(state_filter_raw.get("state_code_field", "STUSPS")),
        dataset_state_code=dataset_state_code,
    )
    if state_filter.enabled and not state_filter.state_codes:
        raise ValueError(
            "state_filter.enabled=true requires at least one state code in state_filter.state_codes."
        )
    if (
        state_filter.enabled
        and not state_filter.boundaries_path
        and not state_filter.dataset_state_code
    ):
        raise ValueError(
            "state_filter.enabled=true requires state_filter.boundaries_path or "
            "state_filter.dataset_state_code."
        )

    filters_raw = raw.get("filters", {})
    raw_exclude_owner_types = filters_raw.get("exclude_owner_types")
    if raw_exclude_owner_types is None:
        exclude_owner_types_raw: list[object] = list(DEFAULT_EXCLUDED_OWNER_TYPES)
    elif isinstance(raw_exclude_owner_types, list):
        exclude_owner_types_raw = raw_exclude_owner_types
    else:
        exclude_owner_types_raw = [raw_exclude_owner_types]

    exclude_owner_types: list[str] = []
    invalid_owner_types: list[str] = []
    for value in exclude_owner_types_raw:
        normalized = normalize_owner_type(value)
        if normalized is None:
            invalid_owner_types.append(str(value))
            continue
        if normalized not in exclude_owner_types:
            exclude_owner_types.append(normalized)
    if invalid_owner_types:
        allowed = ", ".join(OWNER_TYPES)
        raise ValueError(
            "filters.exclude_owner_types includes invalid values: "
            f"{invalid_owner_types}. Allowed values: {allowed}."
        )
    filters = FiltersConfig(exclude_owner_types=exclude_owner_types)

    return AppConfig(
        utility_territory_name=raw.get("utility_territory_name"),
        layers=LayersConfig(
            parcels=parcels,
            transmission=transmission,
            substation=substation,
            ercot_backbone=ercot_backbone,
            floodplain=floodplain,
            fiber=fiber,
            water_districts=water,
        ),
        data_sources=data_sources,
        thresholds=thresholds,
        scoring=scoring,
        database=database,
        output=output,
        schedule=schedule,
        state_filter=state_filter,
        filters=filters,
    )


def _resolve_path(base_dir: Path, raw_path: str) -> str:
    if "://" in raw_path:
        return raw_path
    path = Path(raw_path).expanduser()
    if path.is_absolute():
        # Allow configs authored for container runtime (/app/...) to run locally
        # from the project root without manual path edits.
        if raw_path.startswith("/app/") and not Path("/app").exists():
            relative_tail = raw_path.removeprefix("/app/")
            return str((base_dir / relative_tail).resolve())
        return str(path)
    return str((base_dir / path).resolve())


def _require_section(raw: dict[str, Any], key: str) -> dict[str, Any]:
    section = raw.get(key)
    if section is None:
        raise ValueError(f"Config missing required section: layers.{key}")
    return section


def _require_key(raw: dict[str, Any], key: str, dotted_name: str) -> Any:
    value = raw.get(key)
    if value in (None, ""):
        raise ValueError(f"Config missing required value: {dotted_name}")
    return value
