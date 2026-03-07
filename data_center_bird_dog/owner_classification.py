from __future__ import annotations

import re
from typing import Iterable

import pandas as pd

OWNER_TYPE_UTILITY = "UTILITY"
OWNER_TYPE_GOVERNMENT = "GOVERNMENT"
OWNER_TYPE_PRIVATE = "PRIVATE"
OWNER_TYPE_CORPORATE = "CORPORATE"
OWNER_TYPE_UNKNOWN = "UNKNOWN"

OWNER_TYPES = (
    OWNER_TYPE_UTILITY,
    OWNER_TYPE_GOVERNMENT,
    OWNER_TYPE_PRIVATE,
    OWNER_TYPE_CORPORATE,
    OWNER_TYPE_UNKNOWN,
)

DEFAULT_EXCLUDED_OWNER_TYPES = (
    OWNER_TYPE_UTILITY,
    OWNER_TYPE_GOVERNMENT,
)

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


def _keyword_to_pattern(keyword: str) -> str:
    escaped = re.escape(keyword.strip().upper())
    escaped = escaped.replace(r"\ ", r"\s+")
    escaped = escaped.replace(r"\-", r"[-\s]*")
    return rf"(?<!\w){escaped}(?!\w)"


def _compile_keyword_pattern(keywords: Iterable[str]) -> re.Pattern[str]:
    parts = [_keyword_to_pattern(keyword) for keyword in keywords if keyword and keyword.strip()]
    if not parts:
        # Always-false pattern.
        return re.compile(r"$^")
    return re.compile("|".join(parts), re.IGNORECASE)


UTILITY_PATTERN = _compile_keyword_pattern(UTILITY_KEYWORDS)
GOVERNMENT_PATTERN = _compile_keyword_pattern(GOVERNMENT_KEYWORDS)
PRIVATE_PATTERN = _compile_keyword_pattern(PRIVATE_KEYWORDS)

# Corporate-like entity marker used for display/routing flags.
CORPORATE_MARKER_PATTERN = re.compile(
    r"\b(?:LLC|INC|LTD|LP|LLP|CORP|CORPORATION|HOLDINGS|PROPERTIES|INVESTMENTS|CAPITAL|DEVELOPMENT|COMPANY|CO\.)\b",
    re.IGNORECASE,
)


def normalize_owner_name(owner_name: object) -> str:
    if owner_name is None:
        return ""
    text = str(owner_name).strip()
    if not text:
        return ""
    return re.sub(r"\s+", " ", text.upper())


def classify_owner_name(owner_name: object) -> str:
    normalized = normalize_owner_name(owner_name)
    if not normalized:
        return OWNER_TYPE_UNKNOWN
    if UTILITY_PATTERN.search(normalized):
        return OWNER_TYPE_UTILITY
    if GOVERNMENT_PATTERN.search(normalized):
        return OWNER_TYPE_GOVERNMENT
    if PRIVATE_PATTERN.search(normalized):
        return OWNER_TYPE_PRIVATE
    return OWNER_TYPE_UNKNOWN


def classify_owner_series(owner_series: pd.Series) -> pd.Series:
    return (
        owner_series.fillna("")
        .astype(str)
        .map(classify_owner_name)
        .astype("string")
    )


def owner_is_corporate_series(owner_normalized_series: pd.Series) -> pd.Series:
    return owner_normalized_series.fillna("").astype(str).str.contains(
        CORPORATE_MARKER_PATTERN,
        regex=True,
        na=False,
    )


def normalize_owner_type(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    return text if text in OWNER_TYPES else None
