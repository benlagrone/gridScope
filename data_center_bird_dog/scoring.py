from __future__ import annotations

import numpy as np
import pandas as pd

from .config import ScoringConfig


def score_parcels(
    parcels: pd.DataFrame,
    scoring: ScoringConfig,
    max_power_distance_m: float,
    max_fiber_distance_m: float,
    power_distance_col: str = "distance_transmission_m",
) -> pd.DataFrame:
    scored = parcels.copy()

    if power_distance_col not in scored.columns:
        raise ValueError(f"Power distance column '{power_distance_col}' is not present in scored input.")

    tx = pd.to_numeric(scored[power_distance_col], errors="coerce").fillna(np.inf)
    scored["power_score"] = np.select(
        [
            tx < scoring.power_near_m,
            (tx >= scoring.power_near_m) & (tx < scoring.power_mid_m),
            (tx >= scoring.power_mid_m) & (tx <= max_power_distance_m),
        ],
        [
            scoring.power_near_points,
            scoring.power_mid_points,
            scoring.power_far_points,
        ],
        default=0,
    ).astype(int)

    fiber = scored["distance_fiber_m"]
    scored["fiber_score"] = np.select(
        [
            fiber < scoring.fiber_near_m,
            (fiber >= scoring.fiber_near_m) & (fiber < scoring.fiber_mid_m),
            (fiber >= scoring.fiber_mid_m) & (fiber <= max_fiber_distance_m),
        ],
        [
            scoring.fiber_near_points,
            scoring.fiber_mid_points,
            scoring.fiber_far_points,
        ],
        default=0,
    ).astype(int)

    acreage = scored["acreage"]
    scored["acreage_score"] = np.select(
        [
            (acreage >= scoring.acreage_ideal_min) & (acreage <= scoring.acreage_ideal_max),
            ((acreage >= 10.0) & (acreage < scoring.acreage_ideal_min))
            | ((acreage > scoring.acreage_ideal_max) & (acreage <= 40.0)),
        ],
        [
            scoring.acreage_ideal_points,
            scoring.acreage_edge_points,
        ],
        default=0,
    ).astype(int)

    scored["water_score"] = np.where(
        scored["within_water_district"],
        scoring.water_inside_points,
        0,
    ).astype(int)

    overlap = scored["floodplain_overlap_pct"]
    scored["floodplain_score"] = np.select(
        [
            np.isclose(overlap, 0.0),
            (overlap > 0.0) & (overlap < 10.0),
        ],
        [
            scoring.floodplain_zero_points,
            scoring.floodplain_partial_points,
        ],
        default=0,
    ).astype(int)

    nearest_substation_kv = pd.to_numeric(
        scored.get("nearest_substation_kv", pd.Series(np.nan, index=scored.index)),
        errors="coerce",
    )
    substation_tier = (
        scored.get("substation_tier", pd.Series("", index=scored.index))
        .fillna("")
        .astype(str)
        .str.strip()
        .str.upper()
    )
    inferred_tier = np.select(
        [
            nearest_substation_kv >= 345.0,
            nearest_substation_kv >= 138.0,
            nearest_substation_kv.notna() & (nearest_substation_kv < 138.0),
        ],
        [
            "EHV",
            "HV",
            "DISTRIBUTION",
        ],
        default="UNKNOWN",
    )
    scored["substation_tier"] = np.where(substation_tier.ne(""), substation_tier, inferred_tier)
    scored["substation_tier_score"] = np.select(
        [
            scored["substation_tier"].eq("EHV"),
            scored["substation_tier"].eq("HV"),
            scored["substation_tier"].eq("DISTRIBUTION")
            | scored["substation_tier"].eq("DISTRIBUTION-LEVEL"),
            scored["substation_tier"].eq("DISTRIBUTION LEVEL"),
            scored["substation_tier"].eq("DISTRIBUTION LEVEL ONLY"),
            scored["substation_tier"].eq("DISTRIBUTION ONLY"),
        ],
        [
            scoring.ehv_tier_points,
            scoring.hv_tier_points,
            scoring.distribution_tier_points,
            scoring.distribution_tier_points,
            scoring.distribution_tier_points,
            scoring.distribution_tier_points,
        ],
        default=0,
    ).astype(int)
    # Preserve previous column name for UI compatibility.
    scored["substation_voltage_score"] = scored["substation_tier_score"]

    density = pd.to_numeric(
        scored.get("substation_density_count", pd.Series(0, index=scored.index)),
        errors="coerce",
    ).fillna(0)
    scored["substation_density_score"] = np.select(
        [
            density >= scoring.substation_density_high_count,
            density >= scoring.substation_density_mid_count,
        ],
        [
            scoring.substation_density_high_points,
            scoring.substation_density_mid_points,
        ],
        default=0,
    ).astype(int)

    topology_count = pd.to_numeric(
        scored.get("nearby_ehv_corridor_count", pd.Series(0, index=scored.index)),
        errors="coerce",
    ).fillna(0)
    scored["topology_score"] = np.select(
        [
            topology_count >= 2,
            topology_count >= 1,
        ],
        [
            10,
            5,
        ],
        default=0,
    ).astype(int)

    backbone_distance = pd.to_numeric(
        scored.get("distance_backbone_m", pd.Series(np.inf, index=scored.index)),
        errors="coerce",
    ).fillna(np.inf)
    scored["backbone_score"] = np.where(
        backbone_distance <= scoring.backbone_near_m,
        scoring.backbone_bonus_points,
        0,
    ).astype(int)

    pending_mw = pd.to_numeric(
        scored.get("regional_pending_mw", pd.Series(0, index=scored.index)),
        errors="coerce",
    ).fillna(0.0)
    scored["regional_pending_mw"] = pending_mw
    scored["congestion_score"] = np.select(
        [
            pending_mw > scoring.congestion_penalty_high_mw,
            pending_mw > scoring.congestion_penalty_mid_mw,
        ],
        [
            scoring.congestion_penalty_high_points,
            scoring.congestion_penalty_mid_points,
        ],
        default=0,
    ).astype(int)

    current_year = pd.Timestamp.utcnow().year
    upgrade_year = pd.to_numeric(
        scored.get("substation_upgrade_year", pd.Series(np.nan, index=scored.index)),
        errors="coerce",
    )
    upgrade_mva = pd.to_numeric(
        scored.get("substation_upgrade_mva", pd.Series(np.nan, index=scored.index)),
        errors="coerce",
    )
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
