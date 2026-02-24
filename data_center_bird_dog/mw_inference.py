from __future__ import annotations

import numpy as np
import pandas as pd


def infer_mw_banding(df: pd.DataFrame) -> pd.DataFrame:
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

    score_voltage = np.select(
        [
            (voltage >= 345.0) | tier.eq("EHV"),
            (voltage >= 138.0) | tier.eq("HV"),
        ],
        [20, 12],
        default=0,
    )
    score_proximity = np.select(
        [
            dist <= 500.0,
            dist <= 1600.0,
            dist <= 3218.0,
        ],
        [15, 10, 5],
        default=0,
    )
    score_density = np.select(
        [
            density >= 5,
            density >= 3,
        ],
        [10, 6],
        default=0,
    )
    score_topology = np.select(
        [
            topology >= 2,
            topology >= 1,
        ],
        [10, 5],
        default=0,
    )
    score_congestion = np.select(
        [
            pending >= 800.0,
            pending >= 300.0,
        ],
        [-15, -8],
        default=0,
    )
    score_upgrades = (
        np.where(upgrade_year.notna() & (upgrade_year <= (current_year + 3)), 6, 0)
        + np.where(upgrade_mva.notna() & (upgrade_mva >= 200.0), 4, 0)
    )

    inferred_score = score_voltage + score_proximity + score_density + score_topology + score_congestion + score_upgrades
    inferred_score = np.clip(inferred_score, 0, 50)
    out["inferred_mw_score"] = inferred_score.astype(int)

    out["inferred_mw_band"] = np.select(
        [
            out["inferred_mw_score"] >= 32,
            out["inferred_mw_score"] >= 20,
        ],
        ["HIGH", "MEDIUM"],
        default="LOW",
    )
    out["inferred_mw_estimated_range_mw"] = np.select(
        [
            out["inferred_mw_band"].eq("HIGH"),
            out["inferred_mw_band"].eq("MEDIUM"),
        ],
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
        [
            (positive_signal_count >= 4) & no_high_congestion,
            positive_signal_count >= 2,
        ],
        ["strong", "moderate"],
        default="weak",
    )

    reason_parts = []
    reason_parts.append(np.where(score_voltage >= 20, "EHV", np.where(score_voltage >= 12, "HV", "LOWV")))
    reason_parts.append(np.where(score_proximity >= 15, "Near500", np.where(score_proximity >= 10, "Near1600", np.where(score_proximity >= 5, "Near3218", "Far"))))
    reason_parts.append(np.where(score_density >= 10, "Dense5", np.where(score_density >= 6, "Dense3", "Sparse")))
    reason_parts.append(np.where(score_topology >= 10, "Topo2", np.where(score_topology >= 5, "Topo1", "Topo0")))
    reason_parts.append(np.where(score_congestion <= -15, "CongHigh", np.where(score_congestion <= -8, "CongMid", "CongLow")))
    reason_parts.append(np.where(score_upgrades >= 10, "UpgradeStrong", np.where(score_upgrades > 0, "UpgradeSome", "NoUpgrade")))

    reason = reason_parts[0].astype(str)
    for part in reason_parts[1:]:
        reason = reason + "+" + part.astype(str)
    out["inferred_mw_reason"] = reason

    return out
