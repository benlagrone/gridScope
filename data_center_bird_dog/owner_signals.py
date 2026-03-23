from __future__ import annotations

import re

import pandas as pd

from .current_land_use import (
    CURRENT_USE_ACTIVE_COMMERCIAL,
    CURRENT_USE_ACTIVE_INDUSTRIAL,
    CURRENT_USE_ACTIVE_RESIDENTIAL,
    CURRENT_USE_HOLDING_ENTITY,
    CURRENT_USE_INSTITUTIONAL,
    CURRENT_USE_LIKELY_VACANT,
    CURRENT_USE_UTILITY_GOVERNMENT,
)
from .owner_classification import OWNER_TYPE_GOVERNMENT, OWNER_TYPE_UTILITY, normalize_owner_name


SELLER_SIGNAL_HIGH = "HIGH"
SELLER_SIGNAL_MEDIUM = "MEDIUM"
SELLER_SIGNAL_LOW = "LOW"
SELLER_SIGNAL_UNKNOWN = "UNKNOWN"

TRUST_PATTERN = re.compile(r"\b(?:TRUST|ESTATE|HEIRS|FAMILY)\b", re.IGNORECASE)
VACANT_OWNER_PATTERN = re.compile(r"\b(?:LAND|TRACT|RANCH|FARM|ACRES)\b", re.IGNORECASE)
HOLDING_OWNER_PATTERN = re.compile(
    r"\b(?:HOLDINGS|PROPERTIES|INVESTMENTS|CAPITAL|DEVELOPMENT|PARTNERS)\b",
    re.IGNORECASE,
)


def infer_owner_signal(
    *,
    owner_name: object,
    owner_type: object = None,
    current_use_label: object = None,
) -> dict[str, str]:
    owner_text = normalize_owner_name(owner_name)
    owner_type_text = str(owner_type or "").strip().upper()
    current_use_text = str(current_use_label or "").strip()

    if owner_type_text == OWNER_TYPE_UTILITY or current_use_text == CURRENT_USE_UTILITY_GOVERNMENT:
        return {
            "seller_signal": SELLER_SIGNAL_LOW,
            "owner_profile": "Utility / Government Control",
            "seller_signal_reason": "Utility or public ownership usually makes site acquisition unlikely.",
        }
    if owner_type_text == OWNER_TYPE_GOVERNMENT:
        return {
            "seller_signal": SELLER_SIGNAL_LOW,
            "owner_profile": "Utility / Government Control",
            "seller_signal_reason": "Government ownership usually means low acquisition likelihood.",
        }
    if current_use_text == CURRENT_USE_ACTIVE_RESIDENTIAL:
        return {
            "seller_signal": SELLER_SIGNAL_LOW,
            "owner_profile": "Active Residential Use",
            "seller_signal_reason": "Active residential or multifamily use usually creates high acquisition friction.",
        }
    if current_use_text in {CURRENT_USE_ACTIVE_COMMERCIAL, CURRENT_USE_INSTITUTIONAL}:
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


def annotate_owner_signals(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if out.empty:
        out["seller_signal"] = pd.Series(dtype="string")
        out["owner_profile"] = pd.Series(dtype="string")
        out["seller_signal_reason"] = pd.Series(dtype="string")
        return out

    owner_series = out.get("owner_name", pd.Series("", index=out.index)).fillna("").astype(str)
    owner_type_series = out.get("owner_type", pd.Series("", index=out.index)).fillna("").astype(str)
    current_use_series = out.get("current_use_label", pd.Series("", index=out.index)).fillna("").astype(str)

    inferred = [
        infer_owner_signal(owner_name=owner, owner_type=owner_type, current_use_label=current_use)
        for owner, owner_type, current_use in zip(owner_series, owner_type_series, current_use_series)
    ]
    inferred_df = pd.DataFrame(inferred, index=out.index)
    for column in ("seller_signal", "owner_profile", "seller_signal_reason"):
        out[column] = inferred_df.get(column, "").fillna("").astype("string")
    return out
