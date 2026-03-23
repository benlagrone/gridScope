from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha1
from pathlib import Path
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple
import os
import re

import geopandas as gpd
import numpy as np
import pandas as pd
import yaml
from shapely import wkt as shapely_wkt
from shapely.geometry import Point, shape

from .contract import (
    CONFIDENCE_LEVEL,
    CONTRACT_VERSION,
    EvaluationResponse,
    EvidenceItem,
    ExecutiveSummary,
    ModeComparisonResponse,
    ModeEvaluation,
    MODE_SLUG,
    NextAction,
    NormalizedParcel,
    ParcelInput,
    ParcelResolveResponse,
    ReportModeSummary,
    ReportPayload,
    RESOLUTION_STATUS,
    ScoreComponent,
    SharedFact,
)
from .markets import get_default_market, get_market
from .mode_registry import get_mode


WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
_CONTEXTS = {}
_CONTEXT_LOCK = Lock()

OWNER_TYPE_UTILITY = "UTILITY"
OWNER_TYPE_GOVERNMENT = "GOVERNMENT"
OWNER_TYPE_PRIVATE = "PRIVATE"
OWNER_TYPE_UNKNOWN = "UNKNOWN"
DEFAULT_EXCLUDED_OWNER_TYPES = (OWNER_TYPE_UTILITY, OWNER_TYPE_GOVERNMENT)

CURRENT_USE_BLOCKED = "BLOCKED"
CURRENT_USE_REVIEW = "REVIEW"
CURRENT_USE_LIKELY_CLEAR = "LIKELY_CLEAR"
CURRENT_USE_ACTIVE_RESIDENTIAL = "Active Residential"
CURRENT_USE_ACTIVE_COMMERCIAL = "Active Commercial"
CURRENT_USE_ACTIVE_INDUSTRIAL = "Active Industrial"
CURRENT_USE_INSTITUTIONAL = "Institutional / Civic"
CURRENT_USE_UTILITY_GOVERNMENT = "Utility / Government"
CURRENT_USE_LIKELY_VACANT = "Likely Vacant Land"
CURRENT_USE_HOLDING_ENTITY = "Holding Entity / Undetermined"
CURRENT_USE_UNDETERMINED = "Undetermined"

SELLER_SIGNAL_HIGH = "HIGH"
SELLER_SIGNAL_MEDIUM = "MEDIUM"
SELLER_SIGNAL_LOW = "LOW"
SELLER_SIGNAL_UNKNOWN = "UNKNOWN"

UTILITY_KEYWORDS = (
    "ELECTRIC",
    "UTILITY",
    "POWER",
    "ENERGY",
    "DELIVERY",
    "TRANSMISSION",
    "SUBSTATION",
    "COOP",
    "CO-OP",
    "ERCOT",
)
GOVERNMENT_KEYWORDS = (
    "CITY",
    "COUNTY",
    "STATE",
    "ISD",
    "SCHOOL DISTRICT",
    "LEVEE",
    "WATER DISTRICT",
    "FLOOD CONTROL",
    "PUBLIC WORKS",
    "TXDOT",
)
PRIVATE_KEYWORDS = (
    "LLC",
    "LP",
    "LTD",
    "INC",
    "CORP",
    "HOLDINGS",
    "PROPERTIES",
    "INVESTMENTS",
    "CAPITAL",
    "DEVELOPMENT",
)

RESIDENTIAL_KEYWORDS = (
    "APARTMENT",
    "APARTMENTS",
    "MULTIFAMILY",
    "RESIDENTIAL",
    "HOUSING",
    "CONDO",
    "CONDOMINIUM",
    "TOWNHOME",
    "TOWNHOMES",
    "VILLAS",
    "LOFTS",
    "SENIOR LIVING",
    "MOBILE HOME",
    "TRAILER PARK",
)
INSTITUTIONAL_KEYWORDS = (
    "SCHOOL",
    "ISD",
    "CHURCH",
    "BAPTIST",
    "METHODIST",
    "CATHOLIC",
    "HOSPITAL",
    "MEDICAL CENTER",
    "UNIVERSITY",
    "COLLEGE",
    "TEMPLE",
    "MINISTRY",
    "MOSQUE",
    "SYNAGOGUE",
)
INDUSTRIAL_KEYWORDS = (
    "INDUSTRIAL",
    "WAREHOUSE",
    "LOGISTICS",
    "DISTRIBUTION",
    "MANUFACTURING",
    "METALS",
    "CONCRETE",
    "RECYCLING",
    "TERMINAL",
    "FREIGHT",
    "RAIL",
    "BUILDING PRODUCTS",
    "FABRICATION",
    "PACKAGING",
    "PLANT",
)
COMMERCIAL_KEYWORDS = (
    "COMMERCIAL",
    "RETAIL",
    "SHOPPING",
    "PLAZA",
    "CENTER",
    "CENTRE",
    "MALL",
    "HOTEL",
    "MOTEL",
    "OFFICE",
    "BOWLING",
    "RESTAURANT",
    "BANK",
    "SELF STORAGE",
    "STORAGE",
)
VACANT_KEYWORDS = (
    "VACANT",
    "RAW LAND",
    "UNDEVELOPED",
    "TRACT",
    "RANCH",
    "FARM",
    "FARMLAND",
    "PASTURE",
    "ACRES",
    "LAND",
)
HOLDING_KEYWORDS = (
    "HOLDINGS",
    "PROPERTIES",
    "INVESTMENTS",
    "CAPITAL",
    "DEVELOPMENT",
    "PARTNERS",
)

TRUST_PATTERN = re.compile(r"\b(?:TRUST|ESTATE|HEIRS|FAMILY)\b", re.IGNORECASE)
VACANT_OWNER_PATTERN = re.compile(r"\b(?:LAND|TRACT|RANCH|FARM|ACRES)\b", re.IGNORECASE)
HOLDING_OWNER_PATTERN = re.compile(
    r"\b(?:HOLDINGS|PROPERTIES|INVESTMENTS|CAPITAL|DEVELOPMENT|PARTNERS)\b",
    re.IGNORECASE,
)

_INACTIVE_QUEUE_STATUSES = {"withdrawn", "rejected", "cancelled", "canceled", "inactive"}
ACRES_PER_SQUARE_METER = 1.0 / 4046.8564224


def _keyword_to_pattern(keyword: str) -> str:
    escaped = re.escape(keyword.strip().upper())
    escaped = escaped.replace(r"\ ", r"\s+")
    escaped = escaped.replace(r"\-", r"[-\s]*")
    return r"(?<!\w){token}(?!\w)".format(token=escaped)


def _compile_keyword_pattern(keywords: Tuple[str, ...]) -> re.Pattern:
    parts = [_keyword_to_pattern(keyword) for keyword in keywords if keyword and keyword.strip()]
    if not parts:
        return re.compile(r"$^")
    return re.compile("|".join(parts), re.IGNORECASE)


UTILITY_PATTERN = _compile_keyword_pattern(UTILITY_KEYWORDS)
GOVERNMENT_PATTERN = _compile_keyword_pattern(GOVERNMENT_KEYWORDS)
PRIVATE_PATTERN = _compile_keyword_pattern(PRIVATE_KEYWORDS)

RESIDENTIAL_PATTERN = _compile_keyword_pattern(RESIDENTIAL_KEYWORDS)
INSTITUTIONAL_PATTERN = _compile_keyword_pattern(INSTITUTIONAL_KEYWORDS)
INDUSTRIAL_PATTERN = _compile_keyword_pattern(INDUSTRIAL_KEYWORDS)
COMMERCIAL_PATTERN = _compile_keyword_pattern(COMMERCIAL_KEYWORDS)
VACANT_PATTERN = _compile_keyword_pattern(VACANT_KEYWORDS)
HOLDING_PATTERN = _compile_keyword_pattern(HOLDING_KEYWORDS)

ZONING_RESIDENTIAL_PATTERN = _compile_keyword_pattern(
    ("RESIDENTIAL", "MULTIFAMILY", "SINGLE FAMILY", "APARTMENT", "TOWNHOME", "MF")
)
ZONING_INSTITUTIONAL_PATTERN = _compile_keyword_pattern(
    ("INSTITUTIONAL", "CIVIC", "PUBLIC", "SCHOOL", "CHURCH", "HOSPITAL")
)
ZONING_INDUSTRIAL_PATTERN = _compile_keyword_pattern(
    ("INDUSTRIAL", "WAREHOUSE", "MANUFACTURING", "LOGISTICS", "BUSINESS PARK")
)
ZONING_COMMERCIAL_PATTERN = _compile_keyword_pattern(("COMMERCIAL", "OFFICE", "RETAIL", "MIXED USE"))


@dataclass(frozen=True)
class ParcelLayerConfig:
    path: str
    parcel_id_field: str = "parcel_id"
    owner_name_field: str = "owner_name"
    acreage_field: str = "acreage"
    zoning_field: Optional[str] = "zoning"


@dataclass(frozen=True)
class TransmissionLayerConfig:
    path: str
    voltage_field: str = "voltage"
    line_id_field: str = "line_id"


@dataclass(frozen=True)
class SubstationLayerConfig:
    path: Optional[str] = None
    id_field: Optional[str] = None
    voltage_field: Optional[str] = None


@dataclass(frozen=True)
class OptionalLayerConfig:
    path: Optional[str] = None
    id_field: Optional[str] = None


@dataclass(frozen=True)
class FloodplainLayerConfig:
    path: str
    zone_field: Optional[str] = None
    hundred_year_values: List[str] = field(default_factory=lambda: ["A", "AE", "AH", "AO", "A99", "V", "VE"])
    hundred_year_contains: List[str] = field(
        default_factory=lambda: ["1 PCT ANNUAL CHANCE", "100 YEAR", "100-YEAR"]
    )


@dataclass(frozen=True)
class FiberLayerConfig:
    path: str
    id_field: Optional[str] = None


@dataclass(frozen=True)
class WaterDistrictLayerConfig:
    path: str
    name_field: Optional[str] = None


@dataclass(frozen=True)
class LayersConfig:
    parcels: ParcelLayerConfig
    transmission: TransmissionLayerConfig
    substation: SubstationLayerConfig
    ercot_backbone: OptionalLayerConfig
    floodplain: FloodplainLayerConfig
    fiber: FiberLayerConfig
    water_districts: WaterDistrictLayerConfig


@dataclass(frozen=True)
class ThresholdsConfig:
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
    accepted_zoning_keywords: List[str] = field(default_factory=list)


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
class ExternalApiConfig:
    utility_territory_name: Optional[str]
    layers: LayersConfig
    thresholds: ThresholdsConfig
    scoring: ScoringConfig
    ercot_large_load_queue: Optional[str]
    puct_transmission_projects: Optional[str]
    utility_feasibility_requests: Optional[str]
    excluded_owner_types: List[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED_OWNER_TYPES))


@dataclass
class EngineContext:
    market_slug: str
    config: ExternalApiConfig
    parcels: gpd.GeoDataFrame
    transmission: gpd.GeoDataFrame
    transmission_filtered: gpd.GeoDataFrame
    floodplain: gpd.GeoDataFrame
    floodplain_100: gpd.GeoDataFrame
    fiber: gpd.GeoDataFrame
    water: gpd.GeoDataFrame
    water_filtered: gpd.GeoDataFrame
    substations: Optional[gpd.GeoDataFrame]
    backbone: Optional[gpd.GeoDataFrame]


@dataclass
class ResolutionResult:
    status: RESOLUTION_STATUS
    normalized_parcel: NormalizedParcel
    parcel_frame: Optional[gpd.GeoDataFrame]
    warnings: List[str]


def _clean_text(value: Any) -> str:
    return " ".join(str(value or "").strip().split())


def _normalized_state_code(value: Any) -> Optional[str]:
    text = _clean_text(value).upper()
    return text[:2] if text else None


def _normalize_owner_name(owner_name: Any) -> str:
    if owner_name is None:
        return ""
    text = str(owner_name).strip()
    if not text:
        return ""
    return re.sub(r"\s+", " ", text.upper())


def _classify_owner_name(owner_name: Any) -> str:
    normalized = _normalize_owner_name(owner_name)
    if not normalized:
        return OWNER_TYPE_UNKNOWN
    if UTILITY_PATTERN.search(normalized):
        return OWNER_TYPE_UTILITY
    if GOVERNMENT_PATTERN.search(normalized):
        return OWNER_TYPE_GOVERNMENT
    if PRIVATE_PATTERN.search(normalized):
        return OWNER_TYPE_PRIVATE
    return OWNER_TYPE_UNKNOWN


def _portable_path(raw_path: Optional[str]) -> Optional[str]:
    if not raw_path:
        return None
    text = str(raw_path).strip()
    if not text:
        return None
    direct = Path(text).expanduser()
    if direct.exists():
        return str(direct.resolve())
    if text.startswith("/app/"):
        candidate = WORKSPACE_ROOT / text[len("/app/") :]
        if candidate.exists():
            return str(candidate.resolve())
    relative_candidate = WORKSPACE_ROOT / text
    if relative_candidate.exists():
        return str(relative_candidate.resolve())
    return str(direct)


def _require_section(raw: Dict[str, Any], key: str) -> Dict[str, Any]:
    section = raw.get(key)
    if not isinstance(section, dict):
        raise ValueError("Config is missing required section: {key}".format(key=key))
    return section


def _require_value(raw: Dict[str, Any], key: str, dotted_name: str) -> Any:
    if key not in raw:
        raise ValueError("Config is missing required key: {name}".format(name=dotted_name))
    return raw[key]


def load_external_api_config(config_path: str) -> ExternalApiConfig:
    path = Path(_portable_path(config_path) or config_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    layers_raw = _require_section(raw, "layers")
    parcels_raw = _require_section(layers_raw, "parcels")
    transmission_raw = _require_section(layers_raw, "transmission")
    floodplain_raw = _require_section(layers_raw, "floodplain")
    fiber_raw = _require_section(layers_raw, "fiber")
    water_raw = _require_section(layers_raw, "water_districts")
    thresholds_raw = raw.get("thresholds", {}) or {}
    scoring_raw = raw.get("scoring", {}) or {}
    data_sources_raw = raw.get("data_sources", {}) or {}
    filters_raw = raw.get("filters", {}) or {}
    substation_raw = layers_raw.get("substation", {}) or {}
    backbone_raw = layers_raw.get("ercot_backbone", {}) or {}

    layers = LayersConfig(
        parcels=ParcelLayerConfig(
            path=_portable_path(_require_value(parcels_raw, "path", "layers.parcels.path")) or "",
            parcel_id_field=parcels_raw.get("parcel_id_field", "parcel_id"),
            owner_name_field=parcels_raw.get("owner_name_field", "owner_name"),
            acreage_field=parcels_raw.get("acreage_field", "acreage"),
            zoning_field=parcels_raw.get("zoning_field", "zoning"),
        ),
        transmission=TransmissionLayerConfig(
            path=_portable_path(_require_value(transmission_raw, "path", "layers.transmission.path")) or "",
            voltage_field=transmission_raw.get("voltage_field", "voltage"),
            line_id_field=transmission_raw.get("line_id_field", "line_id"),
        ),
        substation=SubstationLayerConfig(
            path=_portable_path(substation_raw.get("path")),
            id_field=substation_raw.get("id_field"),
            voltage_field=substation_raw.get("voltage_field"),
        ),
        ercot_backbone=OptionalLayerConfig(
            path=_portable_path(backbone_raw.get("path")),
            id_field=backbone_raw.get("id_field"),
        ),
        floodplain=FloodplainLayerConfig(
            path=_portable_path(_require_value(floodplain_raw, "path", "layers.floodplain.path")) or "",
            zone_field=floodplain_raw.get("zone_field"),
            hundred_year_values=list(
                floodplain_raw.get("hundred_year_values", ["A", "AE", "AH", "AO", "A99", "V", "VE"])
            ),
            hundred_year_contains=list(
                floodplain_raw.get("hundred_year_contains", ["1 PCT ANNUAL CHANCE", "100 YEAR", "100-YEAR"])
            ),
        ),
        fiber=FiberLayerConfig(
            path=_portable_path(_require_value(fiber_raw, "path", "layers.fiber.path")) or "",
            id_field=fiber_raw.get("id_field"),
        ),
        water_districts=WaterDistrictLayerConfig(
            path=_portable_path(_require_value(water_raw, "path", "layers.water_districts.path")) or "",
            name_field=water_raw.get("name_field"),
        ),
    )

    thresholds = ThresholdsConfig(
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
        multipolygon_contiguous_ratio=float(thresholds_raw.get("multipolygon_contiguous_ratio", 0.7)),
        accepted_zoning_keywords=list(thresholds_raw.get("accepted_zoning_keywords", [])),
    )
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

    return ExternalApiConfig(
        utility_territory_name=raw.get("utility_territory_name"),
        layers=layers,
        thresholds=thresholds,
        scoring=scoring,
        ercot_large_load_queue=_portable_path(data_sources_raw.get("ercot_large_load_queue")),
        puct_transmission_projects=_portable_path(data_sources_raw.get("puct_transmission_projects")),
        utility_feasibility_requests=_portable_path(data_sources_raw.get("utility_feasibility_requests")),
        excluded_owner_types=list(filters_raw.get("exclude_owner_types", list(DEFAULT_EXCLUDED_OWNER_TYPES))),
    )


def _read_geodataframe(path: str, layer_name: str) -> gpd.GeoDataFrame:
    gdf = gpd.read_file(path)
    if gdf.empty:
        raise ValueError("{name} layer is empty: {path}".format(name=layer_name, path=path))
    if gdf.crs is None:
        raise ValueError("{name} layer has no CRS: {path}".format(name=layer_name, path=path))
    return gdf


def _sanitize_geometry(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    return gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy().reset_index(drop=True)


def _to_target_crs(gdf: Optional[gpd.GeoDataFrame], target_crs: str) -> Optional[gpd.GeoDataFrame]:
    if gdf is None:
        return None
    if gdf.crs and str(gdf.crs) == target_crs:
        return gdf
    return gdf.to_crs(target_crs)


def _standardize_columns(
    gdf: gpd.GeoDataFrame,
    mapping: Dict[str, str],
    layer_name: str,
    optional: Tuple[str, ...] = (),
) -> gpd.GeoDataFrame:
    missing = [source for normalized, source in mapping.items() if normalized not in optional and source not in gdf.columns]
    if missing:
        raise ValueError("{layer} missing required columns: {missing}".format(layer=layer_name, missing=missing))
    rename_map = dict((source, normalized) for normalized, source in mapping.items() if source in gdf.columns)
    keep_cols = list(rename_map.keys()) + ["geometry"]
    return gdf[keep_cols].rename(columns=rename_map).copy()


def _load_parcels(config: ExternalApiConfig) -> gpd.GeoDataFrame:
    gdf = _read_geodataframe(config.layers.parcels.path, "parcels")
    mapping = {
        "parcel_id": config.layers.parcels.parcel_id_field,
        "owner_name": config.layers.parcels.owner_name_field,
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


def _load_transmission(config: ExternalApiConfig) -> gpd.GeoDataFrame:
    gdf = _read_geodataframe(config.layers.transmission.path, "transmission")
    standardized = _standardize_columns(
        gdf,
        {
            "line_id": config.layers.transmission.line_id_field,
            "voltage": config.layers.transmission.voltage_field,
        },
        "transmission",
    )
    standardized["line_id"] = standardized["line_id"].astype(str)
    standardized["voltage"] = pd.to_numeric(standardized["voltage"], errors="coerce")
    standardized = standardized.dropna(subset=["voltage"])
    return _sanitize_geometry(standardized)


def _load_substations(config: ExternalApiConfig) -> Optional[gpd.GeoDataFrame]:
    if not config.layers.substation.path or not Path(config.layers.substation.path).exists():
        return None
    gdf = _read_geodataframe(config.layers.substation.path, "substation")
    standardized = gdf.copy()
    id_field = config.layers.substation.id_field
    voltage_field = config.layers.substation.voltage_field
    if id_field and id_field in standardized.columns:
        standardized["substation_id"] = standardized[id_field]
    else:
        standardized["substation_id"] = standardized.index.astype(str)
    standardized["substation_id"] = standardized["substation_id"].fillna("").astype(str)
    standardized["substation_id"] = standardized["substation_id"].replace("", pd.NA)
    standardized["substation_id"] = standardized["substation_id"].fillna(
        pd.Series(standardized.index.astype(str), index=standardized.index)
    )
    if voltage_field and voltage_field in standardized.columns:
        standardized["substation_kv"] = pd.to_numeric(standardized[voltage_field], errors="coerce")
    elif "substation_kv" in standardized.columns:
        standardized["substation_kv"] = pd.to_numeric(standardized["substation_kv"], errors="coerce")
    else:
        standardized["substation_kv"] = pd.NA
    standardized = standardized[["substation_id", "substation_kv", "geometry"]].copy()
    non_point_mask = ~standardized.geometry.geom_type.isin(["Point", "MultiPoint"])
    if non_point_mask.any():
        standardized.loc[non_point_mask, "geometry"] = standardized.loc[non_point_mask, "geometry"].representative_point()
    return _sanitize_geometry(standardized)


def _load_optional_geometry(path: Optional[str], id_field: Optional[str], id_name: str) -> Optional[gpd.GeoDataFrame]:
    if not path or not Path(path).exists():
        return None
    gdf = _read_geodataframe(path, id_name)
    if id_field and id_field in gdf.columns:
        standardized = gdf.rename(columns={id_field: id_name})[[id_name, "geometry"]].copy()
        standardized[id_name] = standardized[id_name].fillna("").astype(str).replace("", pd.NA)
        standardized[id_name] = standardized[id_name].fillna(
            pd.Series(standardized.index.astype(str), index=standardized.index)
        )
    else:
        standardized = gdf[["geometry"]].copy()
        standardized[id_name] = standardized.index.astype(str)
    return _sanitize_geometry(standardized)


def _load_floodplain(config: ExternalApiConfig) -> gpd.GeoDataFrame:
    gdf = _read_geodataframe(config.layers.floodplain.path, "floodplain")
    zone_field = config.layers.floodplain.zone_field
    if zone_field and zone_field in gdf.columns:
        standardized = gdf.rename(columns={zone_field: "flood_zone"})[["flood_zone", "geometry"]].copy()
    else:
        standardized = gdf[["geometry"]].copy()
        standardized["flood_zone"] = pd.NA
    return _sanitize_geometry(standardized)


def _load_fiber(config: ExternalApiConfig) -> gpd.GeoDataFrame:
    gdf = _read_geodataframe(config.layers.fiber.path, "fiber")
    id_field = config.layers.fiber.id_field
    if id_field and id_field in gdf.columns:
        standardized = gdf.rename(columns={id_field: "fiber_id"})[["fiber_id", "geometry"]].copy()
        standardized["fiber_id"] = standardized["fiber_id"].astype(str)
    else:
        standardized = gdf[["geometry"]].copy()
        standardized["fiber_id"] = standardized.index.astype(str)
    return _sanitize_geometry(standardized)


def _load_water(config: ExternalApiConfig) -> gpd.GeoDataFrame:
    gdf = _read_geodataframe(config.layers.water_districts.path, "water_districts")
    name_field = config.layers.water_districts.name_field
    if name_field and name_field in gdf.columns:
        standardized = gdf.rename(columns={name_field: "district_name"})[["district_name", "geometry"]].copy()
    else:
        standardized = gdf[["geometry"]].copy()
        standardized["district_name"] = pd.NA
    return _sanitize_geometry(standardized)


def _filter_water_layer_for_utility(config: ExternalApiConfig, water: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    utility_name = _clean_text(config.utility_territory_name)
    if not utility_name:
        return water
    if "district_name" not in water.columns:
        return water
    mask = water["district_name"].fillna("").astype(str).str.contains(re.escape(utility_name), case=False, regex=True)
    subset = water.loc[mask].copy()
    return subset if not subset.empty else water


def _allowed_zoning_mask(zoning: pd.Series, keywords: List[str]) -> pd.Series:
    null_or_blank = zoning.isna() | zoning.astype(str).str.strip().eq("")
    if not keywords:
        return null_or_blank
    pattern = "|".join(re.escape(token) for token in keywords if token)
    if not pattern:
        return null_or_blank
    return null_or_blank | zoning.fillna("").astype(str).str.contains(pattern, case=False, regex=True)


def _parcel_centroids(parcels: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    out = parcels[["parcel_id", "geometry"]].copy()
    out["geometry"] = out.geometry.centroid
    return out


def _select_hundred_year_floodplain(floodplain: gpd.GeoDataFrame, config: FloodplainLayerConfig) -> gpd.GeoDataFrame:
    if floodplain.empty:
        return floodplain.copy()
    if "flood_zone" not in floodplain.columns or config.zone_field is None:
        return floodplain.copy()
    zone_values = floodplain["flood_zone"].fillna("").astype(str).str.upper().str.strip()
    exact_codes = set(code.upper().strip() for code in config.hundred_year_values)
    exact_match = zone_values.isin(exact_codes)
    contains_match = pd.Series(False, index=floodplain.index)
    for token in config.hundred_year_contains:
        contains_match = contains_match | zone_values.str.contains(re.escape(token.upper()), regex=True, na=False)
    return floodplain.loc[exact_match | contains_match].copy()


def _compute_floodplain_overlap_pct(parcels: gpd.GeoDataFrame, floodplain_100: gpd.GeoDataFrame) -> pd.DataFrame:
    result = parcels[["parcel_id", "geometry"]].copy()
    result["parcel_area_m2"] = result.geometry.area
    if floodplain_100.empty:
        result["floodplain_overlap_pct"] = 0.0
        return result[["parcel_id", "floodplain_overlap_pct"]]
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
    overlap = intersections.groupby("parcel_id", as_index=False)["overlap_area_m2"].sum()
    overlap = overlap.rename(columns={"overlap_area_m2": "floodplain_overlap_area_m2"})
    merged = result.merge(overlap, on="parcel_id", how="left")
    merged["floodplain_overlap_area_m2"] = merged["floodplain_overlap_area_m2"].fillna(0.0)
    area = merged["parcel_area_m2"].replace({0.0: np.nan})
    merged["floodplain_overlap_pct"] = ((merged["floodplain_overlap_area_m2"] / area) * 100.0).fillna(0.0)
    return merged[["parcel_id", "floodplain_overlap_pct"]]


def _compute_largest_fragment_ratio(parcels: gpd.GeoDataFrame) -> pd.DataFrame:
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


def _add_nearest_distance(
    centroids: gpd.GeoDataFrame,
    targets: Optional[gpd.GeoDataFrame],
    distance_col: str,
    target_id_col: Optional[str] = None,
    target_value_cols: Optional[List[str]] = None,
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
    joined = joined.loc[:, ~joined.columns.duplicated(keep="first")]
    joined = joined.sort_values(["parcel_id", distance_col]).drop_duplicates(subset=["parcel_id"], keep="first")
    output_cols = ["parcel_id", distance_col]
    if target_id_col and target_id_col in joined.columns:
        output_cols.append(target_id_col)
    for col in requested_value_cols:
        if col not in joined.columns:
            joined[col] = pd.NA
    output_cols.extend(requested_value_cols)
    return joined[list(dict.fromkeys(output_cols))]


def _mark_within_water_district(parcels_geom: gpd.GeoDataFrame, water_districts: Optional[gpd.GeoDataFrame]) -> pd.Series:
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


def _count_substations_within_radius(
    centroids: gpd.GeoDataFrame,
    substations: Optional[gpd.GeoDataFrame],
    radius_m: float,
) -> pd.DataFrame:
    out = centroids[["parcel_id"]].copy()
    out["substation_density_count"] = 0
    if centroids.empty or substations is None or substations.empty:
        return out
    buffers = centroids[["parcel_id", "geometry"]].copy()
    buffers["geometry"] = buffers.geometry.buffer(float(radius_m))
    hits = gpd.sjoin(
        substations[["substation_id", "geometry"]],
        buffers[["parcel_id", "geometry"]],
        how="inner",
        predicate="intersects",
    )
    if hits.empty:
        return out
    counts = hits.groupby("parcel_id", as_index=False)["substation_id"].nunique()
    counts = counts.rename(columns={"substation_id": "substation_density_count"})
    merged = out.merge(counts, on="parcel_id", how="left", suffixes=("", "_new"))
    merged["substation_density_count"] = (
        pd.to_numeric(merged["substation_density_count_new"], errors="coerce")
        .fillna(pd.to_numeric(merged["substation_density_count"], errors="coerce").fillna(0))
        .fillna(0)
        .astype(int)
    )
    return merged[["parcel_id", "substation_density_count"]]


def _count_nearby_ehv_corridors(
    centroids: gpd.GeoDataFrame,
    transmission: Optional[gpd.GeoDataFrame],
    radius_m: float,
    ehv_voltage_kv: float,
) -> pd.DataFrame:
    out = centroids[["parcel_id"]].copy()
    out["nearby_ehv_corridor_count"] = 0
    if centroids.empty or transmission is None or transmission.empty or "voltage" not in transmission.columns:
        return out
    ehv_lines = transmission.loc[pd.to_numeric(transmission["voltage"], errors="coerce") >= float(ehv_voltage_kv)].copy()
    if ehv_lines.empty:
        return out
    if "line_id" not in ehv_lines.columns:
        ehv_lines["line_id"] = ehv_lines.index.astype(str)
    buffers = centroids[["parcel_id", "geometry"]].copy()
    buffers["geometry"] = buffers.geometry.buffer(float(radius_m))
    hits = gpd.sjoin(
        ehv_lines[["line_id", "geometry"]],
        buffers[["parcel_id", "geometry"]],
        how="inner",
        predicate="intersects",
    )
    if hits.empty:
        return out
    counts = hits.groupby("parcel_id", as_index=False)["line_id"].nunique()
    counts = counts.rename(columns={"line_id": "nearby_ehv_corridor_count"})
    merged = out.merge(counts, on="parcel_id", how="left", suffixes=("", "_new"))
    merged["nearby_ehv_corridor_count"] = (
        pd.to_numeric(merged["nearby_ehv_corridor_count_new"], errors="coerce")
        .fillna(pd.to_numeric(merged["nearby_ehv_corridor_count"], errors="coerce").fillna(0))
        .fillna(0)
        .astype(int)
    )
    return merged[["parcel_id", "nearby_ehv_corridor_count"]]


def _first_existing_column(df: pd.DataFrame, candidates: Tuple[str, ...]) -> Optional[str]:
    for name in candidates:
        if name in df.columns:
            return name
    return None


def _normalize_key(value: Any) -> str:
    text = str(value or "").strip().upper()
    return re.sub(r"[^A-Z0-9]+", "", text)


def _derive_substation_tier(voltage_kv: pd.Series) -> pd.Series:
    kv = pd.to_numeric(voltage_kv, errors="coerce")
    return pd.Series(
        np.select([kv >= 345.0, kv >= 138.0], ["EHV", "HV"], default="Distribution"),
        index=voltage_kv.index,
        dtype="string",
    )


def _compute_regional_pending_mw(
    centroids: gpd.GeoDataFrame,
    queue_csv_path: Optional[str],
    projected_crs: str,
    radius_m: float,
) -> pd.DataFrame:
    out = centroids[["parcel_id"]].copy()
    out["regional_pending_mw"] = 0.0
    if centroids.empty or not queue_csv_path or not Path(queue_csv_path).exists():
        return out
    raw = pd.read_csv(queue_csv_path, dtype=str)
    if raw.empty:
        return out
    mw_col = _first_existing_column(raw, ("requested_mw", "requested_mva", "mw", "load_mw"))
    lat_col = _first_existing_column(raw, ("latitude", "lat", "y"))
    lon_col = _first_existing_column(raw, ("longitude", "lon", "lng", "x"))
    status_col = _first_existing_column(raw, ("status", "request_status"))
    if not mw_col or not lat_col or not lon_col:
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
    ).to_crs(projected_crs)
    buffers = centroids[["parcel_id", "geometry"]].copy()
    buffers["geometry"] = buffers.geometry.buffer(float(radius_m))
    hits = gpd.sjoin(
        queue_points[["requested_mw", "geometry"]],
        buffers[["parcel_id", "geometry"]],
        how="inner",
        predicate="within",
    )
    if hits.empty:
        return out
    grouped = hits.groupby("parcel_id", as_index=False)["requested_mw"].sum()
    grouped = grouped.rename(columns={"requested_mw": "regional_pending_mw"})
    merged = out.merge(grouped, on="parcel_id", how="left", suffixes=("", "_new"))
    merged["regional_pending_mw"] = pd.to_numeric(
        merged["regional_pending_mw_new"], errors="coerce"
    ).combine_first(pd.to_numeric(merged["regional_pending_mw"], errors="coerce")).fillna(0.0)
    return merged[["parcel_id", "regional_pending_mw"]]


def _load_puct_transmission_projects(path_text: Optional[str]) -> pd.DataFrame:
    columns = ["substation_key", "substation_upgrade_mva", "substation_upgrade_year"]
    if not path_text or not Path(path_text).exists():
        return pd.DataFrame(columns=columns)
    raw = pd.read_csv(path_text, dtype=str)
    if raw.empty:
        return pd.DataFrame(columns=columns)
    substation_col = _first_existing_column(raw, ("substation_name", "nearest_substation_id", "substation"))
    status_col = _first_existing_column(raw, ("status", "project_status"))
    year_col = _first_existing_column(raw, ("in_service_year", "service_year", "planned_in_service_year"))
    mva_col = _first_existing_column(raw, ("upgrade_mva", "added_mva", "capacity_mva"))
    if not substation_col:
        return pd.DataFrame(columns=columns)
    projects = raw.copy()
    projects["substation_key"] = projects[substation_col].map(_normalize_key)
    projects = projects.loc[projects["substation_key"].ne("")].copy()
    if status_col:
        projects["_status_norm"] = projects[status_col].fillna("").astype(str).str.strip().str.lower()
        projects = projects.loc[~projects["_status_norm"].isin(_INACTIVE_QUEUE_STATUSES)].copy()
    projects["substation_upgrade_mva"] = pd.to_numeric(projects[mva_col], errors="coerce") if mva_col else np.nan
    projects["substation_upgrade_year"] = pd.to_numeric(projects[year_col], errors="coerce") if year_col else np.nan
    projects = projects.loc[
        projects["substation_upgrade_mva"].notna() | projects["substation_upgrade_year"].notna()
    ].copy()
    if projects.empty:
        return pd.DataFrame(columns=columns)
    return projects.groupby("substation_key", as_index=False).agg(
        substation_upgrade_mva=("substation_upgrade_mva", "max"),
        substation_upgrade_year=("substation_upgrade_year", "min"),
    )


def _attach_substation_upgrades(features: pd.DataFrame, substation_projects: pd.DataFrame) -> pd.DataFrame:
    out = features.copy()
    out["substation_upgrade_mva"] = np.nan
    out["substation_upgrade_year"] = np.nan
    if out.empty or substation_projects.empty:
        return out
    out["_substation_key"] = out.get("nearest_substation_id", pd.Series("", index=out.index)).map(_normalize_key)
    merged = out.merge(substation_projects, left_on="_substation_key", right_on="substation_key", how="left")
    merged["substation_upgrade_mva"] = pd.to_numeric(
        merged.get("substation_upgrade_mva_y", merged.get("substation_upgrade_mva")), errors="coerce"
    ).combine_first(pd.to_numeric(merged.get("substation_upgrade_mva_x"), errors="coerce"))
    merged["substation_upgrade_year"] = pd.to_numeric(
        merged.get("substation_upgrade_year_y", merged.get("substation_upgrade_year")), errors="coerce"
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


def _ensure_owner_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    parcel_col = "parcel_id" if "parcel_id" in out.columns else out.columns[0]
    owner_col = "owner_name" if "owner_name" in out.columns else None
    out["parcel_id"] = out.get(parcel_col, pd.Series("", index=out.index)).fillna("").astype(str).str.strip()
    if owner_col:
        out["owner_name"] = out.get(owner_col, pd.Series("", index=out.index)).fillna("").astype(str).str.strip()
    else:
        out["owner_name"] = ""
    out["owner_normalized"] = out["owner_name"].map(_normalize_owner_name)
    out["owner_type"] = out["owner_name"].map(_classify_owner_name)
    return out


def _score_parcels(
    parcels: pd.DataFrame,
    scoring: ScoringConfig,
    max_power_distance_m: float,
    max_fiber_distance_m: float,
    power_distance_col: str = "distance_transmission_m",
) -> pd.DataFrame:
    scored = parcels.copy()
    tx = pd.to_numeric(scored[power_distance_col], errors="coerce").fillna(np.inf)
    scored["power_score"] = np.select(
        [
            tx < scoring.power_near_m,
            (tx >= scoring.power_near_m) & (tx < scoring.power_mid_m),
            (tx >= scoring.power_mid_m) & (tx <= max_power_distance_m),
        ],
        [scoring.power_near_points, scoring.power_mid_points, scoring.power_far_points],
        default=0,
    ).astype(int)
    fiber = pd.to_numeric(scored["distance_fiber_m"], errors="coerce").fillna(np.inf)
    scored["fiber_score"] = np.select(
        [
            fiber < scoring.fiber_near_m,
            (fiber >= scoring.fiber_near_m) & (fiber < scoring.fiber_mid_m),
            (fiber >= scoring.fiber_mid_m) & (fiber <= max_fiber_distance_m),
        ],
        [scoring.fiber_near_points, scoring.fiber_mid_points, scoring.fiber_far_points],
        default=0,
    ).astype(int)
    acreage = pd.to_numeric(scored["acreage"], errors="coerce")
    scored["acreage_score"] = np.select(
        [
            (acreage >= scoring.acreage_ideal_min) & (acreage <= scoring.acreage_ideal_max),
            ((acreage >= 10.0) & (acreage < scoring.acreage_ideal_min))
            | ((acreage > scoring.acreage_ideal_max) & (acreage <= 40.0)),
        ],
        [scoring.acreage_ideal_points, scoring.acreage_edge_points],
        default=0,
    ).astype(int)
    scored["water_score"] = np.where(scored["within_water_district"], scoring.water_inside_points, 0).astype(int)
    overlap = pd.to_numeric(scored["floodplain_overlap_pct"], errors="coerce").fillna(0.0)
    scored["floodplain_score"] = np.select(
        [np.isclose(overlap, 0.0), (overlap > 0.0) & (overlap < 10.0)],
        [scoring.floodplain_zero_points, scoring.floodplain_partial_points],
        default=0,
    ).astype(int)
    nearest_substation_kv = pd.to_numeric(
        scored.get("nearest_substation_kv", pd.Series(np.nan, index=scored.index)), errors="coerce"
    )
    substation_tier = scored.get("substation_tier", pd.Series("", index=scored.index)).fillna("").astype(str).str.upper()
    inferred_tier = np.select(
        [nearest_substation_kv >= 345.0, nearest_substation_kv >= 138.0, nearest_substation_kv.notna()],
        ["EHV", "HV", "DISTRIBUTION"],
        default="UNKNOWN",
    )
    scored["substation_tier"] = np.where(substation_tier.ne(""), substation_tier, inferred_tier)
    scored["substation_tier_score"] = np.select(
        [
            scored["substation_tier"].eq("EHV"),
            scored["substation_tier"].eq("HV"),
            scored["substation_tier"].str.contains("DISTRIBUTION", case=False, na=False),
        ],
        [scoring.ehv_tier_points, scoring.hv_tier_points, scoring.distribution_tier_points],
        default=0,
    ).astype(int)
    scored["substation_voltage_score"] = scored["substation_tier_score"]
    density = pd.to_numeric(scored.get("substation_density_count", pd.Series(0, index=scored.index)), errors="coerce").fillna(0)
    scored["substation_density_score"] = np.select(
        [density >= scoring.substation_density_high_count, density >= scoring.substation_density_mid_count],
        [scoring.substation_density_high_points, scoring.substation_density_mid_points],
        default=0,
    ).astype(int)
    topology_count = pd.to_numeric(scored.get("nearby_ehv_corridor_count", pd.Series(0, index=scored.index)), errors="coerce").fillna(0)
    scored["topology_score"] = np.select([topology_count >= 2, topology_count >= 1], [10, 5], default=0).astype(int)
    backbone_distance = pd.to_numeric(scored.get("distance_backbone_m", pd.Series(np.inf, index=scored.index)), errors="coerce").fillna(np.inf)
    scored["backbone_score"] = np.where(backbone_distance <= scoring.backbone_near_m, scoring.backbone_bonus_points, 0).astype(int)
    pending_mw = pd.to_numeric(scored.get("regional_pending_mw", pd.Series(0, index=scored.index)), errors="coerce").fillna(0.0)
    scored["regional_pending_mw"] = pending_mw
    scored["congestion_score"] = np.select(
        [pending_mw > scoring.congestion_penalty_high_mw, pending_mw > scoring.congestion_penalty_mid_mw],
        [scoring.congestion_penalty_high_points, scoring.congestion_penalty_mid_points],
        default=0,
    ).astype(int)
    current_year = pd.Timestamp.utcnow().year
    upgrade_year = pd.to_numeric(scored.get("substation_upgrade_year", pd.Series(np.nan, index=scored.index)), errors="coerce")
    upgrade_mva = pd.to_numeric(scored.get("substation_upgrade_mva", pd.Series(np.nan, index=scored.index)), errors="coerce")
    scored["substation_upgrade_year"] = upgrade_year
    scored["substation_upgrade_mva"] = upgrade_mva
    scored["upgrade_timing_score"] = np.where(
        upgrade_year.notna() & (upgrade_year <= (current_year + scoring.upgrade_near_years)),
        scoring.upgrade_year_bonus_points,
        0,
    ).astype(int)
    scored["upgrade_mva_score"] = np.where(
        upgrade_mva.notna() & (upgrade_mva >= scoring.upgrade_mva_threshold),
        scoring.upgrade_mva_bonus_points,
        0,
    ).astype(int)
    scored["substation_upgrade_score"] = scored["upgrade_timing_score"] + scored["upgrade_mva_score"]
    scored["score"] = (
        scored["power_score"]
        + scored["fiber_score"]
        + scored["acreage_score"]
        + scored["water_score"]
        + scored["floodplain_score"]
        + scored["substation_tier_score"]
        + scored["substation_density_score"]
        + scored["topology_score"]
        + scored["backbone_score"]
        + scored["congestion_score"]
        + scored["substation_upgrade_score"]
    ).astype(int)
    return scored


def _compute_substation_strength(df: pd.DataFrame, scoring: ScoringConfig, current_year: Optional[int] = None) -> pd.DataFrame:
    out = df.copy()
    year = current_year if current_year is not None else datetime.now(timezone.utc).year
    voltage = pd.to_numeric(out.get("nearest_substation_kv", pd.Series(np.nan, index=out.index)), errors="coerce")
    fallback_voltage = pd.to_numeric(out.get("nearest_transmission_kv", pd.Series(np.nan, index=out.index)), errors="coerce")
    effective_voltage = voltage.where(voltage.notna(), fallback_voltage)
    out["substation_voltage_kv_effective"] = effective_voltage
    dist = pd.to_numeric(out.get("distance_substation_m", pd.Series(np.inf, index=out.index)), errors="coerce").fillna(np.inf)
    density = pd.to_numeric(out.get("substation_density_count", pd.Series(0, index=out.index)), errors="coerce").fillna(0)
    topology = pd.to_numeric(out.get("nearby_ehv_corridor_count", pd.Series(0, index=out.index)), errors="coerce").fillna(0)
    pending = pd.to_numeric(out.get("regional_pending_mw", pd.Series(0, index=out.index)), errors="coerce").fillna(0.0)
    upgrade_year = pd.to_numeric(out.get("substation_upgrade_year", pd.Series(np.nan, index=out.index)), errors="coerce")
    upgrade_mva = pd.to_numeric(out.get("substation_upgrade_mva", pd.Series(np.nan, index=out.index)), errors="coerce")
    voltage_points = np.select([effective_voltage >= 345.0, effective_voltage >= 138.0], [40, 25], default=0)
    proximity_points = np.select([dist <= 500.0, dist <= 1600.0, dist <= 3218.0], [20, 12, 5], default=0)
    density_points = np.select([density >= 5, density >= 3], [15, 8], default=0)
    topology_points = np.select([topology >= 2, topology >= 1], [10, 5], default=0)
    upgrade_points = np.where(
        upgrade_year.notna() & (upgrade_year <= (year + int(scoring.upgrade_near_years))),
        6,
        0,
    ) + np.where(upgrade_mva.notna() & (upgrade_mva >= float(scoring.upgrade_mva_threshold)), 4, 0)
    congestion_points = np.select(
        [pending >= float(scoring.congestion_penalty_high_mw), pending >= float(scoring.congestion_penalty_mid_mw)],
        [-15, -8],
        default=0,
    )
    out["substation_strength_score"] = np.clip(
        voltage_points + proximity_points + density_points + topology_points + upgrade_points + congestion_points,
        0,
        100,
    ).astype(int)
    out["substation_strength_tier"] = np.select(
        [
            (out["substation_strength_score"] >= 70) | ((effective_voltage >= 345.0) & (dist <= 1600.0)),
            out["substation_strength_score"] >= 40,
        ],
        ["EHV_NODE", "HV_NODE"],
        default="WEAK_NODE",
    )
    return out


def _infer_mw_banding(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    tier = out.get("substation_tier", pd.Series("", index=out.index)).fillna("").astype(str).str.upper()
    voltage = pd.to_numeric(
        out.get("substation_voltage_kv_effective", out.get("nearest_substation_kv", pd.Series(np.nan, index=out.index))),
        errors="coerce",
    )
    dist = pd.to_numeric(
        out.get("dist_to_substation_m", out.get("distance_substation_m", pd.Series(np.inf, index=out.index))),
        errors="coerce",
    ).fillna(np.inf)
    density = pd.to_numeric(out.get("substation_density_count", pd.Series(0, index=out.index)), errors="coerce").fillna(0)
    topology = pd.to_numeric(out.get("nearby_ehv_corridor_count", pd.Series(0, index=out.index)), errors="coerce").fillna(0)
    pending = pd.to_numeric(out.get("regional_pending_mw", pd.Series(0, index=out.index)), errors="coerce").fillna(0.0)
    upgrade_year = pd.to_numeric(out.get("substation_upgrade_year", pd.Series(np.nan, index=out.index)), errors="coerce")
    upgrade_mva = pd.to_numeric(out.get("substation_upgrade_mva", pd.Series(np.nan, index=out.index)), errors="coerce")
    current_year = pd.Timestamp.utcnow().year
    score_voltage = np.select([(voltage >= 345.0) | tier.eq("EHV"), (voltage >= 138.0) | tier.eq("HV")], [20, 12], default=0)
    score_proximity = np.select([dist <= 500.0, dist <= 1600.0, dist <= 3218.0], [15, 10, 5], default=0)
    score_density = np.select([density >= 5, density >= 3], [10, 6], default=0)
    score_topology = np.select([topology >= 2, topology >= 1], [10, 5], default=0)
    score_congestion = np.select([pending >= 800.0, pending >= 300.0], [-15, -8], default=0)
    score_upgrades = np.where(upgrade_year.notna() & (upgrade_year <= (current_year + 3)), 6, 0) + np.where(
        upgrade_mva.notna() & (upgrade_mva >= 200.0), 4, 0
    )
    inferred_score = np.clip(score_voltage + score_proximity + score_density + score_topology + score_congestion + score_upgrades, 0, 50)
    out["inferred_mw_score"] = inferred_score.astype(int)
    out["inferred_mw_band"] = np.select([out["inferred_mw_score"] >= 32, out["inferred_mw_score"] >= 20], ["HIGH", "MEDIUM"], default="LOW")
    out["inferred_mw_estimated_range_mw"] = np.select(
        [out["inferred_mw_band"].eq("HIGH"), out["inferred_mw_band"].eq("MEDIUM")],
        ["25-100", "10-50"],
        default="0-25",
    )
    positive_signal_count = (
        (score_voltage > 0).astype(int)
        + (score_proximity > 0).astype(int)
        + ((score_density > 0) | (score_topology > 0)).astype(int)
        + (score_upgrades > 0).astype(int)
    )
    no_high_congestion = pending < 800.0
    out["inferred_mw_confidence"] = np.select(
        [(positive_signal_count >= 4) & no_high_congestion, positive_signal_count >= 2],
        ["strong", "moderate"],
        default="weak",
    )
    return out


def _match_owner_signal(text: str) -> Tuple[Optional[str], Optional[str]]:
    if not text:
        return None, None
    if RESIDENTIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_RESIDENTIAL, "Owner keyword indicates apartments or residential use."
    if INSTITUTIONAL_PATTERN.search(text):
        return CURRENT_USE_INSTITUTIONAL, "Owner keyword indicates school, church, hospital, or civic use."
    if INDUSTRIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_INDUSTRIAL, "Owner keyword indicates industrial or logistics operations."
    if COMMERCIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_COMMERCIAL, "Owner keyword indicates commercial operations."
    if VACANT_PATTERN.search(text):
        return CURRENT_USE_LIKELY_VACANT, "Owner keyword indicates land, ranch, farm, tract, or vacant holding."
    if HOLDING_PATTERN.search(text):
        return CURRENT_USE_HOLDING_ENTITY, "Owner name looks like a holding or development entity."
    return None, None


def _match_zoning_signal(text: str) -> Tuple[Optional[str], Optional[str]]:
    if not text:
        return None, None
    if ZONING_RESIDENTIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_RESIDENTIAL, "Zoning text indicates residential entitlement."
    if ZONING_INSTITUTIONAL_PATTERN.search(text):
        return CURRENT_USE_INSTITUTIONAL, "Zoning text indicates institutional or civic use."
    if ZONING_INDUSTRIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_INDUSTRIAL, "Zoning text indicates industrial entitlement."
    if ZONING_COMMERCIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_COMMERCIAL, "Zoning text indicates commercial entitlement."
    return None, None


def _infer_current_land_use(owner_name: Any, owner_type: Any = None, zoning: Any = None) -> Dict[str, str]:
    owner_text = _normalize_owner_name(owner_name)
    zoning_text = _normalize_owner_name(zoning)
    owner_type_norm = _clean_text(owner_type).upper()
    if owner_type_norm == OWNER_TYPE_UTILITY:
        return {
            "current_use_label": CURRENT_USE_UTILITY_GOVERNMENT,
            "current_use_screen": CURRENT_USE_BLOCKED,
            "current_use_confidence": "high",
            "current_use_reason": "Owner type is UTILITY, which generally indicates an existing operating use.",
        }
    if owner_type_norm == OWNER_TYPE_GOVERNMENT:
        return {
            "current_use_label": CURRENT_USE_UTILITY_GOVERNMENT,
            "current_use_screen": CURRENT_USE_BLOCKED,
            "current_use_confidence": "high",
            "current_use_reason": "Owner type is GOVERNMENT, which usually indicates public or civic control.",
        }
    owner_label, owner_reason = _match_owner_signal(owner_text)
    zoning_label, zoning_reason = _match_zoning_signal(zoning_text)
    if owner_label:
        screen = CURRENT_USE_REVIEW
        confidence = "moderate"
        reasons = [owner_reason] if owner_reason else []
        if owner_label in (CURRENT_USE_ACTIVE_RESIDENTIAL, CURRENT_USE_ACTIVE_COMMERCIAL, CURRENT_USE_INSTITUTIONAL):
            screen = CURRENT_USE_BLOCKED
            confidence = "high"
        elif owner_label == CURRENT_USE_LIKELY_VACANT:
            screen = CURRENT_USE_LIKELY_CLEAR
        elif owner_label == CURRENT_USE_HOLDING_ENTITY:
            confidence = "low"
        if zoning_label:
            reasons.append(zoning_reason or "")
            if zoning_label == owner_label:
                confidence = "high"
            elif owner_label == CURRENT_USE_LIKELY_VACANT and zoning_label != CURRENT_USE_LIKELY_VACANT:
                screen = CURRENT_USE_REVIEW
                confidence = "low"
            elif owner_label == CURRENT_USE_HOLDING_ENTITY:
                confidence = "moderate"
        return {
            "current_use_label": owner_label,
            "current_use_screen": screen,
            "current_use_confidence": confidence,
            "current_use_reason": ". ".join(part for part in reasons if part) or "Current use inferred from owner name.",
        }
    if zoning_label:
        screen = CURRENT_USE_BLOCKED if zoning_label in (
            CURRENT_USE_ACTIVE_RESIDENTIAL,
            CURRENT_USE_ACTIVE_COMMERCIAL,
            CURRENT_USE_INSTITUTIONAL,
        ) else CURRENT_USE_REVIEW
        return {
            "current_use_label": zoning_label,
            "current_use_screen": screen,
            "current_use_confidence": "moderate",
            "current_use_reason": zoning_reason or "Current use inferred from zoning text.",
        }
    return {
        "current_use_label": CURRENT_USE_UNDETERMINED,
        "current_use_screen": CURRENT_USE_REVIEW,
        "current_use_confidence": "low",
        "current_use_reason": "No clear owner-name or zoning signal was available in the loaded data.",
    }


def _infer_owner_signal(owner_name: Any, owner_type: Any = None, current_use_label: Any = None) -> Dict[str, str]:
    owner_text = _normalize_owner_name(owner_name)
    owner_type_text = _clean_text(owner_type).upper()
    current_use_text = _clean_text(current_use_label)
    if owner_type_text in (OWNER_TYPE_UTILITY, OWNER_TYPE_GOVERNMENT) or current_use_text == CURRENT_USE_UTILITY_GOVERNMENT:
        return {
            "seller_signal": SELLER_SIGNAL_LOW,
            "owner_profile": "Utility / Government Control",
            "seller_signal_reason": "Utility or public ownership usually makes site acquisition unlikely.",
        }
    if current_use_text == CURRENT_USE_ACTIVE_RESIDENTIAL:
        return {
            "seller_signal": SELLER_SIGNAL_LOW,
            "owner_profile": "Active Residential Use",
            "seller_signal_reason": "Active residential use usually creates high acquisition friction.",
        }
    if current_use_text in (CURRENT_USE_ACTIVE_COMMERCIAL, CURRENT_USE_INSTITUTIONAL):
        return {
            "seller_signal": SELLER_SIGNAL_LOW,
            "owner_profile": "Operating Site",
            "seller_signal_reason": "Operating commercial or institutional sites are usually harder to acquire.",
        }
    if current_use_text == CURRENT_USE_ACTIVE_INDUSTRIAL:
        return {
            "seller_signal": SELLER_SIGNAL_LOW,
            "owner_profile": "Industrial Operator",
            "seller_signal_reason": "Active industrial operators usually have low seller motivation.",
        }
    if current_use_text == CURRENT_USE_LIKELY_VACANT or VACANT_OWNER_PATTERN.search(owner_text):
        return {
            "seller_signal": SELLER_SIGNAL_HIGH,
            "owner_profile": "Land / Vacant Owner",
            "seller_signal_reason": "Owner name or current-use signal suggests landholding rather than active operations.",
        }
    if current_use_text == CURRENT_USE_HOLDING_ENTITY or HOLDING_OWNER_PATTERN.search(owner_text):
        return {
            "seller_signal": SELLER_SIGNAL_MEDIUM,
            "owner_profile": "Holding / Investment Entity",
            "seller_signal_reason": "Holding entities can transact, but pricing and process are often sponsor-driven.",
        }
    if TRUST_PATTERN.search(owner_text):
        return {
            "seller_signal": SELLER_SIGNAL_MEDIUM,
            "owner_profile": "Trust / Estate / Family Owner",
            "seller_signal_reason": "Family, trust, or estate ownership can be sellable but usually needs direct outreach.",
        }
    if owner_text:
        return {
            "seller_signal": SELLER_SIGNAL_UNKNOWN,
            "owner_profile": "Undetermined Owner",
            "seller_signal_reason": "Owner name does not strongly indicate vacant land, holding-entity, or active operating use.",
        }
    return {
        "seller_signal": SELLER_SIGNAL_UNKNOWN,
        "owner_profile": "Unknown Owner",
        "seller_signal_reason": "Owner information was not available.",
    }


def get_context(market_slug: Optional[str] = None) -> EngineContext:
    market = get_market(market_slug) if market_slug else get_default_market()
    with _CONTEXT_LOCK:
        cached = _CONTEXTS.get(market.slug)
        if cached is not None:
            return cached
        config = load_external_api_config(market.config_path)
        parcels = _to_target_crs(_load_parcels(config), config.thresholds.projected_crs)
        transmission = _to_target_crs(_load_transmission(config), config.thresholds.projected_crs)
        floodplain = _to_target_crs(_load_floodplain(config), config.thresholds.projected_crs)
        fiber = _to_target_crs(_load_fiber(config), config.thresholds.projected_crs)
        water = _to_target_crs(_load_water(config), config.thresholds.projected_crs)
        substations = _to_target_crs(_load_substations(config), config.thresholds.projected_crs)
        backbone = _to_target_crs(
            _load_optional_geometry(config.layers.ercot_backbone.path, config.layers.ercot_backbone.id_field, "backbone_id"),
            config.thresholds.projected_crs,
        )
        context = EngineContext(
            market_slug=market.slug,
            config=config,
            parcels=parcels,
            transmission=transmission,
            transmission_filtered=transmission.loc[
                transmission["voltage"] >= config.thresholds.min_voltage_kv
            ].copy(),
            floodplain=floodplain,
            floodplain_100=_select_hundred_year_floodplain(floodplain, config.layers.floodplain),
            fiber=fiber,
            water=water,
            water_filtered=_filter_water_layer_for_utility(config, water),
            substations=substations,
            backbone=backbone,
        )
        _CONTEXTS[market.slug] = context
        return context


def _build_fallback_parcel_frame(parcel_input: ParcelInput, context: EngineContext, geometry: Any, geometry_source: str) -> gpd.GeoDataFrame:
    synthetic_id = _clean_text(parcel_input.locator.parcel_id) or "parcel-{digest}".format(
        digest=sha1(geometry.wkb).hexdigest()[:10]
    )
    frame = gpd.GeoDataFrame(
        {
            "parcel_id": [synthetic_id],
            "owner_name": [""],
            "acreage": [geometry.area * ACRES_PER_SQUARE_METER],
            "zoning": [pd.NA],
        },
        geometry=[geometry],
        crs=context.config.thresholds.projected_crs,
    )
    frame["geometry_source"] = geometry_source
    return frame


def resolve_parcel(parcel_input: ParcelInput) -> ResolutionResult:
    market_slug = _clean_text(parcel_input.market) or get_default_market().slug
    context = get_context(market_slug)
    warnings = []
    locator = parcel_input.locator
    parcel_id = _clean_text(locator.parcel_id)
    apn = _clean_text(locator.apn)
    address = _clean_text(locator.address)
    county = _clean_text(locator.county) or None
    state_code = _normalized_state_code(locator.state_code) or (get_market(market_slug).state_codes[0] if get_market(market_slug).state_codes else None)

    if address:
        warnings.append("Address-only lookup is not wired yet; provide parcel_id, geometry, or latitude/longitude.")

    parcel_frame = None
    geometry_source = None
    confidence = "low"
    status = "unresolved"

    if parcel_id:
        matches = context.parcels.loc[context.parcels["parcel_id"].astype(str).str.strip() == parcel_id].copy()
        if not matches.empty:
            parcel_frame = matches.iloc[[0]].copy()
            geometry_source = "dataset_parcel_id"
            confidence = "high"
            status = "resolved"
    if parcel_frame is None and locator.latitude is not None and locator.longitude is not None:
        point = gpd.GeoSeries([Point(locator.longitude, locator.latitude)], crs="EPSG:4326").to_crs(
            context.config.thresholds.projected_crs
        )[0]
        matches = context.parcels.loc[context.parcels.geometry.covers(point)].copy()
        if matches.empty:
            centroids = context.parcels.copy()
            centroids["distance_to_point"] = centroids.geometry.distance(point)
            matches = centroids.sort_values("distance_to_point").head(1).copy()
            geometry_source = "dataset_point_nearest"
            confidence = "moderate"
            status = "approximate"
        else:
            geometry_source = "dataset_point_contains"
            confidence = "high"
            status = "resolved"
        parcel_frame = matches.iloc[[0]].copy()
    if parcel_frame is None and parcel_input.geometry is not None:
        geometry = None
        if parcel_input.geometry.wkt:
            geometry = shapely_wkt.loads(parcel_input.geometry.wkt)
            geometry_source = "wkt"
            confidence = "high"
        elif parcel_input.geometry.geojson:
            geometry = shape(parcel_input.geometry.geojson)
            geometry_source = "geojson"
            confidence = "high"
        if geometry is not None:
            geometry_series = gpd.GeoSeries([geometry], crs="EPSG:4326" if geometry_source == "geojson" else None)
            if geometry_series.crs is None:
                geometry_series = gpd.GeoSeries([geometry], crs=context.config.thresholds.projected_crs)
            geometry_projected = geometry_series.to_crs(context.config.thresholds.projected_crs)[0]
            intersections = context.parcels.loc[context.parcels.geometry.intersects(geometry_projected)].copy()
            if not intersections.empty:
                intersections["overlap_area"] = intersections.geometry.intersection(geometry_projected).area
                parcel_frame = intersections.sort_values("overlap_area", ascending=False).head(1).copy()
                geometry_source = "{source}_dataset_overlap".format(source=geometry_source)
                status = "approximate"
                confidence = "moderate"
            else:
                parcel_frame = _build_fallback_parcel_frame(parcel_input, context, geometry_projected, geometry_source)
                status = "approximate"
    if parcel_frame is not None:
        parcel_frame = _ensure_owner_columns(parcel_frame)
        if "zoning" not in parcel_frame.columns:
            parcel_frame["zoning"] = pd.NA
        if "acreage" not in parcel_frame.columns:
            parcel_frame["acreage"] = parcel_frame.geometry.area * ACRES_PER_SQUARE_METER
        centroid = gpd.GeoSeries(parcel_frame.geometry.centroid, crs=context.config.thresholds.projected_crs).to_crs("EPSG:4326")
        normalized = NormalizedParcel(
            parcel_id=_clean_text(parcel_frame.iloc[0].get("parcel_id")) or None,
            apn=apn or None,
            address=address or None,
            county=county,
            state_code=state_code,
            acreage=float(parcel_frame.iloc[0].get("acreage")) if pd.notna(parcel_frame.iloc[0].get("acreage")) else None,
            centroid_latitude=float(centroid.y.iloc[0]),
            centroid_longitude=float(centroid.x.iloc[0]),
            market=market_slug,
            geometry_source=geometry_source,
            resolution_confidence=confidence,  # type: ignore[arg-type]
        )
        return ResolutionResult(status=status, normalized_parcel=normalized, parcel_frame=parcel_frame, warnings=warnings)  # type: ignore[arg-type]
    normalized = NormalizedParcel(
        parcel_id=parcel_id or None,
        apn=apn or None,
        address=address or None,
        county=county,
        state_code=state_code,
        market=market_slug,
        geometry_source=None,
        resolution_confidence="low",
    )
    warnings.append("Parcel could not be resolved from the current dataset and request payload.")
    return ResolutionResult(status="unresolved", normalized_parcel=normalized, parcel_frame=None, warnings=warnings)


def build_resolve_response(parcel_input: ParcelInput) -> ParcelResolveResponse:
    resolved = resolve_parcel(parcel_input)
    return ParcelResolveResponse(
        resolution_status=resolved.status,
        normalized_parcel=resolved.normalized_parcel,
        warnings=resolved.warnings,
    )


def _build_feature_frame(resolved: ResolutionResult) -> pd.DataFrame:
    if resolved.parcel_frame is None:
        raise ValueError("Parcel could not be resolved.")
    parcel_frame = resolved.parcel_frame.copy()
    context = get_context(resolved.normalized_parcel.market)
    overlap_df = _compute_floodplain_overlap_pct(parcel_frame, context.floodplain_100)
    fragment_df = _compute_largest_fragment_ratio(parcel_frame)
    centroids = _parcel_centroids(parcel_frame)
    distance_tx = _add_nearest_distance(
        centroids,
        context.transmission_filtered,
        distance_col="distance_transmission_m",
        target_id_col="line_id",
        target_value_cols=["voltage"],
    )
    distance_fiber = _add_nearest_distance(centroids, context.fiber, distance_col="distance_fiber_m", target_id_col="fiber_id")
    distance_substation = _add_nearest_distance(
        centroids,
        context.substations,
        distance_col="distance_substation_m",
        target_id_col="substation_id",
        target_value_cols=["substation_kv"],
    )
    distance_backbone = _add_nearest_distance(centroids, context.backbone, distance_col="distance_backbone_m", target_id_col="backbone_id")
    substation_density = _count_substations_within_radius(
        centroids, context.substations, context.config.thresholds.substation_density_radius_m
    )
    topology_counts = _count_nearby_ehv_corridors(
        centroids,
        context.transmission,
        context.config.thresholds.topology_radius_m,
        context.config.thresholds.ehv_voltage_kv,
    )
    regional_pending = _compute_regional_pending_mw(
        centroids,
        context.config.ercot_large_load_queue,
        context.config.thresholds.projected_crs,
        context.config.thresholds.regional_pending_radius_m,
    )
    water_flags = parcel_frame[["parcel_id"]].copy()
    water_flags["within_water_district"] = _mark_within_water_district(parcel_frame[["parcel_id", "geometry"]], context.water_filtered).values

    features = parcel_frame.merge(overlap_df, on="parcel_id", how="left")
    features = features.merge(fragment_df, on="parcel_id", how="left")
    features = features.merge(distance_tx[["parcel_id", "distance_transmission_m", "line_id", "voltage"]], on="parcel_id", how="left")
    features = features.merge(distance_fiber[["parcel_id", "distance_fiber_m"]], on="parcel_id", how="left")
    features = features.merge(
        distance_substation[["parcel_id", "distance_substation_m", "substation_id", "substation_kv"]], on="parcel_id", how="left"
    )
    features = features.merge(distance_backbone[["parcel_id", "distance_backbone_m"]], on="parcel_id", how="left")
    features = features.merge(substation_density, on="parcel_id", how="left")
    features = features.merge(topology_counts, on="parcel_id", how="left")
    features = features.merge(regional_pending, on="parcel_id", how="left")
    features = features.merge(water_flags, on="parcel_id", how="left")
    features["floodplain_overlap_pct"] = pd.to_numeric(features["floodplain_overlap_pct"], errors="coerce").fillna(0.0)
    features["largest_fragment_ratio"] = pd.to_numeric(features["largest_fragment_ratio"], errors="coerce").fillna(1.0)
    features["distance_transmission_m"] = pd.to_numeric(features["distance_transmission_m"], errors="coerce").fillna(np.inf)
    features["distance_fiber_m"] = pd.to_numeric(features["distance_fiber_m"], errors="coerce").fillna(np.inf)
    features["distance_substation_m"] = pd.to_numeric(features["distance_substation_m"], errors="coerce").fillna(np.inf)
    features["dist_to_substation_m"] = features["distance_substation_m"]
    features["distance_backbone_m"] = pd.to_numeric(features["distance_backbone_m"], errors="coerce").fillna(np.inf)
    features["dist_to_backbone_m"] = features["distance_backbone_m"]
    features["substation_density_count"] = pd.to_numeric(features["substation_density_count"], errors="coerce").fillna(0).astype(int)
    features["nearby_ehv_corridor_count"] = pd.to_numeric(features["nearby_ehv_corridor_count"], errors="coerce").fillna(0).astype(int)
    features["regional_pending_mw"] = pd.to_numeric(features["regional_pending_mw"], errors="coerce").fillna(0.0)
    features["nearest_transmission_id"] = features["line_id"].fillna("").astype(str).replace("", pd.NA)
    features["nearest_transmission_kv"] = pd.to_numeric(features["voltage"], errors="coerce")
    features["nearest_substation_id"] = features["substation_id"].fillna("").astype(str).replace("", pd.NA)
    features["nearest_substation_kv"] = pd.to_numeric(features["substation_kv"], errors="coerce")
    nearest_power_voltage = features["nearest_substation_kv"].where(
        features["nearest_substation_kv"].notna(),
        features["nearest_transmission_kv"],
    )
    features["substation_tier"] = _derive_substation_tier(nearest_power_voltage)
    has_substation_proxy = np.isfinite(features["distance_substation_m"])
    features["distance_power_m"] = np.where(has_substation_proxy, features["distance_substation_m"], features["distance_transmission_m"])
    features["power_basis"] = np.where(has_substation_proxy, "Substation proxy (GIS)", "Power proxy (GIS)")
    features = features.drop(columns=["substation_id", "substation_kv", "line_id", "voltage"], errors="ignore")
    features["within_water_district"] = features["within_water_district"].fillna(False).astype(bool)
    projects = _load_puct_transmission_projects(context.config.puct_transmission_projects)
    features = _attach_substation_upgrades(features, projects)
    features = _score_parcels(
        features.drop(columns=["geometry"], errors="ignore"),
        context.config.scoring,
        max_power_distance_m=context.config.thresholds.max_transmission_distance_m,
        max_fiber_distance_m=context.config.thresholds.max_fiber_distance_m,
        power_distance_col="distance_power_m",
    )
    features = _compute_substation_strength(features, context.config.scoring, current_year=datetime.now(timezone.utc).year)
    features = _infer_mw_banding(features)
    features["current_use_label"] = ""
    features["current_use_screen"] = ""
    features["current_use_confidence"] = ""
    features["current_use_reason"] = ""
    features["seller_signal"] = ""
    features["owner_profile"] = ""
    features["seller_signal_reason"] = ""
    land_use = _infer_current_land_use(
        features.iloc[0].get("owner_name"),
        owner_type=features.iloc[0].get("owner_type"),
        zoning=features.iloc[0].get("zoning"),
    )
    owner_signal = _infer_owner_signal(
        features.iloc[0].get("owner_name"),
        owner_type=features.iloc[0].get("owner_type"),
        current_use_label=land_use.get("current_use_label"),
    )
    for key, value in land_use.items():
        features.loc[features.index[0], key] = value
    for key, value in owner_signal.items():
        features.loc[features.index[0], key] = value
    return features


def _evidence(key: str, label: str, finding: str, severity: str, confidence: CONFIDENCE_LEVEL, source: Optional[str] = None) -> EvidenceItem:
    return EvidenceItem(key=key, label=label, finding=finding, severity=severity, confidence=confidence, source=source)


def _shared_facts_from_row(row: pd.Series) -> List[SharedFact]:
    return [
        SharedFact(key="acreage", label="Acreage", value=float(row.get("acreage", 0.0)), unit="acres", confidence="high", source="parcel_geometry"),
        SharedFact(key="distance_power_m", label="Distance To Power", value=float(row.get("distance_power_m", np.inf)), unit="m", confidence="high", source="gis_distance"),
        SharedFact(
            key="nearest_substation_kv",
            label="Nearest Substation kV",
            value=float(row.get("nearest_substation_kv")) if pd.notna(row.get("nearest_substation_kv")) else None,
            unit="kV",
            confidence="moderate",
            source="gis_distance",
        ),
        SharedFact(key="distance_fiber_m", label="Distance To Fiber", value=float(row.get("distance_fiber_m", np.inf)), unit="m", confidence="high", source="gis_distance"),
        SharedFact(key="floodplain_overlap_pct", label="Floodplain Overlap", value=float(row.get("floodplain_overlap_pct", 0.0)), unit="pct", confidence="high", source="fema_overlay"),
        SharedFact(key="within_water_district", label="Within Water District", value=bool(row.get("within_water_district", False)), confidence="moderate", source="water_overlay"),
        SharedFact(key="regional_pending_mw", label="Regional Pending MW", value=float(row.get("regional_pending_mw", 0.0)), unit="MW", confidence="moderate", source="queue_aggregation"),
        SharedFact(key="current_use_screen", label="Current Use Screen", value=str(row.get("current_use_screen", "")), confidence="moderate", source="owner_and_zoning_inference"),
        SharedFact(key="seller_signal", label="Seller Signal", value=str(row.get("seller_signal", "")), confidence="moderate", source="owner_signal"),
        SharedFact(key="largest_fragment_ratio", label="Largest Fragment Ratio", value=float(row.get("largest_fragment_ratio", 1.0)), confidence="high", source="parcel_geometry"),
        SharedFact(key="substation_strength_score", label="Substation Strength", value=int(row.get("substation_strength_score", 0)), confidence="moderate", source="derived"),
        SharedFact(key="inferred_mw_band", label="Inferred MW Band", value=str(row.get("inferred_mw_band", "")), confidence="moderate", source="derived"),
    ]


def _max_data_center_score(scoring: ScoringConfig) -> float:
    return float(
        scoring.power_near_points
        + scoring.fiber_near_points
        + scoring.acreage_ideal_points
        + scoring.water_inside_points
        + scoring.floodplain_zero_points
        + scoring.ehv_tier_points
        + scoring.substation_density_high_points
        + 10
        + scoring.backbone_bonus_points
        + scoring.upgrade_year_bonus_points
        + scoring.upgrade_mva_bonus_points
    )


def _build_data_center_mode(row: pd.Series, context: EngineContext) -> ModeEvaluation:
    blockers = []
    positives = []
    next_actions = []
    thresholds = context.config.thresholds
    scoring = context.config.scoring
    acreage = float(row.get("acreage", 0.0))
    floodplain_overlap = float(row.get("floodplain_overlap_pct", 0.0))
    power_distance = float(row.get("distance_power_m", np.inf))
    fragment_ratio = float(row.get("largest_fragment_ratio", 1.0))
    current_use_screen = str(row.get("current_use_screen", ""))
    owner_type = str(row.get("owner_type", ""))

    if acreage < thresholds.min_acreage or acreage > thresholds.max_acreage:
        blockers.append(
            _evidence(
                "acreage",
                "Acreage",
                "Parcel acreage {acreage:.1f} is outside the configured {low:.0f}-{high:.0f} acre window.".format(
                    acreage=acreage,
                    low=thresholds.min_acreage,
                    high=thresholds.max_acreage,
                ),
                "blocker",
                "high",
            )
        )
    if floodplain_overlap > thresholds.max_floodplain_overlap_pct:
        blockers.append(
            _evidence(
                "floodplain_overlap_pct",
                "Floodplain",
                "Floodplain overlap exceeds the configured maximum at {value:.1f}%.".format(value=floodplain_overlap),
                "blocker",
                "high",
            )
        )
    if fragment_ratio < thresholds.multipolygon_contiguous_ratio:
        blockers.append(
            _evidence(
                "largest_fragment_ratio",
                "Contiguity",
                "Largest fragment ratio is {value:.2f}, below the configured contiguity threshold.".format(value=fragment_ratio),
                "blocker",
                "high",
            )
        )
    if power_distance > thresholds.max_transmission_distance_m:
        blockers.append(
            _evidence(
                "distance_power_m",
                "Power Distance",
                "Nearest power proxy is {distance:.0f}m away, beyond the configured limit.".format(distance=power_distance),
                "blocker",
                "high",
            )
        )
    if current_use_screen == CURRENT_USE_BLOCKED:
        blockers.append(
            _evidence(
                "current_use_screen",
                "Current Use",
                str(row.get("current_use_reason", "Current land use looks incompatible with data-center redevelopment.")),
                "blocker",
                "high",
            )
        )
    if owner_type in context.config.excluded_owner_types:
        blockers.append(
            _evidence(
                "owner_type",
                "Owner Type",
                "Owner type {owner_type} is currently treated as a hard screen.".format(owner_type=owner_type),
                "blocker",
                "high",
            )
        )

    if str(row.get("substation_strength_tier", "")) == "EHV_NODE":
        positives.append(_evidence("substation_strength_score", "Substation Strength", "Substation context supports an EHV node profile.", "positive", "moderate"))
    elif str(row.get("substation_strength_tier", "")) == "HV_NODE":
        positives.append(_evidence("substation_strength_score", "Substation Strength", "Substation context supports an HV node profile.", "positive", "moderate"))
    if float(row.get("distance_fiber_m", np.inf)) <= scoring.fiber_mid_m:
        positives.append(_evidence("distance_fiber_m", "Fiber", "Fiber is within the preferred screening radius.", "positive", "high"))
    if bool(row.get("within_water_district", False)):
        positives.append(_evidence("within_water_district", "Water", "Parcel sits within the configured water district footprint.", "positive", "moderate"))
    if str(row.get("seller_signal", "")) == SELLER_SIGNAL_HIGH:
        positives.append(_evidence("seller_signal", "Seller Signal", str(row.get("seller_signal_reason", "")), "positive", "moderate"))
    elif str(row.get("seller_signal", "")) in (SELLER_SIGNAL_MEDIUM, SELLER_SIGNAL_UNKNOWN):
        positives.append(_evidence("seller_signal", "Seller Signal", str(row.get("seller_signal_reason", "")), "warning", "moderate"))
    if str(row.get("inferred_mw_band", "")) == "HIGH":
        positives.append(_evidence("inferred_mw_band", "MW Band", "Proxy signals support a 25-100MW range.", "positive", "moderate"))
    if float(row.get("regional_pending_mw", 0.0)) > context.config.scoring.congestion_penalty_high_mw:
        positives.append(_evidence("regional_pending_mw", "Regional Queue", "Regional pending MW is elevated and may create congestion risk.", "warning", "moderate"))

    next_actions.append(NextAction(action="Validate utility capacity", reason="Confirm feeder and substation capacity with the serving utility."))
    if current_use_screen in (CURRENT_USE_BLOCKED, CURRENT_USE_REVIEW):
        next_actions.append(NextAction(action="Review current use", reason=str(row.get("current_use_reason", "Current use needs analyst review."))))
    if str(row.get("seller_signal", "")) in (SELLER_SIGNAL_HIGH, SELLER_SIGNAL_MEDIUM):
        next_actions.append(NextAction(action="Start ownership outreach", reason=str(row.get("seller_signal_reason", "Owner profile suggests outreach may be productive."))))

    fit_score = round(
        max(0.0, min(100.0, (float(row.get("score", 0.0)) / max(_max_data_center_score(scoring), 1.0)) * 100.0)),
        1,
    )
    disposition = "blocked" if blockers else "strong_fit" if fit_score >= 70 else "needs_review" if fit_score >= 45 else "poor_fit"
    confidence = "high" if resolved_confidence(row) == "high" and current_use_screen != CURRENT_USE_REVIEW else "moderate"
    components = [
        ScoreComponent(key="power_score", label="Power", contribution=float(row.get("power_score", 0)), reason="Distance to nearest viable power proxy."),
        ScoreComponent(key="fiber_score", label="Fiber", contribution=float(row.get("fiber_score", 0)), reason="Distance to nearest fiber route."),
        ScoreComponent(key="acreage_score", label="Acreage", contribution=float(row.get("acreage_score", 0)), reason="Parcel size fit for the target profile."),
        ScoreComponent(key="water_score", label="Water", contribution=float(row.get("water_score", 0)), reason="Inside utility water footprint."),
        ScoreComponent(key="floodplain_score", label="Floodplain", contribution=float(row.get("floodplain_score", 0)), reason="Floodplain overlap profile."),
        ScoreComponent(key="substation_tier_score", label="Substation Tier", contribution=float(row.get("substation_tier_score", 0)), reason="Nearest power node voltage tier."),
        ScoreComponent(key="substation_density_score", label="Node Density", contribution=float(row.get("substation_density_score", 0)), reason="Nearby substation density."),
        ScoreComponent(key="topology_score", label="Topology", contribution=float(row.get("topology_score", 0)), reason="Nearby EHV corridor count."),
        ScoreComponent(key="backbone_score", label="Backbone", contribution=float(row.get("backbone_score", 0)), reason="ERCOT backbone proximity."),
        ScoreComponent(key="congestion_score", label="Congestion", contribution=float(row.get("congestion_score", 0)), reason="Regional pending MW penalty."),
        ScoreComponent(key="substation_upgrade_score", label="Upgrades", contribution=float(row.get("substation_upgrade_score", 0)), reason="Known planned substation upgrades."),
    ]
    return ModeEvaluation(
        mode="data_center",
        mode_version=get_mode("data_center").version,
        fit_score=fit_score,
        confidence=confidence,  # type: ignore[arg-type]
        disposition=disposition,  # type: ignore[arg-type]
        blockers=blockers,
        positives=positives,
        score_components=components,
        next_actions=next_actions,
    )


def _score_seller_signal(signal: str) -> Tuple[int, str]:
    mapping = {
        SELLER_SIGNAL_HIGH: (15, "Owner profile suggests transactable landholding."),
        SELLER_SIGNAL_MEDIUM: (10, "Owner profile may be workable but sponsor-driven."),
        SELLER_SIGNAL_UNKNOWN: (5, "Seller motivation is not obvious from the owner profile."),
        SELLER_SIGNAL_LOW: (0, "Existing operating use or public ownership reduces seller likelihood."),
    }
    return mapping.get(signal, (0, "Seller signal is unavailable."))


def _current_use_points(screen: str) -> Tuple[int, str]:
    mapping = {
        CURRENT_USE_LIKELY_CLEAR: (20, "Current use looks compatible with redevelopment."),
        CURRENT_USE_REVIEW: (10, "Current use is not clearly blocked but still needs review."),
        CURRENT_USE_BLOCKED: (0, "Current use appears incompatible with redevelopment."),
    }
    return mapping.get(screen, (5, "Current use inference is limited."))


def _build_industrial_mode(row: pd.Series, context: EngineContext) -> ModeEvaluation:
    blockers = []
    positives = []
    next_actions = [NextAction(action="Review industrial entitlement", reason="Confirm zoning and access assumptions before customer delivery.")]
    acreage = float(row.get("acreage", 0.0))
    floodplain = float(row.get("floodplain_overlap_pct", 0.0))
    current_use_screen = str(row.get("current_use_screen", ""))
    owner_type = str(row.get("owner_type", ""))
    seller_signal = str(row.get("seller_signal", SELLER_SIGNAL_UNKNOWN))
    if acreage < 5.0:
        blockers.append(_evidence("acreage", "Acreage", "Parcel is too small for typical industrial layout.", "blocker", "high"))
    if floodplain > 25.0:
        blockers.append(_evidence("floodplain_overlap_pct", "Floodplain", "Floodplain coverage is high for industrial site planning.", "blocker", "high"))
    if current_use_screen == CURRENT_USE_BLOCKED:
        blockers.append(_evidence("current_use_screen", "Current Use", str(row.get("current_use_reason", "")), "blocker", "high"))
    if owner_type in context.config.excluded_owner_types:
        blockers.append(_evidence("owner_type", "Owner Type", "Public or utility ownership is a poor industrial acquisition fit.", "blocker", "high"))
    acreage_score = 25 if 15.0 <= acreage <= 120.0 else 15 if 10.0 <= acreage <= 160.0 else 0
    floodplain_score = 20 if np.isclose(floodplain, 0.0) else 10 if floodplain <= 10.0 else 5 if floodplain <= 25.0 else 0
    current_use_score, current_use_reason = _current_use_points(current_use_screen)
    seller_signal_score, seller_reason = _score_seller_signal(seller_signal)
    utility_readiness_score = 20 if float(row.get("distance_power_m", np.inf)) <= 3218.0 else 10 if float(row.get("distance_power_m", np.inf)) <= 5000.0 else 0
    if float(row.get("distance_fiber_m", np.inf)) <= 3218.0:
        utility_readiness_score += 5
    marketability_score = 10 if bool(row.get("within_water_district", False)) else 5
    fit_score = float(acreage_score + floodplain_score + current_use_score + seller_signal_score + utility_readiness_score + marketability_score)
    fit_score = min(100.0, round(fit_score, 1))
    if seller_signal == SELLER_SIGNAL_HIGH:
        positives.append(_evidence("seller_signal", "Seller Signal", seller_reason, "positive", "moderate"))
    else:
        positives.append(_evidence("seller_signal", "Seller Signal", seller_reason, "warning", "moderate"))
    positives.append(_evidence("current_use_screen", "Current Use", current_use_reason, "neutral", "moderate"))
    if bool(row.get("within_water_district", False)):
        positives.append(_evidence("within_water_district", "Water", "Water district overlay is favorable for industrial utilities.", "positive", "moderate"))
    disposition = "blocked" if blockers else "strong_fit" if fit_score >= 70 else "needs_review" if fit_score >= 45 else "poor_fit"
    return ModeEvaluation(
        mode="industrial_logistics",
        mode_version=get_mode("industrial_logistics").version,
        fit_score=fit_score,
        confidence="moderate",
        disposition=disposition,  # type: ignore[arg-type]
        blockers=blockers,
        positives=positives,
        score_components=[
            ScoreComponent(key="acreage_score", label="Acreage", contribution=float(acreage_score), reason="Industrial site size fit."),
            ScoreComponent(key="floodplain_score", label="Floodplain", contribution=float(floodplain_score), reason="Floodplain tolerance for industrial development."),
            ScoreComponent(key="current_use_score", label="Current Use", contribution=float(current_use_score), reason=current_use_reason),
            ScoreComponent(key="seller_signal_score", label="Seller Signal", contribution=float(seller_signal_score), reason=seller_reason),
            ScoreComponent(key="utility_readiness_score", label="Utility Readiness", contribution=float(utility_readiness_score), reason="Shared power, fiber, and utility fit."),
            ScoreComponent(key="marketability_score", label="Marketability", contribution=float(marketability_score), reason="General parcel readiness and service footprint."),
        ],
        next_actions=next_actions,
    )


def _build_flex_mode(row: pd.Series, context: EngineContext) -> ModeEvaluation:
    blockers = []
    positives = []
    next_actions = [NextAction(action="Check IOS restrictions", reason="Confirm outside-storage allowances, screening, and neighbor constraints.")]
    acreage = float(row.get("acreage", 0.0))
    floodplain = float(row.get("floodplain_overlap_pct", 0.0))
    fragment_ratio = float(row.get("largest_fragment_ratio", 1.0))
    current_use_screen = str(row.get("current_use_screen", ""))
    owner_type = str(row.get("owner_type", ""))
    seller_signal = str(row.get("seller_signal", SELLER_SIGNAL_UNKNOWN))
    if acreage < 2.0:
        blockers.append(_evidence("acreage", "Acreage", "Parcel is too small for a credible IOS or flex layout.", "blocker", "high"))
    if floodplain > 35.0:
        blockers.append(_evidence("floodplain_overlap_pct", "Floodplain", "Floodplain coverage is too high even for a lighter-flex use case.", "blocker", "high"))
    if current_use_screen == CURRENT_USE_BLOCKED:
        blockers.append(_evidence("current_use_screen", "Current Use", str(row.get("current_use_reason", "")), "blocker", "high"))
    if owner_type in context.config.excluded_owner_types:
        blockers.append(_evidence("owner_type", "Owner Type", "Public or utility ownership remains a hard screen.", "blocker", "high"))
    acreage_score = 25 if 5.0 <= acreage <= 80.0 else 15 if 2.0 <= acreage <= 120.0 else 0
    floodplain_score = 20 if floodplain <= 5.0 else 12 if floodplain <= 20.0 else 6 if floodplain <= 35.0 else 0
    current_use_score, current_use_reason = _current_use_points(current_use_screen)
    seller_signal_score, seller_reason = _score_seller_signal(seller_signal)
    utility_readiness_score = 15 if float(row.get("distance_power_m", np.inf)) <= 5000.0 else 5 if float(row.get("distance_power_m", np.inf)) <= 10000.0 else 0
    land_flexibility_score = 15 if fragment_ratio >= 0.9 else 10 if fragment_ratio >= 0.75 else 5
    fit_score = float(acreage_score + floodplain_score + current_use_score + seller_signal_score + utility_readiness_score + land_flexibility_score)
    fit_score = min(100.0, round(fit_score, 1))
    positives.append(_evidence("seller_signal", "Seller Signal", seller_reason, "positive" if seller_signal in (SELLER_SIGNAL_HIGH, SELLER_SIGNAL_MEDIUM) else "warning", "moderate"))
    positives.append(_evidence("largest_fragment_ratio", "Land Flexibility", "Contiguity supports basic IOS or flex yard planning.", "positive" if fragment_ratio >= 0.75 else "warning", "high"))
    disposition = "blocked" if blockers else "strong_fit" if fit_score >= 70 else "needs_review" if fit_score >= 45 else "poor_fit"
    return ModeEvaluation(
        mode="outside_storage_flex",
        mode_version=get_mode("outside_storage_flex").version,
        fit_score=fit_score,
        confidence="moderate",
        disposition=disposition,  # type: ignore[arg-type]
        blockers=blockers,
        positives=positives,
        score_components=[
            ScoreComponent(key="acreage_score", label="Acreage", contribution=float(acreage_score), reason="IOS and flex parcel size fit."),
            ScoreComponent(key="floodplain_score", label="Floodplain", contribution=float(floodplain_score), reason="Floodplain tolerance for lighter industrial use."),
            ScoreComponent(key="current_use_score", label="Current Use", contribution=float(current_use_score), reason=current_use_reason),
            ScoreComponent(key="seller_signal_score", label="Seller Signal", contribution=float(seller_signal_score), reason=seller_reason),
            ScoreComponent(key="utility_readiness_score", label="Utility Readiness", contribution=float(utility_readiness_score), reason="Utility fit under a lighter industrial profile."),
            ScoreComponent(key="land_flexibility_score", label="Land Flexibility", contribution=float(land_flexibility_score), reason="Contiguity and usable yard shape."),
        ],
        next_actions=next_actions,
    )


def resolved_confidence(row: pd.Series) -> CONFIDENCE_LEVEL:
    geometry_source = str(row.get("geometry_source", ""))
    if "dataset" in geometry_source or geometry_source in ("wkt", "geojson"):
        return "high"
    if geometry_source:
        return "moderate"
    return "low"


def _build_mode_evaluations(row: pd.Series, modes: List[MODE_SLUG], context: EngineContext) -> List[ModeEvaluation]:
    evaluations = []
    for mode in modes:
        if mode == "data_center":
            evaluations.append(_build_data_center_mode(row, context))
        elif mode == "industrial_logistics":
            evaluations.append(_build_industrial_mode(row, context))
        elif mode == "outside_storage_flex":
            evaluations.append(_build_flex_mode(row, context))
    return evaluations


def _build_report(evaluation_id: str, normalized: NormalizedParcel, shared_facts: List[SharedFact], modes: List[ModeEvaluation]) -> ReportPayload:
    ranked_modes = sorted(modes, key=lambda item: (item.disposition == "blocked", -item.fit_score, len(item.blockers)))
    best = ranked_modes[0] if ranked_modes else None
    headline = "Parcel evaluation complete."
    if best is not None:
        headline = "{parcel} screens best for {mode} at {score:.1f}/100.".format(
            parcel=normalized.parcel_id or "This parcel",
            mode=best.mode.replace("_", " "),
            score=best.fit_score,
        )
    report_id = "report_{evaluation_id}".format(evaluation_id=evaluation_id)
    return ReportPayload(
        report_id=report_id,
        evaluation_id=evaluation_id,
        generated_at=datetime.now(timezone.utc).isoformat(),
        headline=headline,
        normalized_parcel=normalized,
        shared_facts=shared_facts,
        mode_summaries=[
            ReportModeSummary(
                mode=mode.mode,
                disposition=mode.disposition,
                fit_score=mode.fit_score,
                confidence=mode.confidence,
                top_positives=[item.finding for item in mode.positives[:3]],
                top_blockers=[item.finding for item in mode.blockers[:3]],
                next_actions=[item.action for item in mode.next_actions[:3]],
            )
            for mode in ranked_modes
        ],
    )


def evaluate_parcel(parcel_input: ParcelInput, modes: List[MODE_SLUG], include_report: bool, include_ai_summary: bool) -> Tuple[EvaluationResponse, Optional[ReportPayload]]:
    resolved = resolve_parcel(parcel_input)
    if resolved.parcel_frame is None:
        raise ValueError("; ".join(resolved.warnings))
    context = get_context(resolved.normalized_parcel.market)
    features = _build_feature_frame(resolved)
    features.loc[features.index[0], "geometry_source"] = resolved.normalized_parcel.geometry_source or ""
    row = features.iloc[0]
    shared_facts = _shared_facts_from_row(row)
    mode_evaluations = _build_mode_evaluations(row, modes, context)
    evaluation_id = "eval_{timestamp}_{digest}".format(
        timestamp=datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"),
        digest=sha1("{parcel}{market}".format(parcel=resolved.normalized_parcel.parcel_id or "", market=resolved.normalized_parcel.market or "").encode("utf-8")).hexdigest()[:8],
    )
    summary_status = "pending" if include_ai_summary else "not_requested"
    response = EvaluationResponse(
        evaluation_id=evaluation_id,
        normalized_parcel=resolved.normalized_parcel,
        shared_facts=shared_facts,
        mode_evaluations=sorted(mode_evaluations, key=lambda item: (item.disposition == "blocked", -item.fit_score)),
        executive_summary=ExecutiveSummary(status=summary_status),
        warnings=resolved.warnings,
    )
    report = _build_report(evaluation_id, resolved.normalized_parcel, shared_facts, response.mode_evaluations) if include_report else None
    if report is not None:
        response.report_id = report.report_id
    return response, report


def compare_modes(parcel_input: ParcelInput, modes: List[MODE_SLUG], include_report: bool, include_ai_summary: bool) -> Tuple[ModeComparisonResponse, EvaluationResponse, Optional[ReportPayload]]:
    evaluation, report = evaluate_parcel(parcel_input, modes, include_report, include_ai_summary)
    ranked = sorted(evaluation.mode_evaluations, key=lambda item: (item.disposition == "blocked", -item.fit_score, len(item.blockers)))
    recommended = None
    for candidate in ranked:
        if candidate.disposition != "blocked":
            recommended = candidate.mode
            break
    if recommended is None and ranked:
        recommended = ranked[0].mode
    comparison = ModeComparisonResponse(
        evaluation_id=evaluation.evaluation_id,
        report_id=evaluation.report_id,
        normalized_parcel=evaluation.normalized_parcel,
        shared_facts=evaluation.shared_facts,
        ranked_modes=ranked,
        recommended_mode=recommended,
        warnings=evaluation.warnings,
    )
    return comparison, evaluation, report
