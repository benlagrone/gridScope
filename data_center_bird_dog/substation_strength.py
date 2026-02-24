from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .config import ScoringConfig


def compute_substation_strength(
    df: pd.DataFrame,
    scoring: ScoringConfig,
    current_year: int | None = None,
) -> pd.DataFrame:
    out = df.copy()
    year = current_year if current_year is not None else datetime.now(timezone.utc).year

    voltage = pd.to_numeric(
        out.get("nearest_substation_kv", pd.Series(np.nan, index=out.index)),
        errors="coerce",
    )
    fallback_voltage = pd.to_numeric(
        out.get("nearest_transmission_kv", pd.Series(np.nan, index=out.index)),
        errors="coerce",
    )
    effective_voltage = voltage.combine_first(fallback_voltage)
    out["substation_voltage_kv_effective"] = effective_voltage

    dist = pd.to_numeric(
        out.get("distance_substation_m", pd.Series(np.inf, index=out.index)),
        errors="coerce",
    ).fillna(np.inf)
    density = pd.to_numeric(
        out.get("substation_density_count", pd.Series(0, index=out.index)),
        errors="coerce",
    ).fillna(0)
    topology = pd.to_numeric(
        out.get("nearby_ehv_corridor_count", pd.Series(0, index=out.index)),
        errors="coerce",
    ).fillna(0)
    pending = pd.to_numeric(
        out.get("regional_pending_mw", pd.Series(0, index=out.index)),
        errors="coerce",
    ).fillna(0.0)
    upgrade_year = pd.to_numeric(
        out.get("substation_upgrade_year", pd.Series(np.nan, index=out.index)),
        errors="coerce",
    )
    upgrade_mva = pd.to_numeric(
        out.get("substation_upgrade_mva", pd.Series(np.nan, index=out.index)),
        errors="coerce",
    )

    voltage_points = np.select(
        [
            effective_voltage >= 345.0,
            effective_voltage >= 138.0,
        ],
        [40, 25],
        default=0,
    )
    proximity_points = np.select(
        [
            dist <= 500.0,
            dist <= 1600.0,
            dist <= 3218.0,
        ],
        [20, 12, 5],
        default=0,
    )
    density_points = np.select(
        [
            density >= 5,
            density >= 3,
        ],
        [15, 8],
        default=0,
    )
    topology_points = np.select(
        [
            topology >= 2,
            topology >= 1,
        ],
        [10, 5],
        default=0,
    )
    upgrade_points = (
        np.where(
            upgrade_year.notna() & (upgrade_year <= (year + int(scoring.upgrade_near_years))),
            6,
            0,
        )
        + np.where(
            upgrade_mva.notna() & (upgrade_mva >= float(scoring.upgrade_mva_threshold)),
            4,
            0,
        )
    )
    congestion_points = np.select(
        [
            pending >= float(scoring.congestion_penalty_high_mw),
            pending >= float(scoring.congestion_penalty_mid_mw),
        ],
        [-15, -8],
        default=0,
    )

    raw_score = (
        voltage_points
        + proximity_points
        + density_points
        + topology_points
        + upgrade_points
        + congestion_points
    )
    out["substation_strength_score"] = np.clip(raw_score, 0, 100).astype(int)
    out["substation_strength_tier"] = np.select(
        [
            (out["substation_strength_score"] >= 70)
            | ((effective_voltage >= 345.0) & (dist <= 1600.0)),
            out["substation_strength_score"] >= 40,
        ],
        [
            "EHV_NODE",
            "HV_NODE",
        ],
        default="WEAK_NODE",
    )

    reason_parts = []
    reason_parts.append(np.where(effective_voltage >= 345.0, "EHV", np.where(effective_voltage >= 138.0, "HV", "LOWV")))
    reason_parts.append(
        np.where(dist <= 500.0, "Near500", np.where(dist <= 1600.0, "Near1600", np.where(dist <= 3218.0, "Near3218", "Far")))
    )
    reason_parts.append(np.where(density >= 5, "Dense5", np.where(density >= 3, "Dense3", "Sparse")))
    reason_parts.append(np.where(topology >= 2, "Topo2", np.where(topology >= 1, "Topo1", "Topo0")))
    reason_parts.append(
        np.where(
            pending >= float(scoring.congestion_penalty_high_mw),
            "CongHigh",
            np.where(pending >= float(scoring.congestion_penalty_mid_mw), "CongMid", "CongLow"),
        )
    )
    reason_parts.append(
        np.where(
            upgrade_year.notna() & (upgrade_year <= (year + int(scoring.upgrade_near_years))),
            "UpgradeSoon",
            "NoNearUpgrade",
        )
    )
    reason_parts.append(
        np.where(
            upgrade_mva.notna() & (upgrade_mva >= float(scoring.upgrade_mva_threshold)),
            "UpgradeMVA200+",
            "UpgradeMVASmall",
        )
    )

    reason = reason_parts[0].astype(str)
    for part in reason_parts[1:]:
        reason = reason + "+" + part.astype(str)
    out["substation_strength_reason"] = reason
    return out
