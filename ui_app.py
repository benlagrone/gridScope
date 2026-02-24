#!/usr/bin/env python3
from __future__ import annotations

from dataclasses import asdict
import json
import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st
from sqlalchemy import func, select

from data_center_bird_dog.config import AppConfig, load_config
from data_center_bird_dog.persistence import initialize_database
from data_center_bird_dog.pipeline import run_pipeline


APP_TITLE = "GridScope 25MW Site Explorer"
DEFAULT_CONFIG = os.getenv("UI_DEFAULT_CONFIG", "config.real.tx.yaml")
TARGET_CAPACITY_MW = float(os.getenv("UI_TARGET_CAPACITY_MW", "25"))
DEFAULT_UTILITY_CAPACITY_PATH = os.getenv(
    "UI_UTILITY_CAPACITY_PATH",
    "real_outputs/utility_capacity_enrichment.csv",
)
PREFERRED_CONFIG_ORDER = [
    "config.real.tx.yaml",
    "config.tx.yaml",
    "config.real.tx.iah20mw.pdf.yaml",
    "config.real.tx.iah10mi.groupa.yaml",
    "config.real.tx.houston1h.yaml",
    "config.real.broad.yaml",
]

US_STATE_NAME_TO_CODE = {
    "alabama": "AL",
    "alaska": "AK",
    "arizona": "AZ",
    "arkansas": "AR",
    "california": "CA",
    "colorado": "CO",
    "connecticut": "CT",
    "delaware": "DE",
    "district of columbia": "DC",
    "florida": "FL",
    "georgia": "GA",
    "hawaii": "HI",
    "idaho": "ID",
    "illinois": "IL",
    "indiana": "IN",
    "iowa": "IA",
    "kansas": "KS",
    "kentucky": "KY",
    "louisiana": "LA",
    "maine": "ME",
    "maryland": "MD",
    "massachusetts": "MA",
    "michigan": "MI",
    "minnesota": "MN",
    "mississippi": "MS",
    "missouri": "MO",
    "montana": "MT",
    "nebraska": "NE",
    "nevada": "NV",
    "new hampshire": "NH",
    "new jersey": "NJ",
    "new mexico": "NM",
    "new york": "NY",
    "north carolina": "NC",
    "north dakota": "ND",
    "ohio": "OH",
    "oklahoma": "OK",
    "oregon": "OR",
    "pennsylvania": "PA",
    "rhode island": "RI",
    "south carolina": "SC",
    "south dakota": "SD",
    "tennessee": "TN",
    "texas": "TX",
    "utah": "UT",
    "vermont": "VT",
    "virginia": "VA",
    "washington": "WA",
    "west virginia": "WV",
    "wisconsin": "WI",
    "wyoming": "WY",
}


def _inject_styles(dark_mode: bool) -> None:
    if dark_mode:
        palette = {
            "ink": "#ebfff4",
            "ink_soft": "#a8d8c4",
            "panel": "rgba(17, 28, 24, 0.84)",
            "stroke": "#2f4d43",
            "accent": "#3dd8b8",
            "sidebar_bg": "linear-gradient(180deg, #081812 0%, #102920 100%)",
            "app_bg": """
              radial-gradient(circle at 85% -5%, rgba(56, 189, 248, 0.16), transparent 34%),
              radial-gradient(circle at 4% 18%, rgba(45, 212, 191, 0.17), transparent 31%),
              linear-gradient(180deg, #040c13 0%, #071017 100%)
            """,
            "hero_bg": "linear-gradient(130deg, rgba(13, 25, 22, 0.94) 0%, rgba(16, 33, 28, 0.90) 100%)",
            "chip_fg": "#dcfce7",
            "chip_bg": "rgba(26, 62, 49, 0.72)",
            "metric_border": "1px solid rgba(94, 181, 156, 0.30)",
            "metric_shadow": "0 10px 30px rgba(0, 0, 0, 0.28)",
            "line_color": [18, 37, 32],
            "map_style": "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
        }
    else:
        palette = {
            "ink": "#10211d",
            "ink_soft": "#24433d",
            "panel": "rgba(255, 255, 255, 0.9)",
            "stroke": "#d1e4db",
            "accent": "#0f766e",
            "sidebar_bg": "linear-gradient(180deg, #132721 0%, #1e3c33 100%)",
            "app_bg": """
              radial-gradient(circle at 88% -8%, rgba(194, 65, 12, 0.18), transparent 34%),
              radial-gradient(circle at 6% 18%, rgba(15, 118, 110, 0.20), transparent 30%),
              linear-gradient(180deg, #f8fcfa 0%, #eff6f2 100%)
            """,
            "hero_bg": "linear-gradient(130deg, rgba(255, 255, 255, 0.96) 0%, rgba(236, 248, 242, 0.9) 100%)",
            "chip_fg": "#fef9c3",
            "chip_bg": "rgba(14, 39, 31, 0.55)",
            "metric_border": "1px solid var(--stroke)",
            "metric_shadow": "0 4px 16px rgba(16, 33, 29, 0.05)",
            "line_color": [245, 249, 246],
            "map_style": "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
        }

    st.session_state["map_style"] = palette["map_style"]
    st.session_state["map_line_color"] = palette["line_color"]

    st.markdown(
        f"""
        <style>
          @import url("https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap");
          :root {{
            --ink: {palette["ink"]};
            --ink-soft: {palette["ink_soft"]};
            --panel: {palette["panel"]};
            --stroke: {palette["stroke"]};
            --accent: {palette["accent"]};
          }}
          [data-testid="stAppViewContainer"] {{
            background: {palette["app_bg"]};
          }}
          html, body, [class*="css"] {{
            font-family: "Space Grotesk", "Avenir Next", "Segoe UI", sans-serif;
            color: var(--ink);
          }}
          [data-testid="stSidebar"] {{
            background: {palette["sidebar_bg"]};
            border-right: 1px solid rgba(255, 255, 255, 0.14);
          }}
          [data-testid="stSidebar"] * {{
            color: #ecf8f3;
          }}
          .hero {{
            border: 1px solid var(--stroke);
            border-radius: 18px;
            padding: 1.2rem 1.2rem 1.0rem;
            margin: 0 0 1.0rem;
            background: {palette["hero_bg"]};
            box-shadow: 0 8px 30px rgba(25, 58, 49, 0.08);
          }}
          .hero h1 {{
            margin: 0;
            font-size: 1.95rem;
            line-height: 1.2;
            letter-spacing: 0.02em;
          }}
          .hero p {{
            margin: 0.35rem 0 0;
            color: var(--ink-soft);
            font-size: 0.98rem;
          }}
          [data-testid="stMetric"] {{
            border: {palette["metric_border"]};
            border-radius: 14px;
            background: var(--panel);
            padding: 0.2rem 0.3rem;
            box-shadow: {palette["metric_shadow"]};
          }}
          [data-testid="stMetricLabel"] p {{
            letter-spacing: 0.04em;
            text-transform: uppercase;
            font-size: 0.72rem;
          }}
          [data-testid="stMetricValue"] {{
            font-family: "IBM Plex Mono", monospace;
            color: var(--accent);
          }}
          .code-chip {{
            font-family: "IBM Plex Mono", monospace;
            color: {palette["chip_fg"]};
            background: {palette["chip_bg"]};
            border: 1px solid rgba(255, 255, 255, 0.16);
            border-radius: 10px;
            padding: 0.35rem 0.55rem;
            display: inline-block;
          }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def _discover_config_files() -> list[str]:
    return sorted(str(path) for path in Path(".").glob("config*.yaml"))


def _pick_default_config(config_files: list[str]) -> str:
    if not config_files:
        return "config.yaml"

    env_default = os.getenv("UI_DEFAULT_CONFIG", "").strip()
    if env_default and env_default in config_files:
        return env_default

    if DEFAULT_CONFIG in config_files:
        return DEFAULT_CONFIG

    latest_config: str | None = None
    latest_mtime = -1.0
    for candidate in config_files:
        try:
            cfg = load_config(candidate)
            ranked_path = Path(cfg.output.directory) / cfg.output.ranked_filename
            if ranked_path.exists():
                mtime = ranked_path.stat().st_mtime
                if mtime > latest_mtime:
                    latest_mtime = mtime
                    latest_config = candidate
        except Exception:
            continue
    if latest_config:
        return latest_config

    for preferred in PREFERRED_CONFIG_ORDER:
        if preferred in config_files:
            return preferred

    return config_files[0]


def _parse_state_codes(raw_state_codes: str) -> list[str]:
    tokens = raw_state_codes.replace(";", ",").split(",")
    normalized_codes: list[str] = []
    for raw_token in tokens:
        token = raw_token.strip()
        if not token:
            continue
        upper_token = token.upper()
        lowered = token.lower()
        if upper_token in US_STATE_NAME_TO_CODE.values():
            normalized_codes.append(upper_token)
            continue

        if lowered in US_STATE_NAME_TO_CODE:
            normalized_codes.append(US_STATE_NAME_TO_CODE[lowered])
            continue

        normalized_codes.append(upper_token)
    return sorted(set(normalized_codes))


def _resolve_output_paths(config: AppConfig) -> dict[str, Path]:
    output_dir = Path(config.output.directory)
    return {
        "ranked": output_dir / config.output.ranked_filename,
        "new": output_dir / config.output.new_filename,
        "dropped": output_dir / config.output.dropped_filename,
    }


def _score_series(df: pd.DataFrame) -> pd.Series:
    if "score" not in df.columns:
        return pd.Series(dtype=float)
    return pd.to_numeric(df["score"], errors="coerce")


def _first_existing_column(df: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    for name in candidates:
        if name in df.columns:
            return name
    return None


def _normalize_bool_series(series: pd.Series) -> pd.Series:
    if pd.api.types.is_bool_dtype(series):
        return series.fillna(False).astype(bool)

    normalized = series.fillna("").astype(str).str.strip().str.lower()
    truthy = {"1", "true", "t", "yes", "y", "confirmed", "pass", "passed"}
    falsey = {"0", "false", "f", "no", "n", "unconfirmed", "pending", "unknown", ""}
    parsed = normalized.map(lambda value: True if value in truthy else False if value in falsey else False)
    return parsed.astype(bool)


def _normalize_capacity_confidence_series(series: pd.Series) -> pd.Series:
    return (
        series.fillna("")
        .astype(str)
        .str.strip()
        .str.lower()
        .replace(
            {
                "manual": "utility_preliminary",
                "utility": "utility_preliminary",
                "confirmed": "utility_preliminary",
                "study": "interconnection_study",
                "public": "public_signal",
            }
        )
    )


def _utility_source_columns(df: pd.DataFrame) -> tuple[str | None, str | None]:
    capacity_col = _first_existing_column(
        df,
        (
            "capacity_confirmed_mw",
            "utility_capacity_mw",
            "confirmed_capacity_mw",
            "available_capacity_mw",
            "capacity_mw",
            "mw_capacity",
        ),
    )
    confirmed_col = _first_existing_column(
        df,
        (
            "utility_capacity_confirmed",
            "utility_confirmed",
            "capacity_confirmed",
            "power_capacity_confirmed",
            "utility_letter_received",
        ),
    )
    return capacity_col, confirmed_col


def _with_power_capacity_columns(df: pd.DataFrame, target_capacity_mw: float) -> pd.DataFrame:
    out = df.copy()
    if "power_basis" in out.columns:
        out["power_pathway_type"] = out["power_basis"].fillna("").astype(str).str.strip()
        out["power_pathway_type"] = out["power_pathway_type"].replace({"": "Power proxy (GIS)"})
    else:
        out["power_pathway_type"] = "Power proxy (GIS)"
    out["power_proxy_status"] = "Pass"
    out["target_capacity_mw"] = float(target_capacity_mw)

    capacity_col, confirmed_col = _utility_source_columns(out)
    if "capacity_confidence" in out.columns:
        out["capacity_confidence"] = _normalize_capacity_confidence_series(out["capacity_confidence"])
    else:
        out["capacity_confidence"] = ""
    out["capacity_confidence"] = out["capacity_confidence"].replace("", "proxy")

    if capacity_col:
        out["utility_capacity_mw"] = pd.to_numeric(out[capacity_col], errors="coerce")
    else:
        out["utility_capacity_mw"] = np.nan

    if confirmed_col:
        out["utility_capacity_confirmed"] = _normalize_bool_series(out[confirmed_col])
    else:
        out["utility_capacity_confirmed"] = out["utility_capacity_mw"].notna() & (
            out.get("capacity_confidence", pd.Series("", index=out.index, dtype="string")).isin(
                {"utility_preliminary", "interconnection_study", "utility", "study", "confirmed", "manual"}
            )
        )

    out["utility_capacity_confirmed"] = out["utility_capacity_confirmed"].fillna(False).astype(bool)
    out["utility_meets_target_mw"] = (
        out["utility_capacity_confirmed"] & out["utility_capacity_mw"].ge(float(target_capacity_mw))
    )
    out["utility_capacity_gap_mw"] = np.where(
        out["utility_capacity_mw"].notna(),
        np.maximum(0.0, float(target_capacity_mw) - out["utility_capacity_mw"]),
        np.nan,
    )

    cond_confirmed_meets = out["utility_meets_target_mw"]
    cond_confirmed_below = out["utility_capacity_confirmed"] & out["utility_capacity_mw"].notna() & ~cond_confirmed_meets
    cond_confirmed_missing = out["utility_capacity_confirmed"] & out["utility_capacity_mw"].isna()
    cond_unconfirmed_with_mw = (~out["utility_capacity_confirmed"]) & out["utility_capacity_mw"].notna()

    out["utility_capacity_status"] = np.select(
        [cond_confirmed_meets, cond_confirmed_below, cond_confirmed_missing, cond_unconfirmed_with_mw],
        [
            f"Confirmed >= {int(target_capacity_mw)}MW",
            f"Confirmed < {int(target_capacity_mw)}MW",
            "Confirmed (MW not provided)",
            "MW reported, not utility-confirmed",
        ],
        default="Not confirmed",
    )
    return out


def _parcel_table_column_config() -> dict[str, object]:
    return {
        "rank": st.column_config.NumberColumn(
            "Rank",
            help="Order within the current sorted view. 1 is highest-ranked in that view.",
            format="%d",
        ),
        "parcel_id": st.column_config.TextColumn(
            "Parcel ID",
            help="Unique parcel identifier from the source parcel GIS layer.",
        ),
        "owner_name": st.column_config.TextColumn(
            "Owner",
            help="Owner of record from parcel data. Use title search for legal ownership confirmation.",
        ),
        "acreage": st.column_config.NumberColumn(
            "Acreage",
            help="Parcel area in acres from the parcel layer attributes.",
            format="%.2f",
        ),
        "zoning": st.column_config.TextColumn(
            "Zoning",
            help="Zoning text from source data when available; may be blank if source does not provide it.",
        ),
        "distance_transmission_m": st.column_config.NumberColumn(
            "Transmission Dist (m)",
            help="Distance from parcel centroid to nearest qualifying transmission line, in meters.",
            format="%.0f",
        ),
        "distance_power_m": st.column_config.NumberColumn(
            "Power Dist (m)",
            help="Primary power proxy distance used for scoring (substation preferred, transmission fallback).",
            format="%.0f",
        ),
        "distance_fiber_m": st.column_config.NumberColumn(
            "Fiber Dist (m)",
            help="Distance from parcel centroid to nearest fiber line, in meters.",
            format="%.0f",
        ),
        "distance_substation_m": st.column_config.NumberColumn(
            "Substation Dist (m)",
            help="Distance from parcel centroid to nearest substation, in meters. Blank when no substation layer is configured.",
            format="%.0f",
        ),
        "nearest_substation_id": st.column_config.TextColumn(
            "Nearest Substation",
            help="Identifier/name of nearest substation from the configured substation layer.",
        ),
        "nearest_substation_kv": st.column_config.NumberColumn(
            "Substation Voltage (kV)",
            help="Voltage class from the nearest substation record, when available.",
            format="%.1f",
        ),
        "substation_tier": st.column_config.TextColumn(
            "Substation Tier",
            help="Tier classification from nearest substation voltage: EHV, HV, or Distribution.",
        ),
        "substation_density_count": st.column_config.NumberColumn(
            "Substation Density (2km)",
            help="Count of substations within 2km of parcel centroid.",
            format="%d",
        ),
        "nearby_ehv_corridor_count": st.column_config.NumberColumn(
            "Nearby EHV Corridors (1km)",
            help="Count of nearby transmission corridors at or above EHV threshold within topology radius.",
            format="%d",
        ),
        "substation_strength_score": st.column_config.NumberColumn(
            "Substation Strength Score",
            help="Composite 0-100 strength metric from voltage, proximity, topology, density, upgrades, and congestion.",
            format="%.0f",
        ),
        "substation_strength_tier": st.column_config.TextColumn(
            "Substation Strength Tier",
            help="Categorical strength tier: EHV_NODE, HV_NODE, or WEAK_NODE.",
        ),
        "substation_strength_reason": st.column_config.TextColumn(
            "Substation Strength Reason",
            help="Debug summary of the signals used to compute substation strength.",
        ),
        "inferred_mw_band": st.column_config.TextColumn(
            "MW Likelihood (inferred)",
            help="Heuristic MW likelihood class from proxy signals (HIGH/MEDIUM/LOW).",
        ),
        "inferred_mw_estimated_range_mw": st.column_config.TextColumn(
            "Estimated MW Range (heuristic)",
            help="Heuristic range based on inference band. Not utility-confirmed MW.",
        ),
        "inferred_mw_confidence": st.column_config.TextColumn(
            "Inference Confidence",
            help="Signal confidence for inferred MW likelihood (weak/moderate/strong).",
        ),
        "inferred_mw_score": st.column_config.NumberColumn(
            "Inferred MW Score",
            help="Heuristic inference score on a 0-50 scale used to assign MW likelihood bands.",
            format="%.0f",
        ),
        "inferred_mw_reason": st.column_config.TextColumn(
            "Inferred MW Reason",
            help="Debug summary of key inference signals used for MW likelihood banding.",
        ),
        "regional_pending_mw": st.column_config.NumberColumn(
            "Regional Pending MW",
            help="Sum of active ERCOT large-load requests within configured radius.",
            format="%.1f",
        ),
        "substation_upgrade_mva": st.column_config.NumberColumn(
            "Substation Upgrade (MVA)",
            help="Planned transmission/substation expansion magnitude from PUCT project data.",
            format="%.1f",
        ),
        "substation_upgrade_year": st.column_config.NumberColumn(
            "Planned Upgrade Year",
            help="Earliest planned in-service year for nearby substation upgrades.",
            format="%.0f",
        ),
        "distance_backbone_m": st.column_config.NumberColumn(
            "Distance to ERCOT Backbone (m)",
            help="Distance from parcel centroid to nearest ERCOT backbone corridor geometry.",
            format="%.0f",
        ),
        "floodplain_overlap_pct": st.column_config.NumberColumn(
            "Flood Overlap (%)",
            help="Percent of parcel area overlapping the configured floodplain exclusion geometry.",
            format="%.2f",
        ),
        "largest_fragment_ratio": st.column_config.NumberColumn(
            "Contiguity Ratio",
            help="Largest polygon fragment area divided by total parcel area. Higher means more contiguous land.",
            format="%.3f",
        ),
        "within_water_district": st.column_config.CheckboxColumn(
            "Within Water District",
            help="True if parcel intersects a configured water district polygon.",
        ),
        "power_score": st.column_config.NumberColumn(
            "Power Score",
            help="Score contribution from primary power distance proxy (substation preferred, transmission fallback).",
            format="%.0f",
        ),
        "power_pathway_type": st.column_config.TextColumn(
            "Power Basis",
            help="How power suitability was determined. Current engine is GIS proxy, not utility interconnection confirmation.",
        ),
        "power_proxy_status": st.column_config.TextColumn(
            "Proxy Status",
            help="Proxy screening result from spatial thresholds (voltage and distance).",
        ),
        "target_capacity_mw": st.column_config.NumberColumn(
            "Target MW",
            help="Target utility capacity requirement used for status labeling.",
            format="%.0f",
        ),
        "utility_capacity_mw": st.column_config.NumberColumn(
            "Utility Capacity (MW)",
            help="Utility-provided available/confirmed megawatts when present in source data.",
            format="%.1f",
        ),
        "utility_name": st.column_config.TextColumn(
            "Utility Name",
            help="Utility/TSP associated with the parcel capacity record.",
        ),
        "capacity_confidence": st.column_config.TextColumn(
            "Capacity Confidence",
            help="Confidence level for capacity data (for example proxy, utility, study).",
        ),
        "capacity_source": st.column_config.TextColumn(
            "Capacity Source",
            help="Source note for capacity value (email, study, portal, or proxy inference).",
        ),
        "delivery_timeline_years": st.column_config.NumberColumn(
            "Delivery Timeline (yrs)",
            help="Estimated timeline to deliver requested capacity, in years, when available.",
            format="%.1f",
        ),
        "estimated_delivery_year": st.column_config.NumberColumn(
            "Estimated Delivery Year",
            help="Estimated in-service year for utility-deliverable capacity.",
            format="%.0f",
        ),
        "upgrade_required": st.column_config.TextColumn(
            "Upgrade Required",
            help="Utility indication that upgrades are required (`Y`/`N`).",
        ),
        "utility_capacity_confirmed": st.column_config.CheckboxColumn(
            "Utility Confirmed",
            help="True only when a utility confirmation flag is present and true in source data.",
        ),
        "utility_meets_target_mw": st.column_config.CheckboxColumn(
            "Meets Target MW",
            help="True when utility-confirmed capacity is at or above target MW.",
        ),
        "utility_capacity_gap_mw": st.column_config.NumberColumn(
            "MW Gap to Target",
            help="How many MW short of target, based on reported utility capacity. 0 means at/above target.",
            format="%.1f",
        ),
        "utility_capacity_status": st.column_config.TextColumn(
            "Utility Capacity Status",
            help="Capacity confirmation status. Distinguishes GIS proxy from true utility-confirmed deliverability.",
        ),
        "utility_overlay_match": st.column_config.CheckboxColumn(
            "Utility Data Match",
            help="True when this parcel matched a row from the utility capacity overlay CSV by parcel_id.",
        ),
        "fiber_score": st.column_config.NumberColumn(
            "Fiber Score",
            help="Score contribution from fiber proximity.",
            format="%.0f",
        ),
        "acreage_score": st.column_config.NumberColumn(
            "Acreage Score",
            help="Score contribution based on acreage fit to configured target range.",
            format="%.0f",
        ),
        "water_score": st.column_config.NumberColumn(
            "Water Score",
            help="Score contribution for water district inclusion.",
            format="%.0f",
        ),
        "floodplain_score": st.column_config.NumberColumn(
            "Flood Score",
            help="Score contribution based on floodplain overlap.",
            format="%.0f",
        ),
        "substation_voltage_score": st.column_config.NumberColumn(
            "Voltage Bonus",
            help="Score adjustment based on nearest substation voltage class.",
            format="%.0f",
        ),
        "substation_density_score": st.column_config.NumberColumn(
            "Cluster Score",
            help="Score bonus based on substation density within 2km.",
            format="%.0f",
        ),
        "topology_score": st.column_config.NumberColumn(
            "Topology Score",
            help="Score bonus from nearby EHV corridor topology strength.",
            format="%.0f",
        ),
        "congestion_score": st.column_config.NumberColumn(
            "Congestion Score",
            help="Penalty based on regional pending MW from ERCOT large-load queue.",
            format="%.0f",
        ),
        "substation_tier_score": st.column_config.NumberColumn(
            "Tier Score",
            help="Voltage tier score: EHV/HV bonus or distribution penalty.",
            format="%.0f",
        ),
        "substation_upgrade_score": st.column_config.NumberColumn(
            "Upgrade Score",
            help="Future-capacity score bonus from near-term and high-MVA planned upgrades.",
            format="%.0f",
        ),
        "backbone_score": st.column_config.NumberColumn(
            "Backbone Score",
            help="Score bonus for proximity to ERCOT backbone corridors.",
            format="%.0f",
        ),
        "score": st.column_config.NumberColumn(
            "Total Score",
            help="Total parcel score (0-100) from configured scoring weights.",
            format="%.0f",
        ),
        "run_timestamp": st.column_config.TextColumn(
            "Run Timestamp",
            help="UTC timestamp for the pipeline run that produced this row.",
        ),
        "lat": st.column_config.NumberColumn(
            "Latitude",
            help="Representative map point latitude for the parcel.",
            format="%.6f",
        ),
        "lon": st.column_config.NumberColumn(
            "Longitude",
            help="Representative map point longitude for the parcel.",
            format="%.6f",
        ),
    }


@st.cache_data(show_spinner=False)
def _read_csv(path: str) -> pd.DataFrame:
    file_path = Path(path)
    if not file_path.exists():
        return pd.DataFrame()
    return pd.read_csv(
        file_path,
        converters={
            # Preserve leading zeros for parcel IDs so geometry joins and detail views remain stable.
            "parcel_id": lambda value: str(value).strip(),
        },
    )


@st.cache_data(show_spinner=False)
def _load_outputs(
    ranked_path: str,
    new_path: str,
    dropped_path: str,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    return _read_csv(ranked_path), _read_csv(new_path), _read_csv(dropped_path)


@st.cache_data(show_spinner=False)
def _load_utility_overlay(path: str) -> pd.DataFrame:
    normalized_path = path.strip()
    if not normalized_path:
        return pd.DataFrame()

    overlay = _read_csv(normalized_path)
    if overlay.empty:
        return overlay

    parcel_col = _first_existing_column(
        overlay,
        (
            "parcel_id",
            "PARCEL_ID",
            "Parcel_ID",
            "ParcelId",
            "parcelid",
            "Prop_ID",
            "HCAD_NUM",
        ),
    )
    if not parcel_col:
        return pd.DataFrame()

    out = overlay.copy()
    if parcel_col != "parcel_id":
        out = out.rename(columns={parcel_col: "parcel_id"})
    out["parcel_id"] = out["parcel_id"].astype(str).str.strip()
    out = out.loc[out["parcel_id"].ne("")].copy()
    out = out.drop_duplicates(subset=["parcel_id"], keep="last")
    return out.reset_index(drop=True)


def _is_template_csv_path(path: str) -> bool:
    normalized = (path or "").strip()
    if not normalized:
        return False
    name = Path(normalized).name.lower()
    return name.endswith(".template.csv")


def _merge_utility_overlay(base_df: pd.DataFrame, overlay_df: pd.DataFrame) -> pd.DataFrame:
    out = base_df.copy()
    if out.empty:
        out["utility_overlay_match"] = False
        return out

    if "parcel_id" not in out.columns:
        out["utility_overlay_match"] = False
        return out

    out["parcel_id"] = out["parcel_id"].astype(str).str.strip()
    if overlay_df.empty or "parcel_id" not in overlay_df.columns:
        out["utility_overlay_match"] = False
        return out

    overlay = overlay_df.copy()
    overlay["parcel_id"] = overlay["parcel_id"].astype(str).str.strip()
    overlay = overlay.loc[overlay["parcel_id"].ne("")].copy()
    if overlay.empty:
        out["utility_overlay_match"] = False
        return out

    overlay_cols = [col for col in overlay.columns if col != "parcel_id"]
    merged = out.merge(overlay, on="parcel_id", how="left", suffixes=("", "_utility_overlay"))
    if overlay_cols:
        merged["utility_overlay_match"] = merged[overlay_cols].notna().any(axis=1)
    else:
        merged["utility_overlay_match"] = merged["parcel_id"].isin(set(overlay["parcel_id"]))
    return merged


def _build_view_df(
    ranked_df: pd.DataFrame,
    overlay_df: pd.DataFrame,
    *,
    capacity_first: bool,
    confidence_only: bool,
    mw_likely_high_only: bool,
    mw_likely_high_medium: bool,
    min_substation_strength_score: int,
    exclude_upgrade_required: bool,
    delivery_within_years: int | None,
    min_score: int,
    min_acreage: float | None,
    owner_contains: str,
    rows_limit: int | None,
    target_capacity_mw: float,
) -> pd.DataFrame:
    if ranked_df.empty:
        return pd.DataFrame()

    view = _merge_utility_overlay(ranked_df, overlay_df)
    view = _with_power_capacity_columns(view, target_capacity_mw=target_capacity_mw)
    view["score"] = _score_series(view).fillna(0)
    view["acreage"] = pd.to_numeric(
        view.get("acreage", pd.Series(np.nan, index=view.index)),
        errors="coerce",
    )

    capacity_col = _first_existing_column(
        view,
        (
            "utility_capacity_mw",
            "capacity_confirmed_mw",
            "Utility Capacity (MW)",
        ),
    )
    if capacity_col:
        view["_capacity_filter_mw"] = pd.to_numeric(view[capacity_col], errors="coerce")
    else:
        view["_capacity_filter_mw"] = np.nan

    if "capacity_confidence" in view.columns:
        view["_capacity_confidence_norm"] = _normalize_capacity_confidence_series(view["capacity_confidence"])
    else:
        view["_capacity_confidence_norm"] = ""
    view["_inferred_mw_band_norm"] = (
        view.get("inferred_mw_band", pd.Series("", index=view.index))
        .fillna("")
        .astype(str)
        .str.strip()
        .str.upper()
    )
    view["substation_strength_score"] = pd.to_numeric(
        view.get("substation_strength_score", pd.Series(np.nan, index=view.index)),
        errors="coerce",
    ).fillna(0)
    if "upgrade_required" in view.columns:
        view["_upgrade_required_norm"] = (
            view["upgrade_required"].fillna("").astype(str).str.strip().str.lower()
        )
    else:
        view["_upgrade_required_norm"] = ""
    view["_estimated_delivery_year"] = pd.to_numeric(
        view.get("estimated_delivery_year", pd.Series(np.nan, index=view.index)),
        errors="coerce",
    )
    view["_delivery_timeline_years"] = pd.to_numeric(
        view.get("delivery_timeline_years", pd.Series(np.nan, index=view.index)),
        errors="coerce",
    )

    filtered = view.loc[view["score"] >= int(min_score)].copy()

    if min_acreage is not None:
        filtered = filtered.loc[filtered["acreage"].fillna(-np.inf) >= float(min_acreage)].copy()

    owner_text = (owner_contains or "").strip()
    if owner_text:
        if "owner_name" in filtered.columns:
            filtered = filtered.loc[
                filtered["owner_name"].fillna("").astype(str).str.contains(
                    owner_text,
                    case=False,
                    regex=False,
                )
            ].copy()
        else:
            filtered = filtered.iloc[0:0].copy()

    if confidence_only:
        filtered = filtered.loc[
            filtered["_capacity_confidence_norm"].isin(
                ["utility_preliminary", "interconnection_study"]
            )
        ].copy()

    if capacity_first:
        filtered = filtered.loc[
            filtered["_capacity_filter_mw"].ge(float(target_capacity_mw))
            & filtered["_capacity_confidence_norm"].isin(
                ["utility_preliminary", "interconnection_study"]
            )
        ].copy()

    if mw_likely_high_only:
        filtered = filtered.loc[filtered["_inferred_mw_band_norm"].eq("HIGH")].copy()
    elif mw_likely_high_medium:
        filtered = filtered.loc[
            filtered["_inferred_mw_band_norm"].isin(["HIGH", "MEDIUM"])
        ].copy()

    if min_substation_strength_score > 0:
        filtered = filtered.loc[
            pd.to_numeric(filtered["substation_strength_score"], errors="coerce").fillna(0)
            >= int(min_substation_strength_score)
        ].copy()

    if exclude_upgrade_required:
        filtered = filtered.loc[
            ~filtered["_upgrade_required_norm"].isin(
                ["y", "yes", "true", "required", "upgrade required"]
            )
        ].copy()

    if delivery_within_years is not None:
        current_year = pd.Timestamp.utcnow().year
        max_year = current_year + int(delivery_within_years)
        delivery_match = (
            filtered["_estimated_delivery_year"].notna()
            & filtered["_estimated_delivery_year"].le(max_year)
        ) | (
            filtered["_delivery_timeline_years"].notna()
            & filtered["_delivery_timeline_years"].le(float(delivery_within_years))
        )
        filtered = filtered.loc[delivery_match].copy()

    for numeric_col in (
        "distance_power_m",
        "distance_transmission_m",
        "distance_substation_m",
        "distance_backbone_m",
        "distance_fiber_m",
    ):
        if numeric_col in filtered.columns:
            filtered[numeric_col] = pd.to_numeric(filtered[numeric_col], errors="coerce")
    if "distance_power_m" not in filtered.columns:
        filtered["distance_power_m"] = pd.to_numeric(
            filtered.get("distance_transmission_m", pd.Series(np.inf, index=filtered.index)),
            errors="coerce",
        ).fillna(np.inf)
    if "distance_fiber_m" not in filtered.columns:
        filtered["distance_fiber_m"] = np.inf
    if "substation_density_count" in filtered.columns:
        filtered["substation_density_count"] = (
            pd.to_numeric(filtered["substation_density_count"], errors="coerce").fillna(0).astype(int)
        )
    else:
        filtered["substation_density_count"] = 0

    filtered["acreage_delta"] = (filtered["acreage"] - 30.0).abs()
    filtered = filtered.sort_values(
        ["score", "distance_power_m", "distance_fiber_m", "acreage_delta", "parcel_id"],
        ascending=[False, True, True, True, True],
    ).reset_index(drop=True)

    if rows_limit is not None:
        filtered = filtered.head(int(rows_limit)).copy()
    return filtered


@st.cache_data(show_spinner=False)
def _load_parcel_geometries(parcels_path: str, parcel_id_field: str) -> gpd.GeoDataFrame:
    parcels = gpd.read_file(parcels_path)
    if parcel_id_field not in parcels.columns:
        return gpd.GeoDataFrame()
    if parcels.crs is None:
        return gpd.GeoDataFrame()
    out = parcels.rename(columns={parcel_id_field: "parcel_id"})[["parcel_id", "geometry"]].copy()
    out["parcel_id"] = out["parcel_id"].astype(str)
    out = out.loc[out.geometry.notna() & ~out.geometry.is_empty].copy()
    return out.reset_index(drop=True)


def _build_map_points_from_view(
    view_df: pd.DataFrame,
    *,
    parcels_path: str,
    parcel_id_field: str,
    top_n: int,
) -> pd.DataFrame:
    if view_df.empty or "parcel_id" not in view_df.columns:
        return pd.DataFrame()

    top_view = view_df.head(int(top_n)).copy()
    if top_view.empty:
        return pd.DataFrame()
    top_view["rank"] = np.arange(1, len(top_view) + 1)

    detail_cols = [
        "parcel_id",
        "rank",
        "score",
        "owner_name",
        "acreage",
        "power_pathway_type",
        "power_proxy_status",
        "utility_capacity_status",
        "utility_capacity_mw",
        "utility_capacity_confirmed",
        "utility_meets_target_mw",
        "utility_overlay_match",
        "inferred_mw_band",
        "inferred_mw_score",
        "inferred_mw_confidence",
        "inferred_mw_estimated_range_mw",
        "inferred_mw_reason",
        "substation_strength_score",
        "substation_strength_tier",
        "substation_strength_reason",
        "capacity_confidence",
        "estimated_delivery_year",
        "upgrade_required",
        "nearest_substation_id",
        "nearest_substation_kv",
        "substation_tier",
        "substation_density_count",
        "nearby_ehv_corridor_count",
        "regional_pending_mw",
        "substation_upgrade_mva",
        "substation_upgrade_year",
        "distance_power_m",
        "distance_transmission_m",
        "distance_substation_m",
        "distance_backbone_m",
        "distance_fiber_m",
        "floodplain_overlap_pct",
        "within_water_district",
    ]
    for col in detail_cols:
        if col not in top_view.columns:
            top_view[col] = pd.NA
    top_view = top_view[detail_cols]

    parcels = _load_parcel_geometries(parcels_path, parcel_id_field)
    if parcels.empty:
        return pd.DataFrame()

    merged = parcels.merge(top_view, on="parcel_id", how="inner")
    if merged.empty:
        return pd.DataFrame()

    points = gpd.GeoDataFrame(merged, geometry="geometry", crs=parcels.crs)
    if points.crs.is_geographic:
        points = points.to_crs("EPSG:3857")
    points["geometry"] = points.geometry.representative_point()
    points = points.to_crs("EPSG:4326")

    points["lon"] = points.geometry.x
    points["lat"] = points.geometry.y
    points["radius_m"] = 120.0 + (points["score"] * 8.0)
    band = points.get("inferred_mw_band", pd.Series("LOW", index=points.index)).fillna("LOW").astype(str).str.upper()
    points["fill_r"] = np.select(
        [
            band.eq("HIGH"),
            band.eq("MEDIUM"),
        ],
        [28, 234],
        default=140,
    ).astype(int)
    points["fill_g"] = np.select(
        [
            band.eq("HIGH"),
            band.eq("MEDIUM"),
        ],
        [170, 179],
        default=148,
    ).astype(int)
    points["fill_b"] = np.select(
        [
            band.eq("HIGH"),
            band.eq("MEDIUM"),
        ],
        [96, 8],
        default=166,
    ).astype(int)

    return points[
        [
            "parcel_id",
            "rank",
            "score",
            "owner_name",
            "acreage",
            "power_pathway_type",
            "power_proxy_status",
            "utility_capacity_status",
            "utility_capacity_mw",
            "utility_capacity_confirmed",
            "utility_meets_target_mw",
            "utility_overlay_match",
            "inferred_mw_band",
            "inferred_mw_score",
            "inferred_mw_confidence",
            "inferred_mw_estimated_range_mw",
            "inferred_mw_reason",
            "substation_strength_score",
            "substation_strength_tier",
            "substation_strength_reason",
            "capacity_confidence",
            "estimated_delivery_year",
            "upgrade_required",
            "nearest_substation_id",
            "nearest_substation_kv",
            "substation_tier",
            "substation_density_count",
            "nearby_ehv_corridor_count",
            "regional_pending_mw",
            "substation_upgrade_mva",
            "substation_upgrade_year",
            "distance_power_m",
            "distance_transmission_m",
            "distance_substation_m",
            "distance_backbone_m",
            "distance_fiber_m",
            "floodplain_overlap_pct",
            "within_water_district",
            "lat",
            "lon",
            "radius_m",
            "fill_r",
            "fill_g",
            "fill_b",
        ]
    ].sort_values("rank", ascending=True).reset_index(drop=True)


@st.cache_data(show_spinner=False)
def _load_run_history(
    db_url: str,
    parcels_table_name: str,
    runs_table_name: str,
) -> pd.DataFrame:
    engine, tables = initialize_database(
        db_url=db_url,
        parcels_table_name=parcels_table_name,
        runs_table_name=runs_table_name,
    )
    runs_query = (
        select(
            tables.runs.c.run_timestamp.label("run_timestamp"),
            tables.runs.c.qualifying_count.label("qualifying_count"),
        )
        .order_by(tables.runs.c.run_timestamp.desc())
        .limit(250)
    )
    runs_df = pd.read_sql(runs_query, engine)
    if runs_df.empty:
        return runs_df

    score_query = select(
        tables.parcels.c.run_timestamp.label("run_timestamp"),
        func.max(tables.parcels.c.score).label("top_score"),
    ).group_by(tables.parcels.c.run_timestamp)
    score_df = pd.read_sql(score_query, engine)

    history = runs_df.merge(score_df, on="run_timestamp", how="left")
    history["top_score"] = pd.to_numeric(history["top_score"], errors="coerce").fillna(0).astype(int)
    return history.sort_values("run_timestamp", ascending=False).reset_index(drop=True)


def _render_header(config_path: str) -> None:
    st.markdown(
        f"""
        <div class="hero">
          <h1>{APP_TITLE}</h1>
          <p>Deterministic parcel screening and scoring dashboard with one-click execution.</p>
          <p><span class="code-chip">Config: {config_path}</span></p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_metrics(
    ranked_df: pd.DataFrame,
    new_df: pd.DataFrame,
    dropped_df: pd.DataFrame,
) -> None:
    ranked_count = int(len(ranked_df))
    new_count = int(len(new_df))
    dropped_count = int(len(dropped_df))
    scores = _score_series(ranked_df)
    valid_scores = scores.dropna()
    top_score = int(valid_scores.max()) if not valid_scores.empty else 0
    avg_score = float(valid_scores.mean()) if not valid_scores.empty else 0.0

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Qualified Parcels", f"{ranked_count:,}")
    col2.metric("Top Score", f"{top_score}")
    col3.metric("Average Score", f"{avg_score:.1f}")
    col4.metric("New / Dropped", f"{new_count} / {dropped_count}")


def _build_map(map_df: pd.DataFrame) -> pdk.Deck:
    view_state = pdk.ViewState(
        latitude=float(map_df["lat"].mean()),
        longitude=float(map_df["lon"].mean()),
        zoom=7,
        pitch=22,
        bearing=8,
    )
    layer = pdk.Layer(
        "ScatterplotLayer",
        data=map_df,
        id="ranked-parcels",
        get_position="[lon, lat]",
        get_fill_color="[fill_r, fill_g, fill_b]",
        get_radius="radius_m",
        pickable=True,
        auto_highlight=True,
        stroked=True,
        get_line_color=st.session_state.get("map_line_color", [245, 249, 246]),
        line_width_min_pixels=1,
        opacity=0.78,
    )
    return pdk.Deck(
        layers=[layer],
        initial_view_state=view_state,
        map_style=st.session_state.get(
            "map_style",
            "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
        ),
        tooltip={
            "html": (
                "<b>Rank:</b> {rank}<br/>"
                "<b>Parcel:</b> {parcel_id}<br/>"
                "<b>Owner:</b> {owner_name}<br/>"
                "<b>Score:</b> {score}<br/>"
                "<b>Acreage:</b> {acreage}<br/>"
                "<b>MW Likelihood (inferred):</b> {inferred_mw_band}<br/>"
                "<b>Estimated Range (heuristic):</b> {inferred_mw_estimated_range_mw}<br/>"
                "<b>Inference Confidence:</b> {inferred_mw_confidence}<br/>"
                "<b>Substation Strength:</b> {substation_strength_score} ({substation_strength_tier})<br/>"
                "<b>Power Basis:</b> {power_pathway_type}<br/>"
                "<b>Nearest Substation:</b> {nearest_substation_id}<br/>"
                "<b>Substation kV:</b> {nearest_substation_kv}<br/>"
                "<b>Substation Dist (m):</b> {distance_substation_m}<br/>"
                "<b>Substation Density (2km):</b> {substation_density_count}<br/>"
                "<b>Nearby EHV Corridors (1km):</b> {nearby_ehv_corridor_count}<br/>"
                "<b>Regional Pending MW:</b> {regional_pending_mw}<br/>"
                "<b>Planned Upgrade Year:</b> {substation_upgrade_year}<br/>"
                "<b>Planned Upgrade MVA:</b> {substation_upgrade_mva}<br/>"
                "<b>Confirmed Capacity MW:</b> {utility_capacity_mw}<br/>"
                "<b>Backbone Dist (m):</b> {distance_backbone_m}<br/>"
                "<b>Utility:</b> {utility_capacity_status}"
            )
        },
    )


def main() -> None:
    st.set_page_config(
        page_title=APP_TITLE,
        layout="wide",
        initial_sidebar_state="expanded",
    )
    dark_mode = st.sidebar.toggle("Dark mode", value=True)
    _inject_styles(dark_mode)

    config_files = _discover_config_files()
    if config_files:
        auto_default = _pick_default_config(config_files)
        if (
            "selected_config_path" not in st.session_state
            or st.session_state["selected_config_path"] not in config_files
        ):
            st.session_state["selected_config_path"] = auto_default
        elif (
            st.session_state["selected_config_path"]
            in {
                "config.real.broad.yaml",
                "config.real.tx.houston1h.yaml",
                "config.real.tx.iah10mi.groupa.yaml",
                "config.real.tx.iah20mw.pdf.yaml",
            }
            and auto_default == "config.real.tx.yaml"
        ):
            # One-time migration to Dallas TX default.
            st.session_state["selected_config_path"] = auto_default

        chosen_config = st.sidebar.selectbox(
            "Config File",
            options=config_files,
            index=config_files.index(st.session_state["selected_config_path"]),
        )
        st.session_state["selected_config_path"] = chosen_config
        config_path = chosen_config
        st.sidebar.caption(f"Auto default: `{auto_default}`")
    else:
        config_path = st.sidebar.text_input("Config File", value="config.yaml")

    log_level = st.sidebar.selectbox(
        "Log Level",
        options=["INFO", "DEBUG", "WARNING", "ERROR"],
        index=0,
    )
    state_override_text = st.sidebar.text_input(
        "State Override",
        value="",
        help="Optional comma-separated states. Example: OR,WA,ID",
    )
    utility_overlay_path = st.sidebar.text_input(
        "Utility Capacity CSV",
        value=DEFAULT_UTILITY_CAPACITY_PATH,
        help=(
            "Optional parcel-level utility confirmation file. Must include parcel_id (or Prop_ID/HCAD_NUM), "
            "plus MW and/or confirmation columns."
        ),
    )
    run_now = st.sidebar.button("Run Pipeline", type="primary", use_container_width=True)
    refresh_outputs = st.sidebar.button("Refresh Outputs", use_container_width=True)

    if refresh_outputs:
        st.cache_data.clear()

    _render_header(config_path)

    try:
        config = load_config(config_path)
    except Exception as exc:  # noqa: BLE001
        st.error(f"Failed to load config `{config_path}`: {exc}")
        st.stop()

    if run_now:
        state_codes = _parse_state_codes(state_override_text)
        with st.spinner("Running spatial scoring pipeline..."):
            try:
                result = run_pipeline(
                    config_path=config_path,
                    log_level=log_level,
                    state_codes_override=state_codes or None,
                )
                st.session_state["last_run_result"] = result.to_dict()
                st.session_state["last_run_error"] = ""
                st.cache_data.clear()
                st.success("Pipeline completed successfully.")
            except Exception as exc:  # noqa: BLE001
                st.session_state["last_run_error"] = str(exc)
                st.error(f"Pipeline failed: {exc}")

    if st.session_state.get("last_run_error"):
        st.warning(st.session_state["last_run_error"])

    if st.session_state.get("last_run_result"):
        st.caption("Last pipeline run result")
        st.json(st.session_state["last_run_result"])

    output_paths = _resolve_output_paths(config)
    preferred_overlay_path = (
        Path(config.output.directory)
        / f"utility_capacity_enrichment_{Path(config.output.ranked_filename).stem}.csv"
    )
    if (
        (not utility_overlay_path.strip() or utility_overlay_path.strip() == DEFAULT_UTILITY_CAPACITY_PATH)
        and preferred_overlay_path.exists()
    ):
        utility_overlay_path = str(preferred_overlay_path)
    elif _is_template_csv_path(utility_overlay_path):
        fallback_path = None
        if preferred_overlay_path.exists():
            fallback_path = preferred_overlay_path
        else:
            default_overlay_path = Path(DEFAULT_UTILITY_CAPACITY_PATH)
            if default_overlay_path.exists():
                fallback_path = default_overlay_path
        if fallback_path is not None:
            st.warning(
                "Template utility CSV paths are for schema only and are ignored in live screening. "
                f"Using `{fallback_path}` instead."
            )
            utility_overlay_path = str(fallback_path)
        else:
            st.warning(
                "Template utility CSV paths are for schema only and are ignored in live screening. "
                "No generated utility overlay file was found."
            )
            utility_overlay_path = ""

    ranked_df, new_df, dropped_df = _load_outputs(
        ranked_path=str(output_paths["ranked"]),
        new_path=str(output_paths["new"]),
        dropped_path=str(output_paths["dropped"]),
    )
    ranked_raw_df = ranked_df.copy()
    utility_overlay_df = _load_utility_overlay(utility_overlay_path)
    ranked_for_overlay = _merge_utility_overlay(ranked_raw_df, utility_overlay_df)
    new_df = _merge_utility_overlay(new_df, utility_overlay_df)
    dropped_df = _merge_utility_overlay(dropped_df, utility_overlay_df)
    capacity_col, confirmed_col = _utility_source_columns(ranked_for_overlay)
    has_utility_capacity_inputs = bool(capacity_col or confirmed_col)
    utility_matches = int(
        ranked_for_overlay.get("utility_overlay_match", pd.Series(dtype=bool)).fillna(False).sum()
    )
    ranked_df = _with_power_capacity_columns(ranked_for_overlay, target_capacity_mw=TARGET_CAPACITY_MW)
    new_df = _with_power_capacity_columns(new_df, target_capacity_mw=TARGET_CAPACITY_MW)
    dropped_df = _with_power_capacity_columns(dropped_df, target_capacity_mw=TARGET_CAPACITY_MW)
    parcel_column_config = _parcel_table_column_config()
    _render_metrics(ranked_df, new_df, dropped_df)

    tab_ranked, tab_new, tab_dropped, tab_map, tab_history, tab_config = st.tabs(
        ["Ranked", "New", "Dropped", "Map", "Run History", "Config"]
    )
    ranked_filtered_view = pd.DataFrame()
    capacity_first_only = False
    confidence_filter_only = False
    mw_likely_high_only = False
    mw_likely_high_medium = False
    min_substation_strength_score = 0
    exclude_upgrade_required = False
    delivery_within_3_years = False
    min_score = 0
    min_acreage = 0.0
    owner_query = ""
    row_limit = 200

    with tab_ranked:
        if ranked_df.empty:
            st.info(f"No ranked output found at `{output_paths['ranked']}`.")
        else:
            ranked_view = ranked_df.copy()
            if utility_overlay_path.strip():
                overlay_file = Path(utility_overlay_path.strip())
                if utility_overlay_df.empty:
                    if overlay_file.exists():
                        st.warning(
                            "Utility overlay loaded but no usable parcel key was found. "
                            "Include `parcel_id` (or `Prop_ID` / `HCAD_NUM`)."
                        )
                    else:
                        st.warning(f"Utility overlay file not found: `{overlay_file}`")
                else:
                    st.caption(
                        f"Utility overlay matches in current ranked view: `{utility_matches}` / `{len(ranked_view)}`"
                    )
            if not has_utility_capacity_inputs:
                st.info(
                    f"Utility-confirmed capacity fields are not present in this output. "
                    f"Rows are `power-proxy` only until utility interconnection data is added."
                )
            capacity_first_only = st.toggle(
                f"Capacity-first only: require utility-confirmed >= {int(TARGET_CAPACITY_MW)}MW",
                value=False,
                help=(
                    "When enabled, rows must have numeric capacity at/above target and "
                    "`capacity_confidence` in {utility_preliminary, interconnection_study}."
                ),
            )
            confidence_filter_only = st.toggle(
                "Confidence filter: utility/study only",
                value=False,
                help=(
                    "Restrict results to rows where `capacity_confidence` is "
                    "utility_preliminary or interconnection_study."
                ),
            )
            mw_likely_high_only = st.toggle(
                "MW Likely Only (HIGH)",
                value=False,
                help="Show only parcels with inferred MW band HIGH.",
            )
            mw_likely_high_medium = st.toggle(
                "MW Likely HIGH+MEDIUM",
                value=False,
                help="Show parcels with inferred MW band HIGH or MEDIUM.",
            )
            min_substation_strength_score = int(
                st.slider(
                    "Minimum substation strength score",
                    min_value=0,
                    max_value=100,
                    value=0,
                )
            )
            exclude_upgrade_required = st.toggle(
                "Exclude upgrade-required",
                value=False,
                help="Hide parcels where utility intake indicates upgrade_required=Y.",
            )
            delivery_within_3_years = st.toggle(
                "Delivery within 3 years",
                value=False,
                help=(
                    "Show only parcels with estimated_delivery_year within 3 years "
                    "or delivery_timeline_years <= 3."
                ),
            )

            ranked_view["score"] = _score_series(ranked_view).fillna(0)
            min_score_value = int(ranked_view["score"].min())
            max_score_value = int(ranked_view["score"].max())
            controls_col1, controls_col2, controls_col3, controls_col4 = st.columns(4)
            min_score = controls_col1.slider(
                "Minimum score",
                min_value=min_score_value,
                max_value=max_score_value,
                value=min_score_value,
            )
            min_acreage = controls_col2.number_input(
                "Minimum acreage",
                min_value=0.0,
                value=10.0,
                step=1.0,
            )
            owner_query = controls_col3.text_input("Owner contains", value="")
            row_limit = controls_col4.number_input(
                "Rows",
                min_value=10,
                max_value=max(10, len(ranked_view)),
                value=min(200, max(10, len(ranked_view))),
                step=10,
            )

            if "acreage" not in ranked_view.columns:
                st.warning("acreage column not present in ranked output; acreage filter ignored.")
            if owner_query and "owner_name" not in ranked_view.columns:
                st.warning("owner_name column not present in ranked output; owner filter ignored.")

            ranked_filtered_view = _build_view_df(
                ranked_df=ranked_raw_df,
                overlay_df=utility_overlay_df,
                capacity_first=capacity_first_only,
                confidence_only=confidence_filter_only,
                mw_likely_high_only=mw_likely_high_only,
                mw_likely_high_medium=mw_likely_high_medium,
                min_substation_strength_score=min_substation_strength_score,
                exclude_upgrade_required=exclude_upgrade_required,
                delivery_within_years=3 if delivery_within_3_years else None,
                min_score=min_score,
                min_acreage=float(min_acreage) if "acreage" in ranked_view.columns else None,
                owner_contains=owner_query if "owner_name" in ranked_view.columns else "",
                rows_limit=int(row_limit),
                target_capacity_mw=TARGET_CAPACITY_MW,
            )

            summary_col1, summary_col2, summary_col3 = st.columns(3)
            confirmed_target_count = int(
                ranked_filtered_view.get(
                    "utility_meets_target_mw", pd.Series(False, index=ranked_filtered_view.index)
                )
                .fillna(False)
                .astype(bool)
                .sum()
            )
            unconfirmed_count = int(len(ranked_filtered_view) - confirmed_target_count)
            summary_col1.metric("Qualified Parcels", f"{len(ranked_filtered_view):,}")
            summary_col2.metric(
                f"Utility Confirmed >= {int(TARGET_CAPACITY_MW)}MW",
                f"{confirmed_target_count:,}",
            )
            summary_col3.metric("Utility Not Confirmed", f"{unconfirmed_count:,}")

            if ranked_filtered_view.empty and capacity_first_only:
                st.info("No parcels meet confirmed capacity threshold.")
            elif ranked_filtered_view.empty:
                st.info("No parcels match the current filters.")
            else:
                ranked_table = ranked_filtered_view.drop(
                    columns=[
                        "_capacity_filter_mw",
                        "_capacity_confidence_norm",
                        "_inferred_mw_band_norm",
                        "_upgrade_required_norm",
                        "_estimated_delivery_year",
                        "_delivery_timeline_years",
                        "acreage_delta",
                    ],
                    errors="ignore",
                )
                st.caption("Hover column headers for definitions.")
                st.dataframe(
                    ranked_table,
                    use_container_width=True,
                    hide_index=True,
                    column_config=parcel_column_config,
                )

    with tab_new:
        if new_df.empty:
            st.info(f"No new opportunities found at `{output_paths['new']}`.")
        else:
            view = new_df.copy()
            view["score"] = _score_series(view).fillna(0)
            st.dataframe(
                view.sort_values("score", ascending=False),
                use_container_width=True,
                hide_index=True,
                column_config=parcel_column_config,
            )

    with tab_dropped:
        if dropped_df.empty:
            st.info(f"No dropped opportunities found at `{output_paths['dropped']}`.")
        else:
            view = dropped_df.copy()
            view["score"] = _score_series(view).fillna(0)
            st.dataframe(
                view.sort_values("score", ascending=False),
                use_container_width=True,
                hide_index=True,
                column_config=parcel_column_config,
            )

    with tab_map:
        if ranked_df.empty:
            st.info("Run the pipeline or load outputs to map scored parcels.")
        elif ranked_filtered_view.empty:
            st.info("No parcels to plot under current filters.")
        else:
            max_top_n = min(500, len(ranked_filtered_view))
            top_n = st.slider(
                "Top ranked parcels to plot",
                min_value=1,
                max_value=max_top_n,
                value=min(100, max_top_n),
            )
            try:
                map_df = _build_map_points_from_view(
                    view_df=ranked_filtered_view,
                    parcels_path=config.layers.parcels.path,
                    parcel_id_field=config.layers.parcels.parcel_id_field,
                    top_n=int(top_n),
                )
            except Exception as exc:  # noqa: BLE001
                st.error(f"Unable to build map points: {exc}")
                map_df = pd.DataFrame()
            if map_df.empty:
                st.info("No parcels to plot under current filters.")
            else:
                band_counts = (
                    ranked_filtered_view.get(
                        "inferred_mw_band", pd.Series("LOW", index=ranked_filtered_view.index)
                    )
                    .fillna("LOW")
                    .astype(str)
                    .str.upper()
                    .value_counts()
                )
                legend_col1, legend_col2, legend_col3 = st.columns(3)
                legend_col1.metric("HIGH (MW Likely)", int(band_counts.get("HIGH", 0)))
                legend_col2.metric("MEDIUM (MW Likely)", int(band_counts.get("MEDIUM", 0)))
                legend_col3.metric("LOW (MW Likely)", int(band_counts.get("LOW", 0)))

                event = st.pydeck_chart(
                    _build_map(map_df),
                    use_container_width=True,
                    on_select="rerun",
                    selection_mode="single-object",
                    key="ranked_parcels_map",
                )

                selection_state = None
                if isinstance(event, dict):
                    selection_state = event.get("selection")
                else:
                    selection_state = getattr(event, "selection", None)

                selected_object: dict[str, object] | None = None
                if isinstance(selection_state, dict):
                    selected_objects = selection_state.get("objects", {}).get("ranked-parcels", [])
                    if selected_objects:
                        selected_object = selected_objects[0]

                detail_cols = [
                    "rank",
                    "parcel_id",
                    "owner_name",
                    "score",
                    "acreage",
                    "power_pathway_type",
                    "power_proxy_status",
                    "utility_capacity_status",
                    "utility_capacity_mw",
                    "utility_capacity_confirmed",
                    "utility_meets_target_mw",
                    "utility_overlay_match",
                    "inferred_mw_band",
                    "inferred_mw_estimated_range_mw",
                    "inferred_mw_confidence",
                    "inferred_mw_score",
                    "inferred_mw_reason",
                    "substation_strength_score",
                    "substation_strength_tier",
                    "substation_strength_reason",
                    "capacity_confidence",
                    "estimated_delivery_year",
                    "upgrade_required",
                    "nearest_substation_id",
                    "nearest_substation_kv",
                    "substation_tier",
                    "substation_density_count",
                    "nearby_ehv_corridor_count",
                    "regional_pending_mw",
                    "substation_upgrade_mva",
                    "substation_upgrade_year",
                    "distance_power_m",
                    "distance_transmission_m",
                    "distance_substation_m",
                    "distance_backbone_m",
                    "distance_fiber_m",
                    "floodplain_overlap_pct",
                    "within_water_district",
                    "lat",
                    "lon",
                ]
                if selected_object and "parcel_id" in selected_object:
                    selected_parcel_id = str(selected_object["parcel_id"])
                    selected_row = map_df.loc[
                        map_df["parcel_id"].astype(str) == selected_parcel_id,
                        detail_cols,
                    ].head(1)
                    if not selected_row.empty:
                        st.markdown("**Selected Parcel Details**")
                        st.dataframe(
                            selected_row,
                            use_container_width=True,
                            hide_index=True,
                            column_config=parcel_column_config,
                        )
                else:
                    st.caption("Click a map point to inspect parcel details.")

                st.markdown("**Ranked Parcels In Map View**")
                st.dataframe(
                    map_df[detail_cols],
                    use_container_width=True,
                    hide_index=True,
                    column_config=parcel_column_config,
                )

    with tab_history:
        try:
            history_df = _load_run_history(
                db_url=config.database.url,
                parcels_table_name=config.database.parcels_table_name,
                runs_table_name=config.database.runs_table_name,
            )
        except Exception as exc:  # noqa: BLE001
            st.error(f"Unable to load run history from database: {exc}")
            history_df = pd.DataFrame()
        if history_df.empty:
            st.info("No historical runs found in the configured database.")
        else:
            chart_df = history_df.copy()
            chart_df["run_timestamp"] = pd.to_datetime(chart_df["run_timestamp"], utc=True, errors="coerce")
            chart_df = chart_df.dropna(subset=["run_timestamp"]).sort_values("run_timestamp")
            if not chart_df.empty:
                st.line_chart(
                    chart_df.set_index("run_timestamp")[["qualifying_count", "top_score"]],
                    use_container_width=True,
                )

            table_df = history_df.copy()
            table_df["run_timestamp"] = pd.to_datetime(
                table_df["run_timestamp"], utc=True, errors="coerce"
            ).dt.strftime("%Y-%m-%d %H:%M:%SZ")
            st.dataframe(table_df, use_container_width=True, hide_index=True)

    with tab_config:
        st.write("Resolved output files")
        st.code(
            "\n".join(f"{name}: {path}" for name, path in output_paths.items()),
            language="text",
        )
        st.write("Utility overlay file (active)")
        st.code(str(utility_overlay_path), language="text")
        st.write("Loaded configuration snapshot")
        st.code(json.dumps(asdict(config), indent=2), language="json")


if __name__ == "__main__":
    main()
