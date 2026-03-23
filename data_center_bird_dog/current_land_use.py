from __future__ import annotations

import re
from typing import Iterable

import pandas as pd

from data_center_bird_dog.owner_classification import (
    OWNER_TYPE_GOVERNMENT,
    OWNER_TYPE_UTILITY,
    normalize_owner_name,
    normalize_owner_type,
)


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


def _keyword_to_pattern(keyword: str) -> str:
    escaped = re.escape(keyword.strip().upper())
    escaped = escaped.replace(r"\ ", r"\s+")
    escaped = escaped.replace(r"\-", r"[-\s]*")
    return rf"(?<!\w){escaped}(?!\w)"


def _compile_keyword_pattern(keywords: Iterable[str]) -> re.Pattern[str]:
    parts = [_keyword_to_pattern(keyword) for keyword in keywords if keyword and keyword.strip()]
    if not parts:
        return re.compile(r"$^")
    return re.compile("|".join(parts), re.IGNORECASE)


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
ZONING_COMMERCIAL_PATTERN = _compile_keyword_pattern(
    ("COMMERCIAL", "OFFICE", "RETAIL", "MIXED USE")
)


def _match_owner_signal(text: str) -> tuple[str | None, str | None]:
    if not text:
        return None, None
    if RESIDENTIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_RESIDENTIAL, "owner keyword indicates apartments or residential use"
    if INSTITUTIONAL_PATTERN.search(text):
        return CURRENT_USE_INSTITUTIONAL, "owner keyword indicates school, church, hospital, or civic use"
    if INDUSTRIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_INDUSTRIAL, "owner keyword indicates industrial or logistics operations"
    if COMMERCIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_COMMERCIAL, "owner keyword indicates commercial operations"
    if VACANT_PATTERN.search(text):
        return CURRENT_USE_LIKELY_VACANT, "owner keyword indicates land, ranch, farm, tract, or vacant holding"
    if HOLDING_PATTERN.search(text):
        return CURRENT_USE_HOLDING_ENTITY, "owner name looks like a holding or development entity"
    return None, None


def _match_zoning_signal(text: str) -> tuple[str | None, str | None]:
    if not text:
        return None, None
    if ZONING_RESIDENTIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_RESIDENTIAL, "zoning text indicates residential entitlement"
    if ZONING_INSTITUTIONAL_PATTERN.search(text):
        return CURRENT_USE_INSTITUTIONAL, "zoning text indicates institutional or civic use"
    if ZONING_INDUSTRIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_INDUSTRIAL, "zoning text indicates industrial entitlement"
    if ZONING_COMMERCIAL_PATTERN.search(text):
        return CURRENT_USE_ACTIVE_COMMERCIAL, "zoning text indicates commercial entitlement"
    return None, None


def infer_current_land_use(
    *,
    owner_name: object,
    owner_type: object = None,
    zoning: object = None,
) -> dict[str, str]:
    owner_text = normalize_owner_name(owner_name)
    zoning_text = normalize_owner_name(zoning)
    owner_type_norm = normalize_owner_type(owner_type)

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

        if owner_label in {
            CURRENT_USE_ACTIVE_RESIDENTIAL,
            CURRENT_USE_ACTIVE_COMMERCIAL,
            CURRENT_USE_INSTITUTIONAL,
        }:
            screen = CURRENT_USE_BLOCKED
            confidence = "high"
        elif owner_label == CURRENT_USE_ACTIVE_INDUSTRIAL:
            screen = CURRENT_USE_REVIEW
            confidence = "moderate"
        elif owner_label == CURRENT_USE_LIKELY_VACANT:
            screen = CURRENT_USE_LIKELY_CLEAR
            confidence = "moderate"
        elif owner_label == CURRENT_USE_HOLDING_ENTITY:
            screen = CURRENT_USE_REVIEW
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

        reason_text = ". ".join(part for part in reasons if part).strip() or "Current use inferred from owner name."
        return {
            "current_use_label": owner_label,
            "current_use_screen": screen,
            "current_use_confidence": confidence,
            "current_use_reason": reason_text,
        }

    if zoning_label:
        screen = CURRENT_USE_REVIEW
        if zoning_label in {
            CURRENT_USE_ACTIVE_RESIDENTIAL,
            CURRENT_USE_ACTIVE_COMMERCIAL,
            CURRENT_USE_INSTITUTIONAL,
        }:
            screen = CURRENT_USE_BLOCKED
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


def annotate_current_land_use(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if out.empty:
        out["current_use_label"] = pd.Series(dtype="string")
        out["current_use_screen"] = pd.Series(dtype="string")
        out["current_use_confidence"] = pd.Series(dtype="string")
        out["current_use_reason"] = pd.Series(dtype="string")
        return out

    owner_series = (
        out.get("owner_name", out.get("OWNER_NAME", pd.Series("", index=out.index)))
        .fillna("")
        .astype(str)
    )
    owner_type_series = out.get("owner_type", pd.Series("", index=out.index)).fillna("").astype(str)
    zoning_series = out.get("zoning", pd.Series("", index=out.index)).fillna("").astype(str)

    inferred = [
        infer_current_land_use(owner_name=owner, owner_type=owner_type, zoning=zoning)
        for owner, owner_type, zoning in zip(owner_series, owner_type_series, zoning_series)
    ]
    inferred_df = pd.DataFrame(inferred, index=out.index)
    for column in ("current_use_label", "current_use_screen", "current_use_confidence", "current_use_reason"):
        out[column] = inferred_df.get(column, "").fillna("").astype("string")
    return out
