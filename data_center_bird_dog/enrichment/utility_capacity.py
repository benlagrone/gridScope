from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd


_PARCEL_ID_CANDIDATES = (
    "parcel_id",
    "PARCEL_ID",
    "Parcel_ID",
    "ParcelId",
    "parcelid",
    "Prop_ID",
    "HCAD_NUM",
)


_FEASIBILITY_TO_CONFIDENCE = {
    "preliminary_positive": "utility_preliminary",
    "study_required": "interconnection_study",
    "upgrade_required": "interconnection_study",
    "requested": "public_signal",
    "not_requested": "public_signal",
    "infeasible": "public_signal",
}


def _first_existing_column(df: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    for name in candidates:
        if name in df.columns:
            return name
    return None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_parcel_id_series(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip()


def _normalize_bool_series(series: pd.Series) -> pd.Series:
    normalized = series.astype("string").fillna("").str.strip().str.lower()
    truthy = {"1", "true", "t", "yes", "y", "confirmed", "pass", "passed"}
    return normalized.isin(truthy)


def _normalize_nullable_bool_series(series: pd.Series) -> pd.Series:
    normalized = series.astype("string").fillna("").str.strip().str.lower()
    truthy = {"1", "true", "t", "yes", "y", "confirmed", "pass", "passed"}
    falsey = {"0", "false", "f", "no", "n", "unconfirmed", "pending", "unknown"}
    out = pd.Series(pd.NA, index=series.index, dtype="boolean")
    out.loc[normalized.isin(truthy)] = True
    out.loc[normalized.isin(falsey)] = False
    return out


def _normalize_upgrade_required(series: pd.Series) -> pd.Series:
    normalized = series.astype("string").fillna("").str.strip()
    lower = normalized.str.lower()
    truthy = {"1", "true", "t", "yes", "y", "required", "upgrade required"}
    falsey = {"0", "false", "f", "no", "n", "not required", "none"}
    out = pd.Series("", index=series.index, dtype="string")
    out.loc[lower.isin(truthy)] = "Y"
    out.loc[lower.isin(falsey)] = "N"
    out.loc[normalized.eq("Y")] = "Y"
    out.loc[normalized.eq("N")] = "N"
    return out


def _normalize_confidence_series(series: pd.Series) -> pd.Series:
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
                "proxy": "proxy",
            }
        )
    )


def _empty_records() -> pd.DataFrame:
    return pd.DataFrame(columns=["parcel_id"])


def _prepare_capacity_records(
    records: pd.DataFrame,
    default_confidence: str,
    default_source: str,
) -> pd.DataFrame:
    if records.empty:
        return _empty_records()

    parcel_col = _first_existing_column(records, _PARCEL_ID_CANDIDATES)
    if not parcel_col:
        return _empty_records()

    out = records.copy()
    if parcel_col != "parcel_id":
        out = out.rename(columns={parcel_col: "parcel_id"})
    out["parcel_id"] = _normalize_parcel_id_series(out["parcel_id"])
    out = out.loc[out["parcel_id"].ne("")].copy()
    if out.empty:
        return _empty_records()

    normalized = pd.DataFrame({"parcel_id": out["parcel_id"]})
    capacity_col = _first_existing_column(
        out,
        (
            "capacity_confirmed_mw",
            "utility_capacity_mw",
            "confirmed_capacity_mw",
            "capacity_mw",
            "mw_capacity",
        ),
    )
    normalized["capacity_confirmed_mw"] = (
        pd.to_numeric(out[capacity_col], errors="coerce") if capacity_col else np.nan
    )

    source_col = _first_existing_column(out, ("capacity_source", "utility_source", "source"))
    normalized["capacity_source"] = (
        out[source_col].fillna("").astype(str).str.strip()
        if source_col
        else default_source
    )
    normalized["capacity_source"] = normalized["capacity_source"].replace("", default_source)

    confidence_col = _first_existing_column(out, ("capacity_confidence", "confidence"))
    normalized["capacity_confidence"] = (
        out[confidence_col].fillna("").astype(str).str.strip().str.lower()
        if confidence_col
        else default_confidence
    )
    normalized["capacity_confidence"] = normalized["capacity_confidence"].replace("", default_confidence)

    updated_col = _first_existing_column(out, ("updated_at", "last_verified_utc", "last_updated_utc"))
    normalized["updated_at"] = (
        out[updated_col].fillna("").astype(str).str.strip()
        if updated_col
        else ""
    )

    utility_name_col = _first_existing_column(out, ("utility_name", "utility"))
    normalized["utility_name"] = (
        out[utility_name_col].fillna("").astype(str).str.strip()
        if utility_name_col
        else ""
    )

    note_col = _first_existing_column(out, ("utility_note", "note"))
    normalized["utility_note"] = (
        out[note_col].fillna("").astype(str).str.strip()
        if note_col
        else ""
    )

    status_col = _first_existing_column(out, ("utility_capacity_status", "capacity_status"))
    normalized["utility_capacity_status"] = (
        out[status_col].fillna("").astype(str).str.strip()
        if status_col
        else ""
    )

    confirmed_col = _first_existing_column(
        out,
        (
            "utility_capacity_confirmed",
            "capacity_confirmed",
            "confirmed",
        ),
    )
    normalized["utility_capacity_confirmed"] = (
        _normalize_nullable_bool_series(out[confirmed_col])
        if confirmed_col
        else pd.Series(pd.NA, index=out.index, dtype="boolean")
    )

    timeline_col = _first_existing_column(
        out,
        (
            "delivery_timeline_years",
            "timeline_years",
            "delivery_years",
        ),
    )
    normalized["delivery_timeline_years"] = (
        pd.to_numeric(out[timeline_col], errors="coerce") if timeline_col else np.nan
    )
    delivery_year_col = _first_existing_column(
        out,
        (
            "estimated_delivery_year",
            "delivery_year",
            "estimated_in_service_year",
        ),
    )
    normalized["estimated_delivery_year"] = (
        pd.to_numeric(out[delivery_year_col], errors="coerce") if delivery_year_col else np.nan
    )
    status_col = _first_existing_column(
        out,
        (
            "status",
            "feasibility_status",
        ),
    )
    normalized["feasibility_status"] = (
        out[status_col].fillna("").astype(str).str.strip().str.lower()
        if status_col
        else ""
    )

    upgrade_col = _first_existing_column(
        out,
        (
            "upgrade_required",
            "upgrade_needed",
            "requires_upgrade",
        ),
    )
    normalized["upgrade_required"] = (
        _normalize_upgrade_required(out[upgrade_col]) if upgrade_col else ""
    )

    return normalized.drop_duplicates(subset=["parcel_id"], keep="last").reset_index(drop=True)


def load_manual_overrides(path: str | Path | None) -> pd.DataFrame:
    if not path:
        return _empty_records()
    file_path = Path(path)
    if not file_path.exists():
        return _empty_records()
    raw = pd.read_csv(file_path, dtype=str)
    return _prepare_capacity_records(
        raw,
        default_confidence="utility",
        default_source="manual override",
    )


def load_utility_studies(path: str | Path | None) -> pd.DataFrame:
    if not path:
        return _empty_records()
    file_path = Path(path)
    if not file_path.exists():
        return _empty_records()
    raw = pd.read_csv(file_path, dtype=str)
    return _prepare_capacity_records(
        raw,
        default_confidence="study",
        default_source="utility study",
    )


def load_feasibility_requests(path: str | Path | pd.DataFrame | None) -> pd.DataFrame:
    if path is None:
        return _empty_records()
    if isinstance(path, pd.DataFrame):
        raw = path.copy()
    else:
        file_path = Path(path)
        if not file_path.exists():
            return _empty_records()
        raw = pd.read_csv(file_path, dtype=str)
    prepared = _prepare_capacity_records(
        raw,
        default_confidence="utility_preliminary",
        default_source="utility feasibility request",
    )
    if prepared.empty:
        return prepared

    status_norm = prepared.get("feasibility_status", pd.Series("", index=prepared.index)).fillna("").astype(str)
    mapped_confidence = status_norm.map(_FEASIBILITY_TO_CONFIDENCE).fillna("")
    prepared["capacity_confidence"] = _normalize_confidence_series(
        prepared["capacity_confidence"].where(prepared["capacity_confidence"].ne(""), mapped_confidence)
    )
    fallback_conf = _normalize_confidence_series(mapped_confidence)
    prepared["capacity_confidence"] = prepared["capacity_confidence"].where(
        prepared["capacity_confidence"].ne(""),
        fallback_conf.where(fallback_conf.ne(""), "utility_preliminary"),
    )
    return prepared


def _apply_capacity_records(
    base: pd.DataFrame,
    records: pd.DataFrame,
    suffix: str,
) -> pd.DataFrame:
    if records.empty:
        return base

    merged = base.merge(records, on="parcel_id", how="left", suffixes=("", f"_{suffix}"))
    numeric_fields = (
        "capacity_confirmed_mw",
        "delivery_timeline_years",
        "estimated_delivery_year",
    )
    for field in numeric_fields:
        overlay_col = f"{field}_{suffix}"
        if overlay_col in merged.columns:
            merged[field] = pd.to_numeric(merged[overlay_col], errors="coerce").combine_first(
                pd.to_numeric(merged[field], errors="coerce")
            )

    string_fields = (
        "capacity_source",
        "capacity_confidence",
        "updated_at",
        "utility_name",
        "utility_note",
        "utility_capacity_status",
        "upgrade_required",
        "feasibility_status",
    )
    for field in string_fields:
        overlay_col = f"{field}_{suffix}"
        if overlay_col in merged.columns:
            overlay_value = merged[overlay_col].fillna("").astype(str).str.strip()
            merged[field] = overlay_value.where(overlay_value.ne(""), merged[field])

    confirmed_overlay_col = f"utility_capacity_confirmed_{suffix}"
    if confirmed_overlay_col in merged.columns:
        merged["utility_capacity_confirmed"] = merged[confirmed_overlay_col].combine_first(
            merged["utility_capacity_confirmed"]
        )

    drop_cols = [col for col in merged.columns if col.endswith(f"_{suffix}")]
    return merged.drop(columns=drop_cols, errors="ignore")


def build_utility_capacity_enrichment(
    ranked: pd.DataFrame,
    utility_name: str | None = None,
    utility_studies: pd.DataFrame | None = None,
    manual_overrides: pd.DataFrame | None = None,
    feasibility_requests: pd.DataFrame | None = None,
    target_capacity_mw: float = 25.0,
) -> pd.DataFrame:
    if ranked.empty:
        return pd.DataFrame(
            columns=[
                "parcel_id",
                "utility_name",
                "nearest_substation_id",
                "substation_voltage_kv",
                "substation_tier",
                "dist_to_substation_m",
                "regional_pending_mw",
                "substation_upgrade_mva",
                "substation_upgrade_year",
                "capacity_confirmed_mw",
                "capacity_confidence",
                "delivery_timeline_years",
                "estimated_delivery_year",
                "upgrade_required",
                "capacity_source",
                "feasibility_status",
                "updated_at",
                "utility_note",
                "last_verified_utc",
                "voltage_kv",
                "utility_capacity_mw",
                "utility_capacity_confirmed",
                "utility_capacity_status",
                "utility_meets_target_mw",
                "target_capacity_mw",
            ]
        )

    parcel_col = _first_existing_column(ranked, _PARCEL_ID_CANDIDATES)
    if not parcel_col:
        raise ValueError("Ranked dataframe must include a parcel identifier column.")

    nearest_substation_col = _first_existing_column(
        ranked,
        (
            "nearest_substation_id",
            "substation_id",
        ),
    )
    substation_distance_col = _first_existing_column(
        ranked,
        (
            "distance_substation_m",
            "dist_to_substation_m",
        ),
    )
    substation_voltage_col = _first_existing_column(
        ranked,
        (
            "nearest_substation_kv",
            "substation_kv",
            "substation_voltage_kv",
            "voltage_kv",
        ),
    )
    substation_tier_col = _first_existing_column(
        ranked,
        (
            "substation_tier",
            "Substation Tier",
        ),
    )
    regional_pending_col = _first_existing_column(
        ranked,
        (
            "regional_pending_mw",
            "Regional Pending MW",
        ),
    )
    upgrade_mva_col = _first_existing_column(
        ranked,
        (
            "substation_upgrade_mva",
            "Substation Upgrade MVA",
        ),
    )
    upgrade_year_col = _first_existing_column(
        ranked,
        (
            "substation_upgrade_year",
            "Planned Upgrade Year",
        ),
    )

    out = pd.DataFrame()
    out["parcel_id"] = _normalize_parcel_id_series(ranked[parcel_col])
    out = out.loc[out["parcel_id"].ne("")].copy()
    out["utility_name"] = (utility_name or "UNKNOWN").strip()
    out["nearest_substation_id"] = (
        ranked[nearest_substation_col].astype(str).str.strip()
        if nearest_substation_col
        else ""
    )
    out["nearest_substation_id"] = out["nearest_substation_id"].replace({"": pd.NA, "nan": pd.NA})
    out["substation_voltage_kv"] = (
        pd.to_numeric(ranked[substation_voltage_col], errors="coerce")
        if substation_voltage_col
        else np.nan
    )
    out["substation_tier"] = (
        ranked[substation_tier_col].fillna("").astype(str).str.strip()
        if substation_tier_col
        else ""
    )
    out["dist_to_substation_m"] = (
        pd.to_numeric(ranked[substation_distance_col], errors="coerce")
        if substation_distance_col
        else np.nan
    )
    out["regional_pending_mw"] = (
        pd.to_numeric(ranked[regional_pending_col], errors="coerce")
        if regional_pending_col
        else np.nan
    )
    out["substation_upgrade_mva"] = (
        pd.to_numeric(ranked[upgrade_mva_col], errors="coerce")
        if upgrade_mva_col
        else np.nan
    )
    out["substation_upgrade_year"] = (
        pd.to_numeric(ranked[upgrade_year_col], errors="coerce")
        if upgrade_year_col
        else np.nan
    )
    out["capacity_confirmed_mw"] = np.nan
    out["capacity_confidence"] = "proxy"
    out["delivery_timeline_years"] = np.nan
    out["estimated_delivery_year"] = np.nan
    out["upgrade_required"] = ""
    out["capacity_source"] = "GIS power proxy"
    out["feasibility_status"] = ""
    out["updated_at"] = _utc_now_iso()
    out["utility_note"] = ""
    out["utility_capacity_confirmed"] = pd.Series(pd.NA, index=out.index, dtype="boolean")
    out["utility_capacity_status"] = ""

    studies = (
        _prepare_capacity_records(
            utility_studies,
            default_confidence="study",
            default_source="utility study",
        )
        if utility_studies is not None
        else _empty_records()
    )
    if not studies.empty:
        out = _apply_capacity_records(out, studies, suffix="study")

    overrides = (
        _prepare_capacity_records(
            manual_overrides,
            default_confidence="utility",
            default_source="manual override",
        )
        if manual_overrides is not None
        else _empty_records()
    )
    if not overrides.empty:
        out = _apply_capacity_records(out, overrides, suffix="override")

    feasibility = (
        load_feasibility_requests(feasibility_requests)
        if feasibility_requests is not None
        else _empty_records()
    )
    if not feasibility.empty:
        out = _apply_capacity_records(out, feasibility, suffix="feasibility")

    out["capacity_confidence"] = _normalize_confidence_series(out["capacity_confidence"])
    out["capacity_confidence"] = out["capacity_confidence"].replace("", "proxy")
    out["capacity_confirmed_mw"] = pd.to_numeric(out["capacity_confirmed_mw"], errors="coerce")
    out["delivery_timeline_years"] = pd.to_numeric(out["delivery_timeline_years"], errors="coerce")
    out["estimated_delivery_year"] = pd.to_numeric(out["estimated_delivery_year"], errors="coerce")
    out["upgrade_required"] = _normalize_upgrade_required(out["upgrade_required"])
    out["voltage_kv"] = pd.to_numeric(out["substation_voltage_kv"], errors="coerce")
    out["utility_capacity_mw"] = out["capacity_confirmed_mw"]
    out["substation_upgrade_mva"] = pd.to_numeric(out["substation_upgrade_mva"], errors="coerce")
    out["substation_upgrade_year"] = pd.to_numeric(out["substation_upgrade_year"], errors="coerce")
    out["regional_pending_mw"] = pd.to_numeric(out["regional_pending_mw"], errors="coerce")

    explicit_confirmed = out["utility_capacity_confirmed"].fillna(pd.NA).astype("boolean")
    confidence_confirmed = out["capacity_confidence"].isin(
        {"utility_preliminary", "interconnection_study", "utility", "study", "confirmed"}
    )
    out["utility_capacity_confirmed"] = explicit_confirmed.fillna(
        out["utility_capacity_mw"].notna() & confidence_confirmed
    ).astype(bool)

    out["utility_meets_target_mw"] = out["utility_capacity_confirmed"] & out["utility_capacity_mw"].ge(
        float(target_capacity_mw)
    )
    derived_status = np.select(
        [
            out["utility_meets_target_mw"],
            out["utility_capacity_confirmed"] & out["utility_capacity_mw"].notna() & ~out["utility_meets_target_mw"],
            out["utility_capacity_mw"].notna() & ~out["utility_capacity_confirmed"],
        ],
        [
            f"Confirmed >= {int(target_capacity_mw)}MW",
            f"Confirmed < {int(target_capacity_mw)}MW",
            "MW reported, not utility-confirmed",
        ],
        default="Not confirmed",
    )
    current_status = out["utility_capacity_status"].fillna("").astype(str).str.strip()
    out["utility_capacity_status"] = current_status.where(current_status.ne(""), derived_status)
    out["target_capacity_mw"] = float(target_capacity_mw)
    out["last_verified_utc"] = out["updated_at"]

    keep_cols = [
        "parcel_id",
        "utility_name",
        "nearest_substation_id",
        "substation_voltage_kv",
        "substation_tier",
        "dist_to_substation_m",
        "regional_pending_mw",
        "substation_upgrade_mva",
        "substation_upgrade_year",
        "capacity_confirmed_mw",
        "capacity_confidence",
        "delivery_timeline_years",
        "estimated_delivery_year",
        "upgrade_required",
        "capacity_source",
        "feasibility_status",
        "updated_at",
        "utility_note",
        "last_verified_utc",
        "voltage_kv",
        "utility_capacity_mw",
        "utility_capacity_confirmed",
        "utility_capacity_status",
        "utility_meets_target_mw",
        "target_capacity_mw",
    ]
    out = out[keep_cols].drop_duplicates(subset=["parcel_id"], keep="first").reset_index(drop=True)
    return out


def write_utility_capacity_enrichment(
    ranked_csv_path: str | Path,
    output_csv_path: str | Path,
    utility_name: str | None = None,
    utility_studies_path: str | Path | None = None,
    manual_overrides_path: str | Path | None = None,
    feasibility_requests_path: str | Path | None = None,
    target_capacity_mw: float = 25.0,
) -> pd.DataFrame:
    ranked_path = Path(ranked_csv_path)
    if not ranked_path.exists():
        raise FileNotFoundError(f"Ranked output file not found: {ranked_path}")

    ranked = pd.read_csv(
        ranked_path,
        dtype=str,
    )
    utility_studies = load_utility_studies(utility_studies_path)
    manual_overrides = load_manual_overrides(manual_overrides_path)
    feasibility_requests = load_feasibility_requests(feasibility_requests_path)
    enrichment = build_utility_capacity_enrichment(
        ranked=ranked,
        utility_name=utility_name,
        utility_studies=utility_studies,
        manual_overrides=manual_overrides,
        feasibility_requests=feasibility_requests,
        target_capacity_mw=target_capacity_mw,
    )

    output_path = Path(output_csv_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    enrichment.to_csv(output_path, index=False)
    return enrichment
