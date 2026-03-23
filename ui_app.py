#!/usr/bin/env python3
from __future__ import annotations

from dataclasses import asdict
from io import BytesIO
import json
import os
from pathlib import Path
import re
from typing import Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
import zipfile

import geopandas as gpd
import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st
import streamlit.components.v1 as components
from sqlalchemy import func, select

from data_center_bird_dog.config import AppConfig, load_config
from data_center_bird_dog.current_land_use import (
    CURRENT_USE_BLOCKED,
    annotate_current_land_use,
)
from data_center_bird_dog.env_loader import load_project_dotenv
from data_center_bird_dog.gmail_draft_service import (
    GmailDraftError,
    allowed_gmail_workspace_domain,
    create_gmail_draft,
    create_gmail_drafts,
    gmail_draft_status,
    gmail_drafts_folder_url,
)
from data_center_bird_dog.google_sheets_drawer_store import (
    DrawerStoreError,
    drawer_local_store_path,
    load_drawer_records,
    drawer_store_backend,
    drawer_sheet_url,
    load_drawer_record,
    upsert_drawer_record,
)
from data_center_bird_dog.owner_classification import (
    OWNER_TYPE_GOVERNMENT,
    OWNER_TYPE_UTILITY,
    classify_owner_series,
    normalize_owner_name,
    owner_is_corporate_series,
)
from data_center_bird_dog.owner_signals import annotate_owner_signals
from data_center_bird_dog.persistence import initialize_database
from data_center_bird_dog.pipeline import run_pipeline

load_project_dotenv()


APP_TITLE = "GridScope 25MW Site Explorer"
DEFAULT_CONFIG = os.getenv("UI_DEFAULT_CONFIG", "config.real.tx.yaml")
TARGET_CAPACITY_MW = float(os.getenv("UI_TARGET_CAPACITY_MW", "25"))
DEFAULT_OUTBOUND_SENDER_NAME = os.getenv("UI_OUTBOUND_SENDER_NAME", "").strip()
DEFAULT_OUTBOUND_SENDER_EMAIL = os.getenv("UI_OUTBOUND_SENDER_EMAIL", "").strip()
DEFAULT_OUTBOUND_SENDER_PHONE = os.getenv("UI_OUTBOUND_SENDER_PHONE", "").strip()
DEFAULT_UTILITY_CAPACITY_PATH = os.getenv(
    "UI_UTILITY_CAPACITY_PATH",
    "real_outputs/utility_capacity_enrichment.csv",
)
ADDRESS_LOOKUP_ENABLED = os.getenv("UI_ADDRESS_LOOKUP_ENABLED", "true").strip().lower() not in {
    "0",
    "false",
    "no",
    "off",
}
try:
    ADDRESS_LOOKUP_TIMEOUT_SECONDS = float(os.getenv("UI_ADDRESS_LOOKUP_TIMEOUT_SECONDS", "5").strip() or "5")
except ValueError:
    ADDRESS_LOOKUP_TIMEOUT_SECONDS = 5.0
ADDRESS_LOOKUP_NOMINATIM_URL = os.getenv(
    "UI_ADDRESS_LOOKUP_NOMINATIM_URL",
    "https://nominatim.openstreetmap.org/reverse",
).strip()
ADDRESS_LOOKUP_USER_AGENT = os.getenv(
    "UI_ADDRESS_LOOKUP_USER_AGENT",
    "GridScope/1.0 (parcel-address-resolution)",
).strip()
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

METRO_MARKET_POINT_MAP = {
    "Dallas": {"load_zone": "LZ_NORTH", "hub": "HB_NORTH"},
    "Houston": {"load_zone": "LZ_HOUSTON", "hub": "HB_HOUSTON"},
}
METRO_MOLTBOT_DEFAULTS = {
    "Dallas": {"utility_name": "Oncor", "territory": "DFW"},
    "Houston": {"utility_name": "CenterPoint", "territory": "Houston"},
}
UTILITY_LARGE_LOAD_CONTACTS = {
    "oncor": {
        "utility_display_name": "Oncor Electric Delivery",
        "phone": "888-313-4747",
        "email": "EcoDev@oncor.com",
        "ask_for": "Large Commercial / Economic Development - New Load Inquiry",
        "reference_url": "https://www.oncor.com/content/oncorwww/us/en/home/about-us/economic-development.html",
    },
    "centerpoint": {
        "utility_display_name": "CenterPoint Energy",
        "phone": "713-207-1111",
        "email": "EcoDevRFI@CenterPointEnergy.com",
        "ask_for": "Economic Development / Large Load Planning",
        "reference_url": "https://www.centerpointenergy.com/en-us/business/services/electric-utility/economic-development?sa=HO",
    },
}
UTILITY_CONTACT_ALIASES = {
    "oncor": "oncor",
    "oncor electric delivery": "oncor",
    "centerpoint": "centerpoint",
    "centerpoint energy": "centerpoint",
    "centerpoint energy houston electric": "centerpoint",
}
PORTAL_REFERENCE_CATALOG: list[dict[str, str]] = [
    {
        "category": "Electric Utility",
        "portal_name": "CenterPoint New Service / ESI ID Request",
        "metro_scope": "Houston",
        "url": "https://www.centerpointenergy.com/en-us/CustomerService/Pages/CNP_Forms/ESI_ID_Electric_Request.aspx?au=res&sa=HO",
        "objective": "Open service request and obtain utility service identifiers.",
    },
    {
        "category": "Electric Utility",
        "portal_name": "CenterPoint ESR Portal",
        "metro_scope": "Houston",
        "url": "https://esrportal.centerpointenergy.com/new-esr/",
        "objective": "Submit and track electric service requests for parcel-level power needs.",
    },
    {
        "category": "Electric Utility",
        "portal_name": "CenterPoint Service Standards",
        "metro_scope": "Houston",
        "url": "https://www.centerpointenergy.com/en-us/documents/service-standards.pdf",
        "objective": "Validate standards, design constraints, and utility requirements.",
    },
    {
        "category": "Electric Utility",
        "portal_name": "Oncor New Construction Portal",
        "metro_scope": "Dallas/DFW",
        "url": "https://www.oncor.com/newconstructionportal/new-service",
        "objective": "Submit new-load or construction service requests in Oncor territory.",
    },
    {
        "category": "Electric Utility",
        "portal_name": "Oncor New Construction Resources",
        "metro_scope": "Dallas/DFW",
        "url": "https://www.oncor.com/content/oncorwww/us/en/home/constructionanddevelopment/new-construction.html",
        "objective": "Reference forms, process guidance, and requirements for new service.",
    },
    {
        "category": "Electric Utility",
        "portal_name": "Oncor Transmission Interconnection Standard",
        "metro_scope": "Dallas/DFW",
        "url": "https://www.oncor.com/content/dam/oncorwww/documents/about-us/transmission-system/determining-the-need-for-new-lines/Retail%20Customer%20-%20Oncor%20Standard%20520-106%20%28formerly%20500-251%29.pdf.coredownload.pdf",
        "objective": "Review transmission-level interconnection standards (69kV+).",
    },
    {
        "category": "Electric Utility",
        "portal_name": "AEP Texas New Service Portal",
        "metro_scope": "Texas",
        "url": "https://www.aeptexas.com/business/builders/newservice",
        "objective": "Submit service inquiries for sites in AEP Texas territory.",
    },
    {
        "category": "ERCOT & Regulatory",
        "portal_name": "ERCOT Large Load Integration",
        "metro_scope": "Texas",
        "url": "https://www.ercot.com/services/rq/large-load-integration",
        "objective": "Track and align large-load integration requirements and process steps.",
    },
    {
        "category": "ERCOT & Regulatory",
        "portal_name": "ERCOT Large Load Working Group",
        "metro_scope": "Texas",
        "url": "https://www.ercot.com/committees/tac/llwg",
        "objective": "Monitor current market and planning discussions affecting large loads.",
    },
    {
        "category": "ERCOT & Regulatory",
        "portal_name": "PUCT TDU Directory",
        "metro_scope": "Texas",
        "url": "https://www.puc.texas.gov/industry/electric/directories/tdu/search_tdu/Default.aspx",
        "objective": "Confirm utility territory and regulated transmission/distribution providers.",
    },
    {
        "category": "Planning & Zoning",
        "portal_name": "City of Houston Planning & Development",
        "metro_scope": "Houston",
        "url": "https://www.houstonplanning.com/",
        "objective": "Review zoning, permitting, and planning requirements.",
    },
    {
        "category": "Planning & Zoning",
        "portal_name": "Harris County",
        "metro_scope": "Houston",
        "url": "https://www.harriscountytx.gov/",
        "objective": "Validate county-level planning, permitting, and jurisdictional constraints.",
    },
    {
        "category": "Planning & Zoning",
        "portal_name": "Dallas Planning & Urban Design",
        "metro_scope": "Dallas/DFW",
        "url": "https://dallascityhall.com/departments/pnv/Pages/default.aspx",
        "objective": "Confirm city planning and land-use controls in Dallas.",
    },
    {
        "category": "Planning & Zoning",
        "portal_name": "Dallas County",
        "metro_scope": "Dallas/DFW",
        "url": "https://www.dallascounty.org/",
        "objective": "Validate county-level zoning and permitting dependencies.",
    },
    {
        "category": "Water & Public Works",
        "portal_name": "Houston Water",
        "metro_scope": "Houston",
        "url": "https://www.houstonwater.org/",
        "objective": "Assess water/sewer service availability and infrastructure process.",
    },
    {
        "category": "Water & Public Works",
        "portal_name": "Dallas Water Utilities",
        "metro_scope": "Dallas/DFW",
        "url": "https://dallascityhall.com/departments/waterutilities/Pages/default.aspx",
        "objective": "Assess water utility service and approval pathways for the parcel.",
    },
    {
        "category": "Fiber Providers",
        "portal_name": "AT&T Business",
        "metro_scope": "Texas",
        "url": "https://www.business.att.com/",
        "objective": "Start enterprise fiber and connectivity qualification for target address.",
    },
    {
        "category": "Fiber Providers",
        "portal_name": "Lumen Business",
        "metro_scope": "Texas",
        "url": "https://www.lumen.com/en-us/business.html",
        "objective": "Request carrier availability and backbone options.",
    },
    {
        "category": "Fiber Providers",
        "portal_name": "Zayo",
        "metro_scope": "Texas",
        "url": "https://www.zayo.com/",
        "objective": "Assess long-haul and metro fiber access around the parcel.",
    },
    {
        "category": "Fiber Providers",
        "portal_name": "Crown Castle",
        "metro_scope": "Texas",
        "url": "https://www.crowncastle.com/",
        "objective": "Check fiber and edge-infrastructure proximity and service options.",
    },
]
UTILITY_UNKNOWN_VALUES = {"", "unknown", "n/a", "na", "none", "null"}
DRAWER_STATUS_OPTIONS = ["New", "Researching", "Contacted", "Underwritten", "LOI", "Pass"]
DRAWER_PRIORITY_OPTIONS = ["High", "Medium", "Low"]
DRAWER_EVALUATION_OUTCOME_OPTIONS = ["Unscored", "Advance", "Review", "Pass"]
DRAWER_RISK_OPTIONS = ["Unknown", "Low", "Medium", "High"]
ADDRESS_PLACEHOLDER_VALUES = {
    "",
    "unknown address",
    "unknown",
    "n/a",
    "na",
    "none",
    "null",
    "address pending (parcel-only reference)",
}
PARCEL_ADDRESS_FIELD_CANDIDATES = (
    "address",
    "Address",
    "Situs_Addr",
    "SITUS_ADDR",
    "SITUSADDR",
    "SITE_ADDR",
    "site_addr",
    "PropertyAddress",
    "FullAddress",
    "prop_address",
    "LOCADDR",
    "location",
)


def _is_running_in_docker() -> bool:
    return Path("/.dockerenv").exists()


def _is_running_on_cloud_run() -> bool:
    return bool(os.getenv("K_SERVICE", "").strip())


def _is_localhost_url(url: str) -> bool:
    host = (urlsplit((url or "").strip()).hostname or "").strip().lower()
    return host in {"localhost", "127.0.0.1", "::1"}


def _outreach_address(address: str, parcel_id: str) -> str:
    candidate = str(address or "").strip()
    if candidate.lower() in ADDRESS_PLACEHOLDER_VALUES:
        parcel_ref = str(parcel_id or "").strip()
        if parcel_ref:
            return f"Parcel ID {parcel_ref} (address pending)"
        return "Address pending"
    return candidate


def _normalized_site_address(address: str) -> str:
    candidate = re.sub(r"\s+", " ", str(address or "").strip())
    lowered = candidate.lower()
    if (
        not candidate
        or lowered in ADDRESS_PLACEHOLDER_VALUES | {"nan", "nat", "none"}
        or "address pending" in lowered
    ):
        return ""
    return candidate


def _normalized_state_code(state_value: str) -> str:
    candidate = _normalized_site_address(state_value)
    if not candidate:
        return ""
    if len(candidate) == 2:
        return candidate.upper()
    return US_STATE_NAME_TO_CODE.get(candidate.lower(), candidate)


def _format_reverse_geocoded_address(payload: dict[str, object]) -> str:
    address_bits = payload.get("address")
    if not isinstance(address_bits, dict):
        return _normalized_site_address(str(payload.get("display_name", "")))

    street_number = _normalized_site_address(str(address_bits.get("house_number", "")))
    road_name = _normalized_site_address(
        str(
            address_bits.get("road")
            or address_bits.get("pedestrian")
            or address_bits.get("residential")
            or address_bits.get("footway")
            or ""
        )
    )
    street = " ".join(part for part in (street_number, road_name) if part).strip()
    city = _normalized_site_address(
        str(
            address_bits.get("city")
            or address_bits.get("town")
            or address_bits.get("village")
            or address_bits.get("hamlet")
            or address_bits.get("municipality")
            or address_bits.get("suburb")
            or ""
        )
    )
    state_code = _normalized_state_code(str(address_bits.get("state_code") or address_bits.get("state") or ""))
    postcode = _normalized_site_address(str(address_bits.get("postcode", "")))

    parts = [part for part in (street, city) if part]
    state_postcode = " ".join(part for part in (state_code, postcode) if part).strip()
    if state_postcode:
        parts.append(state_postcode)
    if parts:
        return ", ".join(parts)
    return _normalized_site_address(str(payload.get("display_name", "")))


@st.cache_data(show_spinner=False, ttl=60 * 60 * 24 * 7)
def _reverse_geocode_address(lat: float, lon: float) -> dict[str, str]:
    if (
        not ADDRESS_LOOKUP_ENABLED
        or np.isnan(lat)
        or np.isnan(lon)
        or not ADDRESS_LOOKUP_NOMINATIM_URL
    ):
        return {"address": "", "address_source": "", "display_name": ""}

    query = urlencode(
        {
            "format": "jsonv2",
            "lat": f"{float(lat):.6f}",
            "lon": f"{float(lon):.6f}",
            "zoom": "18",
            "addressdetails": "1",
        }
    )
    request = Request(
        f"{ADDRESS_LOOKUP_NOMINATIM_URL}?{query}",
        headers={
            "Accept": "application/json",
            "User-Agent": ADDRESS_LOOKUP_USER_AGENT or "GridScope/1.0",
        },
    )
    try:
        with urlopen(request, timeout=ADDRESS_LOOKUP_TIMEOUT_SECONDS) as response:
            payload = json.load(response)
    except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError):
        return {"address": "", "address_source": "", "display_name": ""}

    if not isinstance(payload, dict):
        return {"address": "", "address_source": "", "display_name": ""}

    resolved_address = _format_reverse_geocoded_address(payload)
    return {
        "address": resolved_address,
        "address_source": "reverse_geocode_nominatim" if resolved_address else "",
        "display_name": _normalized_site_address(str(payload.get("display_name", ""))),
    }


def _format_coordinate_pair(lat: float, lon: float) -> str:
    if np.isnan(lat) or np.isnan(lon):
        return ""
    return f"{lat:.6f}, {lon:.6f}"


def _site_location_context(
    row: pd.Series,
    *,
    allow_reverse_geocode: bool = True,
) -> dict[str, str]:
    parcel_id = _row_first_nonempty_value(row, ("parcel_id",), default="")
    address = _normalized_site_address(
        _row_first_nonempty_value(
            row,
            (
                "resolved_site_address",
                "site_address",
                "address",
                "parcel_site_address",
                "Situs_Addr",
                "SITE_ADDR",
                "PropertyAddress",
                "FullAddress",
                "prop_address",
            ),
            default="",
        )
    )
    lat = _row_first_numeric_value(row, ("lat", "latitude"), default=float("nan"))
    lon = _row_first_numeric_value(row, ("lon", "longitude"), default=float("nan"))
    coordinates = _format_coordinate_pair(lat, lon)
    maps_url = _google_maps_link_url(lat, lon) if coordinates else ""
    address_source = _row_first_nonempty_value(row, ("resolved_address_source", "address_source"), default="")

    if allow_reverse_geocode and not address and coordinates:
        reverse_geocode = _reverse_geocode_address(round(lat, 6), round(lon, 6))
        address = _normalized_site_address(reverse_geocode.get("address", ""))
        if address:
            address_source = _normalized_site_address(reverse_geocode.get("address_source", ""))

    if address:
        location_label = address
    elif coordinates:
        location_label = f"Approximate parcel centroid: {coordinates}"
    else:
        location_label = _outreach_address("", parcel_id)

    return {
        "address": address,
        "coordinates": coordinates,
        "google_maps_url": maps_url,
        "location_label": location_label,
        "address_source": address_source,
    }


def _default_moltbot_api_url() -> str:
    configured = os.getenv("UI_MOLTBOT_API_URL", "").strip().rstrip("/")
    if configured:
        return configured
    if _is_running_in_docker():
        return "http://host.docker.internal:18889"
    return "http://localhost:18889"


def _moltbot_api_url_candidates(configured_url: str) -> list[str]:
    base_url = (configured_url or "").strip().rstrip("/")
    if not base_url:
        return [_default_moltbot_api_url()]

    candidates = [base_url]
    if not _is_running_in_docker():
        return candidates

    parsed = urlsplit(base_url)
    host = (parsed.hostname or "").strip().lower()
    if host not in {"localhost", "127.0.0.1", "::1"}:
        return candidates

    for fallback_host in ("host.docker.internal", "gridscope-moltbot-nginx-1"):
        netloc = fallback_host
        if parsed.port:
            netloc = f"{fallback_host}:{parsed.port}"
        fallback_url = urlunsplit(
            (
                parsed.scheme or "http",
                netloc,
                parsed.path,
                parsed.query,
                parsed.fragment,
            )
        ).rstrip("/")
        if fallback_url not in candidates:
            candidates.append(fallback_url)
    return candidates


def _sql_escape(value: str) -> str:
    return str(value).replace("'", "''")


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
          .drawer-shell {{
            border: 1px solid var(--stroke);
            border-radius: 14px;
            padding: 0.85rem 0.8rem;
            background: var(--panel);
            position: sticky;
            top: 0.9rem;
          }}
          .drawer-row {{
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 0.7rem;
            margin: 0.3rem 0;
            border-bottom: 1px dashed rgba(127, 152, 143, 0.25);
            padding-bottom: 0.25rem;
          }}
          .drawer-label {{
            color: var(--ink-soft);
            font-size: 0.82rem;
            text-transform: uppercase;
            letter-spacing: 0.03em;
          }}
          .drawer-value {{
            text-align: right;
            font-family: "IBM Plex Mono", monospace;
            font-size: 0.86rem;
            color: var(--ink);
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


def _query_param_value(name: str) -> str:
    value = st.query_params.get(name, "")
    if isinstance(value, list):
        if not value:
            return ""
        value = value[0]
    return str(value).strip()


def _query_param_bool(name: str, *, default: bool = False) -> bool:
    raw = _query_param_value(name).lower()
    if not raw:
        return default
    if raw in {"1", "true", "t", "yes", "y", "on"}:
        return True
    if raw in {"0", "false", "f", "no", "n", "off"}:
        return False
    return default


def _mask_text(value: str, *, prefix: int = 2, suffix: int = 2) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) <= prefix + suffix:
        return "*" * len(text)
    middle_len = len(text) - prefix - suffix
    return f"{text[:prefix]}{'*' * middle_len}{text[-suffix:]}"


def _display_parcel_id(parcel_id: str, *, obscure_identity: bool) -> str:
    text = str(parcel_id or "").strip()
    if not text:
        return "--"
    if not obscure_identity:
        return text
    return _mask_text(text, prefix=2, suffix=2)


def _display_owner_name(owner_name: str, *, obscure_identity: bool) -> str:
    text = str(owner_name or "").strip()
    if not text:
        return "--"
    if not obscure_identity:
        return text
    return _mask_text(text, prefix=1, suffix=1)


def _with_identity_display_columns(df: pd.DataFrame, *, obscure_identity: bool) -> pd.DataFrame:
    out = df.copy()
    if "parcel_id" in out.columns:
        out["parcel_id_display"] = (
            out["parcel_id"]
            .fillna("")
            .astype(str)
            .map(lambda value: _display_parcel_id(value, obscure_identity=obscure_identity))
        )
    else:
        out["parcel_id_display"] = "--"

    if "owner_name" in out.columns:
        out["owner_name_display"] = (
            out["owner_name"]
            .fillna("")
            .astype(str)
            .map(lambda value: _display_owner_name(value, obscure_identity=obscure_identity))
        )
    else:
        out["owner_name_display"] = "--"
    return out


def _obscure_identity_for_display(df: pd.DataFrame, *, obscure_identity: bool) -> pd.DataFrame:
    if not obscure_identity:
        return df
    out = df.copy()
    if "parcel_id" in out.columns:
        out["parcel_id"] = (
            out["parcel_id"]
            .fillna("")
            .astype(str)
            .map(lambda value: _display_parcel_id(value, obscure_identity=True))
        )
    if "owner_name" in out.columns:
        out["owner_name"] = (
            out["owner_name"]
            .fillna("")
            .astype(str)
            .map(lambda value: _display_owner_name(value, obscure_identity=True))
        )
    if "OWNER_NAME" in out.columns:
        out["OWNER_NAME"] = (
            out["OWNER_NAME"]
            .fillna("")
            .astype(str)
            .map(lambda value: _display_owner_name(value, obscure_identity=True))
        )
    return out


def _build_property_profile_url(parcel_id: str, *, obscure_identity: bool = False) -> str:
    normalized_id = str(parcel_id or "").strip()
    query_parts = ["view=property_profile"]
    if normalized_id:
        query_parts.append(f"parcel_id={quote_plus(normalized_id)}")
    if obscure_identity:
        query_parts.append("obscure=1")
    return "?" + "&".join(query_parts)


def _infer_metro_label_from_config(config_path: str) -> str:
    name = Path(config_path).name.lower()
    if "houston" in name:
        return "Houston"
    if "tx" in name or "dallas" in name:
        return "Dallas"
    return "Metro"


def _find_latest_better_sources_dir(base_dir: str = "data_sources") -> Path | None:
    root = Path(base_dir)
    if not root.exists():
        return None
    candidates = sorted(
        [path for path in root.glob("better_sources_*") if path.is_dir()],
        reverse=True,
    )
    return candidates[0] if candidates else None


def _first_file_match(directory: Path, pattern: str) -> Path | None:
    matches = sorted(directory.glob(pattern))
    return matches[0] if matches else None


def _load_zipped_csv(path: Path) -> pd.DataFrame:
    with zipfile.ZipFile(path) as archive:
        csv_names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if not csv_names:
            return pd.DataFrame()
        with archive.open(csv_names[0]) as fh:
            return pd.read_csv(fh)


def _load_zipped_xlsx(path: Path) -> pd.DataFrame:
    with zipfile.ZipFile(path) as archive:
        xlsx_names = [name for name in archive.namelist() if name.lower().endswith(".xlsx")]
        if not xlsx_names:
            return pd.DataFrame()
        with archive.open(xlsx_names[0]) as fh:
            payload = fh.read()
    try:
        return pd.read_excel(BytesIO(payload))
    except Exception:
        # Optional dependency `openpyxl` may be unavailable in some environments.
        return pd.DataFrame()


def _first_matching_column_by_tokens(df: pd.DataFrame, token_groups: tuple[tuple[str, ...], ...]) -> str | None:
    normalized = {col: str(col).strip().lower() for col in df.columns}
    for tokens in token_groups:
        for col, low in normalized.items():
            if all(token in low for token in tokens):
                return col
    return None


def _extract_point_metric(
    df: pd.DataFrame,
    *,
    point_name: str,
    value_col_tokens: tuple[tuple[str, ...], ...],
) -> float | None:
    if df.empty:
        return None

    # Wide-form fallback: values already in a column named for the point.
    if point_name in df.columns:
        values = pd.to_numeric(df[point_name], errors="coerce").dropna()
        if not values.empty:
            return float(values.mean())

    name_col = _first_matching_column_by_tokens(
        df,
        (
            ("settlement", "point", "name"),
            ("settlement", "point"),
            ("hub",),
            ("zone",),
            ("name",),
        ),
    )
    value_col = _first_matching_column_by_tokens(df, value_col_tokens)
    if name_col is None or value_col is None:
        numeric_candidates = [
            col
            for col in df.columns
            if pd.api.types.is_numeric_dtype(df[col])
        ]
        if name_col is None or not numeric_candidates:
            return None
        value_col = numeric_candidates[0]

    mask = df[name_col].fillna("").astype(str).str.strip().str.upper().eq(point_name.upper())
    subset = pd.to_numeric(df.loc[mask, value_col], errors="coerce").dropna()
    if subset.empty:
        return None
    return float(subset.mean())


@st.cache_data(show_spinner=False)
def _load_market_signal_summary(base_dir: str = "data_sources") -> pd.DataFrame:
    out = pd.DataFrame({"metro": list(METRO_MARKET_POINT_MAP.keys())})
    out["market_data_bundle"] = ""
    out["spp_lz_latest"] = np.nan
    out["spp_hub_latest"] = np.nan
    out["spp_lz_hub_spread"] = np.nan
    out["dam_shadow_p95"] = np.nan
    out["dam_shadow_max"] = np.nan
    out["rtm_spp_mean"] = np.nan
    out["rtm_adder_p90"] = np.nan
    out["rtm_mcpc_p90"] = np.nan
    out["market_signal_score"] = np.nan
    out["market_signal_tier"] = "UNKNOWN"

    bundle = _find_latest_better_sources_dir(base_dir=base_dir)
    if bundle is None:
        return out
    out["market_data_bundle"] = str(bundle)

    emil_root = bundle / "ercot" / "emil_targets"

    # NP6-905 settlement point prices (latest interval).
    np6905_zip = _first_file_match(emil_root / "np6-905-cd" / "latest", "*.zip")
    if np6905_zip and np6905_zip.exists():
        try:
            np6905 = _load_zipped_csv(np6905_zip)
            if not np6905.empty and {"DeliveryDate", "DeliveryHour", "DeliveryInterval"}.issubset(np6905.columns):
                tmp = np6905.copy()
                tmp["_delivery_date"] = pd.to_datetime(tmp["DeliveryDate"], errors="coerce")
                tmp["_delivery_hour"] = pd.to_numeric(tmp["DeliveryHour"], errors="coerce")
                tmp["_delivery_interval"] = pd.to_numeric(tmp["DeliveryInterval"], errors="coerce")
                latest_date = tmp["_delivery_date"].max()
                latest_hour = tmp.loc[tmp["_delivery_date"].eq(latest_date), "_delivery_hour"].max()
                latest_int = tmp.loc[
                    tmp["_delivery_date"].eq(latest_date) & tmp["_delivery_hour"].eq(latest_hour),
                    "_delivery_interval",
                ].max()
                latest = tmp.loc[
                    tmp["_delivery_date"].eq(latest_date)
                    & tmp["_delivery_hour"].eq(latest_hour)
                    & tmp["_delivery_interval"].eq(latest_int)
                ].copy()
            else:
                latest = np6905

            latest["SettlementPointPrice"] = pd.to_numeric(
                latest.get("SettlementPointPrice"), errors="coerce"
            )
            latest["SettlementPointName"] = (
                latest.get("SettlementPointName", pd.Series("", index=latest.index))
                .fillna("")
                .astype(str)
                .str.strip()
                .str.upper()
            )
            for metro, mapping in METRO_MARKET_POINT_MAP.items():
                lz_price = pd.to_numeric(
                    latest.loc[latest["SettlementPointName"].eq(mapping["load_zone"]), "SettlementPointPrice"],
                    errors="coerce",
                ).dropna()
                hub_price = pd.to_numeric(
                    latest.loc[latest["SettlementPointName"].eq(mapping["hub"]), "SettlementPointPrice"],
                    errors="coerce",
                ).dropna()
                if not lz_price.empty:
                    out.loc[out["metro"].eq(metro), "spp_lz_latest"] = float(lz_price.mean())
                if not hub_price.empty:
                    out.loc[out["metro"].eq(metro), "spp_hub_latest"] = float(hub_price.mean())
        except Exception:
            pass

    # NP4-191 DAM shadow prices (system-wide, replicated for both metros).
    np4191_zip = _first_file_match(emil_root / "np4-191-cd" / "latest", "*.zip")
    if np4191_zip and np4191_zip.exists():
        try:
            np4191 = _load_zipped_csv(np4191_zip)
            shadow = pd.to_numeric(np4191.get("ShadowPrice"), errors="coerce").dropna()
            if not shadow.empty:
                out["dam_shadow_p95"] = float(shadow.quantile(0.95))
                out["dam_shadow_max"] = float(shadow.max())
        except Exception:
            pass

    # NP6-785 historical RTM SPP by load zone/hub (xlsx in zip).
    np6785_zip = _first_file_match(emil_root / "np6-785-er" / "latest", "*.zip")
    if np6785_zip and np6785_zip.exists():
        try:
            np6785 = _load_zipped_xlsx(np6785_zip)
            for metro, mapping in METRO_MARKET_POINT_MAP.items():
                val = _extract_point_metric(
                    np6785,
                    point_name=mapping["load_zone"],
                    value_col_tokens=(
                        ("price",),
                        ("spp",),
                        ("settlement", "price"),
                    ),
                )
                if val is not None:
                    out.loc[out["metro"].eq(metro), "rtm_spp_mean"] = val
        except Exception:
            pass

    # NP6-793 historical RTM adders.
    np6793_zip = _first_file_match(emil_root / "np6-793-er" / "latest", "*.zip")
    if np6793_zip and np6793_zip.exists():
        try:
            np6793 = _load_zipped_xlsx(np6793_zip)
            adder_col = _first_matching_column_by_tokens(
                np6793,
                (
                    ("adder",),
                    ("rtrdpa",),
                    ("price", "adder"),
                ),
            )
            if adder_col:
                p90 = pd.to_numeric(np6793[adder_col], errors="coerce").dropna().quantile(0.90)
                out["rtm_adder_p90"] = float(p90)
        except Exception:
            pass

    # NP6-796 historical RTM MCPC.
    np6796_zip = _first_file_match(emil_root / "np6-796-er" / "latest", "*.zip")
    if np6796_zip and np6796_zip.exists():
        try:
            np6796 = _load_zipped_xlsx(np6796_zip)
            mcpc_col = _first_matching_column_by_tokens(
                np6796,
                (
                    ("mcpc",),
                    ("capacity", "price"),
                ),
            )
            if mcpc_col:
                p90 = pd.to_numeric(np6796[mcpc_col], errors="coerce").dropna().quantile(0.90)
                out["rtm_mcpc_p90"] = float(p90)
        except Exception:
            pass

    out["spp_lz_hub_spread"] = (
        pd.to_numeric(out["spp_lz_latest"], errors="coerce")
        - pd.to_numeric(out["spp_hub_latest"], errors="coerce")
    ).abs()

    spread = pd.to_numeric(out["spp_lz_hub_spread"], errors="coerce")
    shadow_p95 = pd.to_numeric(out["dam_shadow_p95"], errors="coerce")
    adder_p90 = pd.to_numeric(out["rtm_adder_p90"], errors="coerce")
    mcpc_p90 = pd.to_numeric(out["rtm_mcpc_p90"], errors="coerce")
    rtm_spp = pd.to_numeric(out["rtm_spp_mean"], errors="coerce")

    score = pd.Series(0.0, index=out.index)
    score += np.select([spread >= 15, spread >= 8], [20, 10], default=0)
    score += np.select([shadow_p95 >= 50, shadow_p95 >= 20], [25, 10], default=0)
    score += np.select([adder_p90 >= 50, adder_p90 >= 20], [20, 10], default=0)
    score += np.select([mcpc_p90 >= 500, mcpc_p90 >= 200], [20, 10], default=0)
    score += np.select([rtm_spp >= 150, rtm_spp >= 80], [15, 5], default=0)
    out["market_signal_score"] = score.clip(0, 100)
    out["market_signal_tier"] = np.select(
        [
            out["market_signal_score"] >= 60,
            out["market_signal_score"] >= 30,
        ],
        ["HIGH_STRESS", "MEDIUM_STRESS"],
        default="LOW_STRESS",
    )
    return out


def _merge_market_signals(df: pd.DataFrame, market_summary: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    if "metro" not in out.columns:
        return out
    if market_summary.empty or "metro" not in market_summary.columns:
        return out
    merged = out.merge(market_summary, on="metro", how="left")
    return merged


@st.cache_data(show_spinner=False)
def _load_parcel_points(parcels_path: str, parcel_id_field: str) -> pd.DataFrame:
    parcels = gpd.read_file(parcels_path)
    if parcel_id_field not in parcels.columns:
        return pd.DataFrame(columns=["parcel_id", "lat", "lon", "parcel_site_address"])
    if parcels.crs is None:
        return pd.DataFrame(columns=["parcel_id", "lat", "lon", "parcel_site_address"])

    keep_cols = ["geometry", parcel_id_field]
    parcel_address_col = _first_existing_column(parcels, PARCEL_ADDRESS_FIELD_CANDIDATES)
    if parcel_address_col and parcel_address_col not in keep_cols:
        keep_cols.append(parcel_address_col)

    out = parcels[keep_cols].rename(columns={parcel_id_field: "parcel_id"}).copy()
    out["parcel_id"] = out["parcel_id"].astype(str).str.strip()
    if parcel_address_col:
        out["parcel_site_address"] = (
            out[parcel_address_col].fillna("").astype(str).map(_normalized_site_address)
        )
    else:
        out["parcel_site_address"] = ""
    out = out.loc[out["parcel_id"].ne("") & out.geometry.notna() & ~out.geometry.is_empty].copy()
    if out.empty:
        return pd.DataFrame(columns=["parcel_id", "lat", "lon", "parcel_site_address"])

    points = gpd.GeoDataFrame(out, geometry="geometry", crs=parcels.crs)
    if points.crs.is_geographic:
        points = points.to_crs("EPSG:3857")
    points["geometry"] = points.geometry.representative_point()
    points = points.to_crs("EPSG:4326")
    points["lon"] = points.geometry.x
    points["lat"] = points.geometry.y
    return points[["parcel_id", "lat", "lon", "parcel_site_address"]].drop_duplicates(
        subset=["parcel_id"],
        keep="first",
    )


def _attach_coordinates_by_metro(
    df: pd.DataFrame,
    metro_sources: dict[str, tuple[str, str]],
) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    if "parcel_id" not in out.columns:
        return out
    out["parcel_id"] = out["parcel_id"].astype(str).str.strip()
    if "metro" not in out.columns:
        return out

    points_frames: list[pd.DataFrame] = []
    for metro_name, (parcels_path, parcel_id_field) in metro_sources.items():
        points = _load_parcel_points(parcels_path, parcel_id_field)
        if points.empty:
            continue
        metro_points = points.rename(columns={"lat": "parcel_lat", "lon": "parcel_lon"}).copy()
        metro_points["metro"] = metro_name
        points_frames.append(metro_points)

    if not points_frames:
        return out

    all_points = pd.concat(points_frames, ignore_index=True, sort=False)
    all_points["parcel_id"] = all_points["parcel_id"].astype(str).str.strip()
    merged = out.merge(all_points, on=["parcel_id", "metro"], how="left")
    parcel_lat = pd.to_numeric(merged.get("parcel_lat"), errors="coerce")
    parcel_lon = pd.to_numeric(merged.get("parcel_lon"), errors="coerce")
    if "lat" in merged.columns:
        merged["lat"] = pd.to_numeric(merged["lat"], errors="coerce").fillna(parcel_lat)
    else:
        merged["lat"] = parcel_lat
    if "lon" in merged.columns:
        merged["lon"] = pd.to_numeric(merged["lon"], errors="coerce").fillna(parcel_lon)
    else:
        merged["lon"] = parcel_lon

    if "parcel_site_address" in merged.columns:
        if "address" in merged.columns:
            existing_address = merged["address"].fillna("").astype(str).map(_normalized_site_address)
            missing_address = existing_address.eq("")
            merged.loc[missing_address, "address"] = merged.loc[missing_address, "parcel_site_address"].fillna("")
        else:
            merged["address"] = merged["parcel_site_address"].fillna("")

    return merged.drop(columns=[col for col in ("parcel_lat", "parcel_lon") if col in merged.columns])


@st.cache_data(show_spinner=False)
def _load_neighbor_analysis_frame(parcels_path: str, parcel_id_field: str) -> gpd.GeoDataFrame:
    parcels = gpd.read_file(parcels_path)
    if parcel_id_field not in parcels.columns or parcels.crs is None:
        return gpd.GeoDataFrame()

    keep_cols = ["geometry", parcel_id_field]
    zoning_col = _first_existing_column(parcels, ("zoning", "ZONING", "zoning_desc", "Zoning"))
    owner_col = _first_existing_column(parcels, ("owner_name", "OWNER_NAME", "owner"))
    for col in (zoning_col, owner_col):
        if col and col not in keep_cols:
            keep_cols.append(col)

    out = parcels[keep_cols].rename(columns={parcel_id_field: "parcel_id"}).copy()
    out["parcel_id"] = out["parcel_id"].fillna("").astype(str).str.strip()
    out = out.loc[out["parcel_id"].ne("") & out.geometry.notna() & ~out.geometry.is_empty].copy()
    if out.empty:
        return gpd.GeoDataFrame()

    out = _ensure_owner_columns(out)
    return gpd.GeoDataFrame(out, geometry="geometry", crs=parcels.crs)


def _parcel_source_for_row(
    selected_row: pd.Series,
    *,
    metro_sources: dict[str, tuple[str, str]],
) -> tuple[str | None, str | None]:
    metro_value = str(_row_first_nonempty_value(selected_row, ("metro",), default="")).strip()
    if metro_value and metro_value in metro_sources:
        return metro_sources[metro_value]
    if len(metro_sources) == 1:
        return next(iter(metro_sources.values()))
    return None, None


@st.cache_data(show_spinner=False)
def _nearby_neighbor_context(
    parcels_path: str,
    parcel_id_field: str,
    parcel_id: str,
    *,
    radius_m: float = 250.0,
) -> dict[str, object]:
    geo = _load_neighbor_analysis_frame(parcels_path, parcel_id_field)
    if geo.empty:
        return {}

    parcel_id_norm = str(parcel_id).strip()
    target = geo.loc[geo["parcel_id"].astype(str).str.strip().eq(parcel_id_norm)].head(1)
    if target.empty:
        return {}

    analysis_geo = geo.to_crs("EPSG:3857")
    target_geo = analysis_geo.loc[analysis_geo["parcel_id"].astype(str).str.strip().eq(parcel_id_norm)].head(1)
    if target_geo.empty:
        return {}

    target_geom = target_geo.iloc[0].geometry
    other = analysis_geo.loc[analysis_geo["parcel_id"].ne(parcel_id_norm)].copy()
    if other.empty or target_geom is None or target_geom.is_empty:
        return {}

    other["distance_m"] = other.geometry.distance(target_geom).clip(lower=0.0)
    touching_mask = other.geometry.touches(target_geom) | other.geometry.intersects(target_geom)
    nearby = other.loc[other["distance_m"] <= float(radius_m)].copy()
    touching = other.loc[touching_mask].copy()

    current_use_series = nearby.get("current_use_label", pd.Series("", index=nearby.index)).fillna("").astype(str)
    nearest_neighbors = nearby.sort_values("distance_m", ascending=True).head(5).copy()
    nearest_rows: list[dict[str, str]] = []
    for _, row in nearest_neighbors.iterrows():
        nearest_rows.append(
            {
                "parcel_id": str(row.get("parcel_id", "")).strip(),
                "owner_name": str(row.get("owner_name", "")).strip(),
                "current_use_label": str(row.get("current_use_label", "")).strip() or "Undetermined",
                "seller_signal": str(row.get("seller_signal", "")).strip() or "UNKNOWN",
                "distance_m": _format_display_number(row.get("distance_m"), decimals=0),
            }
        )

    return {
        "touching_neighbor_count": int(len(touching)),
        "nearby_neighbor_count": int(len(nearby)),
        "residential_neighbor_count": int(current_use_series.eq("Active Residential").sum()),
        "institutional_neighbor_count": int(current_use_series.eq("Institutional / Civic").sum()),
        "industrial_neighbor_count": int(current_use_series.eq("Active Industrial").sum()),
        "commercial_neighbor_count": int(current_use_series.eq("Active Commercial").sum()),
        "nearest_neighbors": nearest_rows,
    }


def _build_market_matrix(view_df: pd.DataFrame) -> pd.DataFrame:
    if view_df.empty:
        return pd.DataFrame()
    if "metro" not in view_df.columns:
        return pd.DataFrame()

    base = view_df.copy()
    base["score"] = pd.to_numeric(base.get("score"), errors="coerce")
    base["substation_strength_score"] = pd.to_numeric(base.get("substation_strength_score"), errors="coerce")
    base["utility_meets_target_mw"] = (
        base.get("utility_meets_target_mw", pd.Series(False, index=base.index))
        .fillna(False)
        .astype(bool)
    )
    base["inferred_mw_band"] = (
        base.get("inferred_mw_band", pd.Series("", index=base.index))
        .fillna("")
        .astype(str)
        .str.upper()
    )

    grouped = base.groupby("metro", as_index=False).agg(
        parcels=("parcel_id", "nunique"),
        avg_score=("score", "mean"),
        high_mw_count=("inferred_mw_band", lambda s: int((s == "HIGH").sum())),
        high_medium_mw_count=("inferred_mw_band", lambda s: int(s.isin(["HIGH", "MEDIUM"]).sum())),
        utility_confirmed_target=("utility_meets_target_mw", "sum"),
        avg_substation_strength=("substation_strength_score", "mean"),
        market_signal_score=("market_signal_score", "max"),
        market_signal_tier=("market_signal_tier", "first"),
        spp_lz_latest=("spp_lz_latest", "max"),
        spp_hub_latest=("spp_hub_latest", "max"),
        spp_lz_hub_spread=("spp_lz_hub_spread", "max"),
        dam_shadow_p95=("dam_shadow_p95", "max"),
        rtm_adder_p90=("rtm_adder_p90", "max"),
        rtm_mcpc_p90=("rtm_mcpc_p90", "max"),
    )
    grouped = grouped.sort_values("metro", ascending=True).reset_index(drop=True)
    return grouped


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


def _ensure_owner_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    parcel_values = pd.Series(pd.NA, index=out.index, dtype="string")
    for parcel_col in ("parcel_id", "PARCEL_ID", "Parcel_ID", "parcelid", "Prop_ID", "HCAD_NUM"):
        if parcel_col not in out.columns:
            continue
        candidate = (
            out[parcel_col]
            .fillna("")
            .astype(str)
            .str.strip()
            .replace("", pd.NA)
            .astype("string")
        )
        parcel_values = parcel_values.combine_first(candidate)
    out["parcel_id"] = parcel_values.fillna("").astype(str)

    owner_values = pd.Series(pd.NA, index=out.index, dtype="string")
    for owner_col in ("owner_name", "OWNER_NAME", "owner"):
        if owner_col not in out.columns:
            continue
        candidate = (
            out[owner_col]
            .fillna("")
            .astype(str)
            .str.strip()
            .replace("", pd.NA)
            .astype("string")
        )
        owner_values = owner_values.combine_first(candidate)
    owner_values = owner_values.fillna("").astype(str)

    out["owner_name"] = owner_values
    if "OWNER_NAME" in out.columns:
        out["OWNER_NAME"] = owner_values
    out["owner_normalized"] = owner_values.map(normalize_owner_name)
    out["owner_type"] = classify_owner_series(owner_values)
    out["owner_is_corporate"] = owner_is_corporate_series(out["owner_normalized"])
    inferred_mw = (
        out.get("inferred_mw_band", pd.Series("", index=out.index))
        .fillna("")
        .astype(str)
        .str.strip()
        .str.upper()
    )
    existing_mw = (
        out.get("mw_likelihood", pd.Series(pd.NA, index=out.index))
        .replace("", pd.NA)
        .astype("string")
    )
    out["mw_likelihood"] = (
        existing_mw.combine_first(inferred_mw.astype("string"))
        .fillna("")
        .astype(str)
        .str.strip()
        .str.upper()
    )
    existing_area = pd.to_numeric(
        out.get("GIS_AREA", pd.Series(np.nan, index=out.index)),
        errors="coerce",
    )
    acreage_area = pd.to_numeric(
        out.get("acreage", pd.Series(np.nan, index=out.index)),
        errors="coerce",
    )
    out["GIS_AREA"] = existing_area.combine_first(acreage_area)
    out = annotate_current_land_use(out)
    return annotate_owner_signals(out)


def _row_first_nonempty_value(
    row: pd.Series,
    candidates: tuple[str, ...],
    *,
    default: str = "",
) -> str:
    for name in candidates:
        if name not in row.index:
            continue
        value = row.get(name)
        if pd.isna(value):
            continue
        text = str(value).strip()
        if text:
            return text
    return default


def _row_first_numeric_value(
    row: pd.Series,
    candidates: tuple[str, ...],
    *,
    default: float,
) -> float:
    for name in candidates:
        if name not in row.index:
            continue
        parsed = pd.to_numeric(row.get(name), errors="coerce")
        if pd.notna(parsed):
            return float(parsed)
    return float(default)


def _normalize_lookup_text(value: str) -> str:
    return " ".join(str(value).strip().lower().replace("&", "and").split())


def _lookup_utility_contact(utility_name: str, metro: str = "") -> dict[str, str]:
    lookup_key = UTILITY_CONTACT_ALIASES.get(_normalize_lookup_text(utility_name), "")
    if not lookup_key and metro:
        metro_defaults = METRO_MOLTBOT_DEFAULTS.get(metro, {})
        metro_utility = _normalize_lookup_text(str(metro_defaults.get("utility_name", "")))
        lookup_key = UTILITY_CONTACT_ALIASES.get(metro_utility, "")
    return UTILITY_LARGE_LOAD_CONTACTS.get(lookup_key, {})


def _attach_utility_contact_columns(df: pd.DataFrame, *, fallback_target_mw: float) -> pd.DataFrame:
    if df.empty:
        return df

    enriched = df.copy()
    derived = enriched.apply(
        lambda row: pd.Series(
            _infer_moltbot_defaults(
                row,
                fallback_target_mw=fallback_target_mw,
                allow_reverse_geocode=False,
            )
        ),
        axis=1,
    )
    for col in (
        "utility_contact_email",
        "utility_contact_phone",
        "utility_contact_ask_for",
        "utility_contact_reference_url",
    ):
        if col in derived.columns:
            enriched[col] = derived[col]
    return enriched


def _infer_moltbot_defaults(
    selected_row: pd.Series,
    *,
    fallback_target_mw: float,
    allow_reverse_geocode: bool = True,
) -> dict[str, object]:
    metro = _row_first_nonempty_value(selected_row, ("metro",), default="")
    metro_defaults = METRO_MOLTBOT_DEFAULTS.get(metro, {})

    utility_name = _row_first_nonempty_value(
        selected_row,
        ("utility_name", "utility"),
        default=metro_defaults.get("utility_name", "Unknown"),
    )
    if utility_name.strip().lower() in UTILITY_UNKNOWN_VALUES:
        utility_name = metro_defaults.get("utility_name", "Unknown")

    territory = _row_first_nonempty_value(
        selected_row,
        ("territory", "utility_territory"),
        default=metro_defaults.get("territory", metro or "Unknown"),
    )

    target_mw = _row_first_numeric_value(
        selected_row,
        (
            "target_capacity_mw",
            "target_mw",
            "utility_capacity_mw",
            "capacity_confirmed_mw",
        ),
        default=float(fallback_target_mw),
    )
    parcel_id = _row_first_nonempty_value(selected_row, ("parcel_id",), default="")
    location_context = _site_location_context(
        selected_row,
        allow_reverse_geocode=allow_reverse_geocode,
    )
    utility_contact_lookup = _lookup_utility_contact(utility_name, metro)
    return {
        "parcel_id": parcel_id,
        "address": location_context["location_label"],
        "target_mw": target_mw,
        "utility_name": utility_name,
        "territory": territory,
        "metro": metro,
        "owner_name": _row_first_nonempty_value(selected_row, ("owner_name", "OWNER_NAME", "owner"), default=""),
        "utility_contact_email": _row_first_nonempty_value(
            selected_row,
            ("utility_contact_email", "contact_email", "email"),
            default=str(utility_contact_lookup.get("email", "")),
        ),
        "utility_contact_phone": _row_first_nonempty_value(
            selected_row,
            ("utility_contact_phone", "contact_phone", "phone"),
            default=str(utility_contact_lookup.get("phone", "")),
        ),
        "utility_contact_ask_for": str(utility_contact_lookup.get("ask_for", "")),
        "utility_contact_reference_url": str(utility_contact_lookup.get("reference_url", "")),
        "source_config": _row_first_nonempty_value(selected_row, ("source_config",), default=""),
        "capacity_source": _row_first_nonempty_value(selected_row, ("capacity_source",), default=""),
        "capacity_confidence": _row_first_nonempty_value(selected_row, ("capacity_confidence",), default=""),
    }


def _load_tracking_record(parcel_id: str) -> tuple[dict[str, str], str]:
    parcel_id_norm = str(parcel_id or "").strip()
    if not parcel_id_norm:
        return {}, ""
    try:
        return load_drawer_record(parcel_id_norm) or {}, ""
    except DrawerStoreError as exc:
        return {}, str(exc)


def _load_tracking_records(parcel_ids: list[str]) -> tuple[dict[str, dict[str, str]], str]:
    normalized_ids = [str(parcel_id).strip() for parcel_id in parcel_ids if str(parcel_id).strip()]
    if not normalized_ids:
        return {}, ""
    try:
        return load_drawer_records(normalized_ids), ""
    except DrawerStoreError as exc:
        return {}, str(exc)


def _tracking_context(record: Mapping[str, object] | None) -> dict[str, str]:
    if not record:
        return {}
    fields = (
        "status",
        "priority",
        "evaluation_outcome",
        "residential_adjacency_risk",
        "zoning_risk",
        "community_risk",
        "buildable_acres_estimate",
        "follow_up_date",
        "next_action",
        "notes",
    )
    tracking = {
        field: str(record.get(field, "")).strip()
        for field in fields
        if str(record.get(field, "")).strip()
    }
    return tracking


def _tracking_notes_prefill(record: Mapping[str, object] | None) -> str:
    tracking = _tracking_context(record)
    if not tracking:
        return ""

    sections: list[str] = []
    evaluation_lines: list[str] = []
    for label, field in (
        ("Evaluation outcome", "evaluation_outcome"),
        ("Buildable acres estimate", "buildable_acres_estimate"),
        ("Residential adjacency risk", "residential_adjacency_risk"),
        ("Zoning risk", "zoning_risk"),
        ("Community risk", "community_risk"),
    ):
        value = tracking.get(field, "")
        if value:
            evaluation_lines.append(f"{label}: {value}")
    if evaluation_lines:
        sections.append("\n".join(evaluation_lines))

    notes_value = tracking.get("notes", "")
    if notes_value:
        sections.append(notes_value)

    action_lines: list[str] = []
    next_action = tracking.get("next_action", "")
    follow_up_date = tracking.get("follow_up_date", "")
    if next_action:
        action_lines.append(f"Next action: {next_action}")
    if follow_up_date:
        action_lines.append(f"Follow-up date: {follow_up_date}")
    if action_lines:
        sections.append("\n".join(action_lines))

    return "\n\n".join(section for section in sections if section).strip()


def _inline_tracking_text(value: str) -> str:
    lines = [line.strip() for line in str(value or "").splitlines() if line.strip()]
    return " | ".join(lines)


def _evaluation_snapshot(data: Mapping[str, object] | None) -> str:
    if not data:
        return ""
    parts: list[str] = []
    for label, field in (
        ("Outcome", "evaluation_outcome"),
        ("Buildable Acres", "buildable_acres_estimate"),
        ("Residential", "residential_adjacency_risk"),
        ("Zoning", "zoning_risk"),
        ("Community", "community_risk"),
    ):
        value = str(data.get(field, "")).strip()
        if value and value.lower() not in {"unknown", "unscored"}:
            parts.append(f"{label}: {value}")
    return " | ".join(parts)


def _portal_targets_for_context(
    *,
    metro: str,
    include_categories: set[str] | None = None,
) -> list[dict[str, str]]:
    metro_norm = str(metro or "").strip().lower()
    selected_categories: set[str] | None
    if include_categories is None:
        selected_categories = None
    else:
        selected_categories = {str(item).strip() for item in include_categories}
    targets: list[dict[str, str]] = []
    for entry in PORTAL_REFERENCE_CATALOG:
        category = str(entry.get("category", "")).strip()
        if selected_categories is not None and category not in selected_categories:
            continue
        scope = str(entry.get("metro_scope", "")).strip().lower()
        if metro_norm:
            if scope == "houston" and "houston" not in metro_norm:
                continue
            if scope in {"dallas", "dfw", "dallas/dfw"} and not any(
                token in metro_norm for token in ("dallas", "dfw")
            ):
                continue
        targets.append(dict(entry))
    return targets


def _prepare_portal_agent_payload(
    selected_row: pd.Series,
    *,
    fallback_target_mw: float,
    include_categories: set[str] | None = None,
    tracking_record: Mapping[str, object] | None = None,
) -> dict[str, object]:
    defaults = _infer_moltbot_defaults(selected_row, fallback_target_mw=fallback_target_mw)
    lat_value = _row_first_numeric_value(selected_row, ("lat", "latitude"), default=float("nan"))
    lon_value = _row_first_numeric_value(selected_row, ("lon", "longitude"), default=float("nan"))
    acreage_value = _row_first_numeric_value(selected_row, ("acreage", "GIS_AREA"), default=float("nan"))
    targets = _portal_targets_for_context(
        metro=str(defaults.get("metro", "")),
        include_categories=include_categories,
    )
    context: dict[str, object] = {
        "parcel_id": str(defaults.get("parcel_id", "")).strip(),
        "owner_name": str(defaults.get("owner_name", "")).strip(),
        "address": str(defaults.get("address", "")).strip(),
        "metro": str(defaults.get("metro", "")).strip(),
        "utility_name": str(defaults.get("utility_name", "")).strip(),
        "territory": str(defaults.get("territory", "")).strip(),
        "target_mw": float(defaults.get("target_mw", fallback_target_mw)),
        "source_config": str(defaults.get("source_config", "")).strip(),
    }
    if not np.isnan(acreage_value):
        context["acreage"] = float(acreage_value)
    if not np.isnan(lat_value) and not np.isnan(lon_value):
        context["coordinates"] = {"lat": float(lat_value), "lon": float(lon_value)}
    parcel_tracking = _tracking_context(tracking_record)
    if parcel_tracking:
        context["parcel_tracking"] = parcel_tracking

    return {
        "agent_name": "texas_portal_validation_agent",
        "version": "1.0",
        "generated_at_utc": pd.Timestamp.utcnow().isoformat(),
        "context": context,
        "portal_targets": targets,
        "required_outputs": [
            "Portal-by-portal status (completed, blocked, pending)",
            "Capacity/zoning/water/fiber findings tied to parcel_id",
            "Source URLs and document IDs for each finding",
            "Recommended follow-up actions with owner and due date",
        ],
    }


def _build_portal_agent_brief(payload: dict[str, object]) -> str:
    context = payload.get("context") or {}
    portal_targets = payload.get("portal_targets") or []
    parcel_tracking = context.get("parcel_tracking") or {}
    lines: list[str] = [
        "# Texas Portal Validation Agent Brief",
        "",
        f"- Parcel ID: {context.get('parcel_id', '')}",
        f"- Address: {context.get('address', '')}",
        f"- Metro: {context.get('metro', '')}",
        f"- Target MW: {context.get('target_mw', '')}",
        f"- Utility: {context.get('utility_name', '')}",
        "",
        "## Objectives",
        "1. Validate utility, regulatory, zoning, water, and fiber readiness for this parcel.",
        "2. Capture source-backed findings and call out blockers early.",
        "3. Return a concise action plan with owner and timeline.",
        "",
    ]
    if isinstance(parcel_tracking, dict) and parcel_tracking:
        lines.append("## Site Observations")
        tracking_lines = [
            ("Tracking Status", str(parcel_tracking.get("status", "")).strip()),
            ("Risk / Priority", str(parcel_tracking.get("priority", "")).strip()),
            ("Evaluation Outcome", str(parcel_tracking.get("evaluation_outcome", "")).strip()),
            ("Buildable Acres Estimate", str(parcel_tracking.get("buildable_acres_estimate", "")).strip()),
            (
                "Residential Adjacency Risk",
                str(parcel_tracking.get("residential_adjacency_risk", "")).strip(),
            ),
            ("Zoning Risk", str(parcel_tracking.get("zoning_risk", "")).strip()),
            ("Community Risk", str(parcel_tracking.get("community_risk", "")).strip()),
            ("Notes", _inline_tracking_text(str(parcel_tracking.get("notes", "")).strip())),
            ("Next Action", str(parcel_tracking.get("next_action", "")).strip()),
            ("Follow-up Date", str(parcel_tracking.get("follow_up_date", "")).strip()),
        ]
        for label, value in tracking_lines:
            if value:
                lines.append(f"- {label}: {value}")
        lines.append("")
    lines.extend(
        [
            "## Portal Task List",
        ]
    )
    for idx, entry in enumerate(portal_targets, start=1):
        lines.append(
            f"{idx}. {entry.get('category', '')} | {entry.get('portal_name', '')} | "
            f"{entry.get('url', '')} | Objective: {entry.get('objective', '')}"
        )
    lines.extend(
        [
            "",
            "## Output Contract",
            "- Return JSON with keys: summary, tasks, risks, next_actions.",
            "- Each task item must include: portal_name, status, evidence_url, notes.",
            "- Include explicit blocker reasons for incomplete tasks.",
        ]
    )
    return "\n".join(lines)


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


def _build_decision_matrix(view_df: pd.DataFrame, *, obscure_identity: bool = False) -> pd.DataFrame:
    if view_df.empty:
        return pd.DataFrame(
            columns=[
                "Parcel ID",
                "Owner",
                "Owner Type",
                "Current Use",
                "Score",
                "MW Likelihood",
                "Acreage",
                "_row_pos",
            ]
        )

    base = view_df.reset_index(drop=True).copy()
    owner_col = _first_existing_column(base, ("owner_name", "OWNER_NAME", "owner"))
    likelihood_col = _first_existing_column(base, ("mw_likelihood", "inferred_mw_band", "_inferred_mw_band_norm"))
    acreage_col = _first_existing_column(base, ("GIS_AREA", "acreage"))

    matrix = pd.DataFrame(index=base.index)
    matrix["Parcel ID"] = (
        base.get("parcel_id", pd.Series("", index=base.index))
        .fillna("")
        .astype(str)
        .str.strip()
        .map(lambda value: _display_parcel_id(value, obscure_identity=obscure_identity))
    )
    matrix["Owner"] = (
        base.get(owner_col, pd.Series("", index=base.index))
        .fillna("")
        .astype(str)
        .str.strip()
        .map(lambda value: _display_owner_name(value, obscure_identity=obscure_identity))
    )
    matrix["Owner Type"] = (
        base.get("owner_type", pd.Series("UNKNOWN", index=base.index))
        .fillna("UNKNOWN")
        .astype(str)
        .str.strip()
        .str.upper()
        .replace({"": "UNKNOWN"})
    )
    matrix["Current Use"] = (
        base.get("current_use_label", pd.Series("Undetermined", index=base.index))
        .fillna("Undetermined")
        .astype(str)
        .str.strip()
        .replace({"": "Undetermined"})
    )
    matrix["Score"] = (
        pd.to_numeric(base.get("score", pd.Series(np.nan, index=base.index)), errors="coerce")
        .fillna(0)
        .round(0)
        .astype(int)
    )
    matrix["MW Likelihood"] = (
        base.get(likelihood_col, pd.Series("", index=base.index))
        .fillna("")
        .astype(str)
        .str.strip()
        .str.upper()
        .replace({"": "LOW"})
    )
    matrix["Acreage"] = pd.to_numeric(
        base.get(acreage_col, pd.Series(np.nan, index=base.index)),
        errors="coerce",
    ).round(2)
    matrix["_row_pos"] = np.arange(len(matrix))
    return matrix


def _extract_selected_row_index(selection_event: object) -> int | None:
    if isinstance(selection_event, dict):
        selection = selection_event.get("selection", {})
        rows = selection.get("rows", []) if isinstance(selection, dict) else []
    else:
        selection = getattr(selection_event, "selection", None)
        rows = getattr(selection, "rows", []) if selection is not None else []

    if not rows:
        return None
    try:
        return int(rows[0])
    except Exception:  # noqa: BLE001
        return None


def _row_for_selected_parcel(view_df: pd.DataFrame, parcel_id: str) -> pd.Series | None:
    normalized_id = str(parcel_id or "").strip()
    if view_df.empty or not normalized_id or "parcel_id" not in view_df.columns:
        return None
    match = view_df.loc[
        view_df["parcel_id"].fillna("").astype(str).str.strip().eq(normalized_id)
    ].head(1)
    if match.empty:
        return None
    return match.iloc[0]


def _format_display_number(value: object, decimals: int = 2, suffix: str = "") -> str:
    parsed = pd.to_numeric(value, errors="coerce")
    if pd.isna(parsed):
        return "--"
    if decimals <= 0:
        return f"{int(round(float(parsed)))}{suffix}"
    return f"{float(parsed):.{decimals}f}{suffix}"


def _format_yes_no(value: object) -> str:
    parsed = _normalize_bool_series(pd.Series([value])).iloc[0]
    return "YES" if bool(parsed) else "NO"


def _json_safe_value(value: object) -> object:
    if value is None:
        return None
    if isinstance(value, (np.generic,)):
        value = value.item()
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    if isinstance(value, (list, dict, str, int, float, bool)):
        if isinstance(value, float) and np.isnan(value):
            return None
        return value
    try:
        if pd.isna(value):
            return None
    except Exception:  # noqa: BLE001
        pass
    return str(value)


def _series_to_json_dict(row: pd.Series) -> dict[str, object]:
    return {str(key): _json_safe_value(value) for key, value in row.to_dict().items()}


def _humanize_email_local_part(email: str) -> str:
    local_part = str(email or "").strip().split("@", 1)[0]
    if not local_part:
        return ""
    tokens = [token for token in re.split(r"[._-]+", local_part) if token]
    if not tokens:
        return ""
    return " ".join(token[:1].upper() + token[1:] for token in tokens)


def _normalize_outbound_sender(
    sender_name: str = "",
    sender_email: str = "",
    sender_phone: str = "",
) -> tuple[str, str, str]:
    normalized_email = str(sender_email or "").strip()
    normalized_name = str(sender_name or "").strip()
    normalized_phone = re.sub(r"\s+", " ", str(sender_phone or "").strip())
    if not normalized_name and normalized_email:
        normalized_name = _humanize_email_local_part(normalized_email)
    return normalized_name, normalized_email, normalized_phone


def _format_email_target_mw(value: object) -> str:
    parsed = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    if pd.isna(parsed):
        parsed = float(TARGET_CAPACITY_MW)
    numeric = float(parsed)
    if numeric.is_integer():
        return str(int(numeric))
    return f"{numeric:.1f}".rstrip("0").rstrip(".")


def _build_gmail_draft_subject(row: pd.Series) -> str:
    parcel_id = _row_first_nonempty_value(row, ("parcel_id",), default="Unknown Parcel")
    metro = _row_first_nonempty_value(row, ("metro",), default="")
    target_mw = _format_email_target_mw(row.get("target_capacity_mw"))

    subject = f"{target_mw} MW feasibility inquiry"
    if metro:
        subject = f"{subject} - {metro}"
    return f"{subject} - Parcel {parcel_id}"


def _build_gmail_draft_body(
    row: pd.Series,
    *,
    sender_name: str = "",
    sender_email: str = "",
    sender_phone: str = "",
    allow_reverse_geocode: bool = True,
) -> str:
    utility_name = _row_first_nonempty_value(row, ("utility_name",), default="utility")
    parcel_id = _row_first_nonempty_value(row, ("parcel_id",), default="Unknown Parcel")
    owner_name = _row_first_nonempty_value(row, ("owner_name", "OWNER_NAME", "owner"), default="")
    location_context = _site_location_context(
        row,
        allow_reverse_geocode=allow_reverse_geocode,
    )
    metro = _row_first_nonempty_value(row, ("metro",), default="")
    acreage = _format_display_number(
        _row_first_numeric_value(row, ("acreage", "GIS_AREA"), default=np.nan),
        decimals=2,
    )
    target_mw = _format_email_target_mw(row.get("target_capacity_mw"))
    zoning = _row_first_nonempty_value(row, ("zoning_jurisdiction", "zoning"), default="")
    water_authority = _row_first_nonempty_value(row, ("water_authority",), default="")
    current_use_label = _row_first_nonempty_value(row, ("current_use_label",), default="")
    sender_name_value, sender_email_value, sender_phone_value = _normalize_outbound_sender(
        sender_name,
        sender_email,
        sender_phone,
    )

    site_lines = [
        f"- Parcel ID: {parcel_id}",
        f"- Target Load: {target_mw} MW",
    ]
    if location_context["address"]:
        site_lines.append(f"- Address: {location_context['address']}")
    else:
        site_lines.append(f"- Location: {location_context['location_label']}")
    if location_context["coordinates"]:
        site_lines.append(f"- Coordinates: {location_context['coordinates']}")
    if location_context["google_maps_url"]:
        site_lines.append(f"- Google Maps: {location_context['google_maps_url']}")
    if metro:
        site_lines.append(f"- Metro: {metro}")
    if acreage != "--":
        site_lines.append(f"- Acreage: {acreage}")
    if current_use_label and current_use_label.lower() not in {"undetermined", "unknown"}:
        site_lines.append(f"- Current Use: {current_use_label}")
    if owner_name:
        site_lines.append(f"- Owner of Record: {owner_name}")
    if zoning:
        site_lines.append(f"- Zoning Jurisdiction: {zoning}")
    if water_authority:
        site_lines.append(f"- Water Authority: {water_authority}")
    if sender_phone_value:
        site_lines.append(f"- Contact Phone: {sender_phone_value}")

    lines = [
        f"Hello {utility_name} team,",
        "",
        "I am reviewing a potential large-load site and would like to confirm the right intake path for a preliminary feasibility review.",
        "",
        "Site details:",
        *site_lines,
        "",
        "Could you advise on:",
        "- whether this parcel is in your service territory,",
        "- the right new-service or large-load review path for this site,",
        "- whether a load request at this size should be routed through your engineering or economic development team,",
        "- the best point of contact or portal for formal follow-up.",
        "",
        "I can share a site map and supporting diligence materials if helpful.",
        "",
        "Best,",
        sender_name_value or "[Your Name]",
    ]
    if sender_email_value:
        lines.append(sender_email_value)
    if sender_phone_value:
        lines.append(sender_phone_value)
    return "\n".join(lines)


def _prepare_gmail_export_frame(
    view_df: pd.DataFrame,
    *,
    sender_name: str = "",
    sender_email: str = "",
    sender_phone: str = "",
    tracking_records: Mapping[str, Mapping[str, object]] | None = None,
) -> pd.DataFrame:
    if view_df.empty:
        return pd.DataFrame()

    export_df = view_df.copy()
    sender_name_value, sender_email_value, sender_phone_value = _normalize_outbound_sender(
        sender_name,
        sender_email,
        sender_phone,
    )
    owner_col = _first_existing_column(export_df, ("owner_name", "OWNER_NAME", "owner"))
    if owner_col and owner_col != "owner_name":
        export_df["owner_name"] = export_df[owner_col]
    elif not owner_col:
        export_df["owner_name"] = ""
    if "owner_type" not in export_df.columns:
        export_df["owner_type"] = classify_owner_series(export_df["owner_name"])
    default_contact_fields = export_df.apply(
        lambda row: pd.Series(
            _infer_moltbot_defaults(
                row,
                fallback_target_mw=TARGET_CAPACITY_MW,
                allow_reverse_geocode=False,
            )
        ),
        axis=1,
    )
    for col in ("utility_name", "utility_contact_email", "utility_contact_phone"):
        if col in default_contact_fields.columns:
            export_df[col] = default_contact_fields[col]

    if "utility_contact_email" not in export_df.columns:
        export_df["utility_contact_email"] = ""
    if "utility_contact_phone" not in export_df.columns:
        export_df["utility_contact_phone"] = ""
    if "target_capacity_mw" not in export_df.columns:
        export_df["target_capacity_mw"] = float(TARGET_CAPACITY_MW)
    export_df["zoning_jurisdiction"] = export_df.get("zoning", "")
    export_df["water_authority"] = np.where(
        export_df.get("within_water_district", False),
        "Assigned Water District",
        "",
    )
    export_df["fiber_provider_primary"] = ""
    export_df["status"] = "Ranked"
    export_df["draft_mode"] = "Manual review only"
    export_df["draft_status"] = np.where(
        export_df["utility_contact_email"].fillna("").astype(str).str.strip().ne(""),
        "Queued",
        "Missing Recipient",
    )
    export_df["draft_created_at"] = ""
    export_df["gmail_draft_id"] = ""
    export_df["email_sent_date"] = ""
    export_df["response_received"] = ""
    export_df["notes"] = ""
    export_df["sender_name"] = sender_name_value
    export_df["sender_email"] = sender_email_value
    export_df["sender_phone"] = sender_phone_value

    if "lat" in export_df.columns:
        export_df["latitude"] = export_df["lat"]
    if "lon" in export_df.columns:
        export_df["longitude"] = export_df["lon"]

    address_col = _first_existing_column(
        export_df,
        (
            "address",
            "Situs_Addr",
            "SITE_ADDR",
            "PropertyAddress",
            "FullAddress",
            "prop_address",
        ),
    )
    if address_col and address_col != "address":
        export_df["address"] = export_df[address_col]
    elif not address_col:
        export_df["address"] = ""
    export_df["address"] = export_df.apply(
        lambda row: _outreach_address(row.get("address", ""), row.get("parcel_id", "")),
        axis=1,
    )
    location_context_df = export_df.apply(
        lambda row: pd.Series(_site_location_context(row, allow_reverse_geocode=False)),
        axis=1,
    )
    export_df["site_address"] = location_context_df["address"]
    export_df["resolved_site_address"] = location_context_df["address"]
    export_df["resolved_address_source"] = location_context_df["address_source"]
    resolved_address_mask = export_df["resolved_site_address"].fillna("").astype(str).str.strip().ne("")
    export_df.loc[resolved_address_mask, "address"] = export_df.loc[resolved_address_mask, "resolved_site_address"]
    export_df["location_reference"] = location_context_df["location_label"]
    export_df["coordinates"] = location_context_df["coordinates"]
    export_df["google_maps_url"] = location_context_df["google_maps_url"]
    if tracking_records:
        parcel_id_series = export_df["parcel_id"].fillna("").astype(str).str.strip()
        for export_col in (
            "notes",
            "status",
            "priority",
            "evaluation_outcome",
            "residential_adjacency_risk",
            "zoning_risk",
            "community_risk",
            "buildable_acres_estimate",
        ):
            export_df[export_col] = parcel_id_series.map(
                lambda parcel_id, field=export_col: str((tracking_records.get(parcel_id) or {}).get(field, "")).strip()
            )
        export_df["status"] = export_df["status"].replace({"": "Ranked"})
    export_df["draft_subject"] = export_df.apply(_build_gmail_draft_subject, axis=1)
    export_df["draft_body"] = export_df.apply(
        lambda row: _build_gmail_draft_body(
            row,
            sender_name=sender_name_value,
            sender_email=sender_email_value,
            sender_phone=sender_phone_value,
            allow_reverse_geocode=False,
        ),
        axis=1,
    )

    gmail_cols = [
        "parcel_id",
        "owner_name",
        "owner_type",
        "seller_signal",
        "owner_profile",
        "sender_name",
        "sender_email",
        "sender_phone",
        "current_use_label",
        "current_use_screen",
        "current_use_confidence",
        "address",
        "site_address",
        "resolved_site_address",
        "resolved_address_source",
        "location_reference",
        "coordinates",
        "google_maps_url",
        "latitude",
        "longitude",
        "utility_name",
        "utility_contact_phone",
        "utility_contact_email",
        "target_capacity_mw",
        "zoning_jurisdiction",
        "water_authority",
        "fiber_provider_primary",
        "status",
        "priority",
        "evaluation_outcome",
        "residential_adjacency_risk",
        "zoning_risk",
        "community_risk",
        "buildable_acres_estimate",
        "email_sent_date",
        "response_received",
        "notes",
        "draft_mode",
        "draft_status",
        "draft_subject",
        "draft_body",
        "draft_created_at",
        "gmail_draft_id",
    ]
    for col in gmail_cols:
        if col not in export_df.columns:
            export_df[col] = ""

    export_data = export_df[gmail_cols].copy()
    export_data = export_data.rename(columns={"target_capacity_mw": "target_mw"})
    return export_data


def _build_gmail_compose_url(draft_row: pd.Series) -> str:
    mailbox_email = str(draft_row.get("sender_email", "")).strip()
    recipient = str(draft_row.get("utility_contact_email", "")).strip()
    subject = str(draft_row.get("draft_subject", "")).strip()
    body = str(draft_row.get("draft_body", "")).strip()
    query_parts = [
        ("view", "cm"),
        ("fs", "1"),
        ("tf", "1"),
    ]
    if mailbox_email:
        query_parts.append(("authuser", mailbox_email))
    if recipient:
        query_parts.append(("to", recipient))
    if subject:
        query_parts.append(("su", subject))
    if body:
        query_parts.append(("body", body))
    query = "&".join(f"{key}={quote_plus(value)}" for key, value in query_parts)
    return f"https://mail.google.com/mail/?{query}"


def _render_drawer_section(title: str, fields: list[tuple[str, str]]) -> None:
    st.markdown(f"**{title}**")
    for label, value in fields:
        st.markdown(
            f"<div class='drawer-row'><span class='drawer-label'>{label}</span><span class='drawer-value'>{value}</span></div>",
            unsafe_allow_html=True,
        )


def _render_parcel_drawer(
    selected_row: pd.Series,
    *,
    target_capacity_mw: float,
    metro_sources: dict[str, tuple[str, str]],
    obscure_identity: bool = False,
    sender_name: str = "",
    sender_email: str = "",
    sender_phone: str = "",
) -> None:
    parcel_id = _row_first_nonempty_value(selected_row, ("parcel_id",), default="")
    owner_name = _row_first_nonempty_value(selected_row, ("owner_name", "OWNER_NAME"), default="--")
    parcel_id_display = _display_parcel_id(parcel_id, obscure_identity=obscure_identity)
    owner_name_display = _display_owner_name(owner_name, obscure_identity=obscure_identity)
    owner_type = _row_first_nonempty_value(selected_row, ("owner_type",), default="UNKNOWN")
    acreage_value = _row_first_numeric_value(selected_row, ("GIS_AREA", "acreage"), default=np.nan)
    score_value = _row_first_numeric_value(selected_row, ("score",), default=np.nan)
    current_use_label = _row_first_nonempty_value(selected_row, ("current_use_label",), default="Undetermined")
    current_use_screen = _row_first_nonempty_value(selected_row, ("current_use_screen",), default="REVIEW")
    current_use_confidence = _row_first_nonempty_value(
        selected_row,
        ("current_use_confidence",),
        default="low",
    )
    current_use_reason = _row_first_nonempty_value(
        selected_row,
        ("current_use_reason",),
        default="No current land-use signal was inferred.",
    )
    seller_signal = _row_first_nonempty_value(selected_row, ("seller_signal",), default="UNKNOWN")
    owner_profile = _row_first_nonempty_value(selected_row, ("owner_profile",), default="Undetermined Owner")
    seller_signal_reason = _row_first_nonempty_value(
        selected_row,
        ("seller_signal_reason",),
        default="No owner acquisition signal was inferred.",
    )
    likelihood_value = _row_first_nonempty_value(
        selected_row,
        ("mw_likelihood", "inferred_mw_band"),
        default="LOW",
    ).upper()
    metro_value = _row_first_nonempty_value(selected_row, ("metro",), default="--")
    location_context = _site_location_context(selected_row)
    neighbor_context: dict[str, object] = {}
    parcels_path, parcel_id_field = _parcel_source_for_row(selected_row, metro_sources=metro_sources)
    if parcels_path and parcel_id_field and parcel_id:
        neighbor_context = _nearby_neighbor_context(parcels_path, parcel_id_field, parcel_id)

    st.markdown("<div class='drawer-shell'>", unsafe_allow_html=True)
    st.markdown("### Parcel Intelligence")
    _render_drawer_section(
        "Overview",
        [
            ("Parcel ID", parcel_id_display),
            ("Owner", owner_name_display),
            ("Owner Type", owner_type),
            ("Acreage", _format_display_number(acreage_value, decimals=2)),
            ("Score", _format_display_number(score_value, decimals=0)),
            ("Metro", metro_value),
        ],
    )
    st.divider()

    _render_drawer_section(
        "Site Location",
        [
            ("Location", location_context["location_label"]),
            ("Coordinates", location_context["coordinates"] or "--"),
        ],
    )
    if location_context["google_maps_url"]:
        st.markdown(f"[Open in Google Maps]({location_context['google_maps_url']})")
    st.divider()

    _render_drawer_section(
        "Current Land Use",
        [
            ("Inferred Use", current_use_label),
            ("Use Screen", current_use_screen),
            ("Confidence", current_use_confidence),
            ("Reason", current_use_reason),
        ],
    )
    st.divider()

    _render_drawer_section(
        "Owner Signals",
        [
            ("Seller Signal", seller_signal),
            ("Owner Profile", owner_profile),
            ("Reason", seller_signal_reason),
        ],
    )
    st.divider()

    if neighbor_context:
        _render_drawer_section(
            "Nearby Neighbor Context",
            [
                ("Touching Parcels", str(neighbor_context.get("touching_neighbor_count", 0))),
                ("Neighbors Within 250m", str(neighbor_context.get("nearby_neighbor_count", 0))),
                ("Residential Neighbors", str(neighbor_context.get("residential_neighbor_count", 0))),
                ("Institutional Neighbors", str(neighbor_context.get("institutional_neighbor_count", 0))),
                ("Commercial Neighbors", str(neighbor_context.get("commercial_neighbor_count", 0))),
                ("Industrial Neighbors", str(neighbor_context.get("industrial_neighbor_count", 0))),
            ],
        )
        nearest_neighbors = pd.DataFrame(neighbor_context.get("nearest_neighbors", []))
        if not nearest_neighbors.empty:
            st.dataframe(nearest_neighbors, use_container_width=True, hide_index=True)
        st.divider()

    _render_drawer_section(
        "Power Intelligence",
        [
            ("Inferred MW Score", _format_display_number(selected_row.get("inferred_mw_score"), decimals=0)),
            ("MW Likelihood", likelihood_value),
            (
                "Estimated MW Range",
                _row_first_nonempty_value(selected_row, ("inferred_mw_estimated_range_mw",), default="--"),
            ),
            (
                "Substation Strength Reason",
                _row_first_nonempty_value(selected_row, ("substation_strength_reason",), default="--"),
            ),
            (
                "Inference Confidence",
                _row_first_nonempty_value(selected_row, ("inferred_mw_confidence",), default="--"),
            ),
        ],
    )
    st.divider()

    _render_drawer_section(
        "Utility Overlay",
        [
            (
                f"Utility Confirmed >={int(target_capacity_mw)}MW",
                _format_yes_no(selected_row.get("utility_meets_target_mw", False)),
            ),
            ("Utility Name", _row_first_nonempty_value(selected_row, ("utility_name",), default="--")),
            (
                "Territory",
                _row_first_nonempty_value(
                    selected_row,
                    ("territory", "utility_territory", "metro"),
                    default="--",
                ),
            ),
            (
                "Contact Email",
                _row_first_nonempty_value(
                    selected_row,
                    ("utility_contact_email", "contact_email"),
                    default="--",
                ),
            ),
            (
                "Contact Phone",
                _row_first_nonempty_value(
                    selected_row,
                    ("utility_contact_phone", "contact_phone"),
                    default="--",
                ),
            ),
        ],
    )
    st.divider()

    upgrade_year = _format_display_number(selected_row.get("substation_upgrade_year"), decimals=0)
    upgrade_mva = _format_display_number(selected_row.get("substation_upgrade_mva"), decimals=0, suffix=" MVA")
    _render_drawer_section(
        "Risk Signals",
        [
            ("Floodplain %", _format_display_number(selected_row.get("floodplain_overlap_pct"), decimals=2)),
            ("Congestion Score", _format_display_number(selected_row.get("congestion_score"), decimals=0)),
            ("Upgrade Proximity", f"{upgrade_year} / {upgrade_mva}"),
            ("Market Stress", _format_display_number(selected_row.get("market_signal_score"), decimals=0)),
        ],
    )
    st.divider()

    preview_tracking_records, preview_tracking_error = _load_tracking_records([parcel_id] if parcel_id else [])
    if preview_tracking_error:
        st.warning(f"Unable to load saved tracking notes for draft preview: {preview_tracking_error}")
    draft_preview_df = _prepare_gmail_export_frame(
        pd.DataFrame([selected_row]),
        sender_name=sender_name,
        sender_email=sender_email,
        sender_phone=sender_phone,
        tracking_records=preview_tracking_records,
    )
    draft_preview_row = draft_preview_df.iloc[0] if not draft_preview_df.empty else None
    gmail_compose_url = _build_gmail_compose_url(draft_preview_row) if draft_preview_row is not None else ""

    st.markdown("**Actions**")
    action_col1, action_col2 = st.columns(2)
    if gmail_compose_url:
        action_col1.link_button(
            "Open Workspace Gmail Compose",
            url=gmail_compose_url,
            use_container_width=True,
        )
    else:
        action_col1.button(
            "Open Workspace Gmail Compose",
            key=f"drawer_open_gmail_disabled_{parcel_id}",
            disabled=True,
            use_container_width=True,
        )
    if draft_preview_row is not None:
        action_col2.download_button(
            "Export Draft Queue",
            data=draft_preview_df.to_csv(index=False).encode("utf-8"),
            file_name=f"gridscope_parcel_{parcel_id or 'selected'}_draft_queue.csv",
            mime="text/csv",
            use_container_width=True,
        )
    else:
        action_col2.button(
            "Export Draft Queue",
            key=f"drawer_export_draft_disabled_{parcel_id}",
            disabled=True,
            use_container_width=True,
        )
    action_col3, action_col4 = st.columns(2)
    if action_col3.button("Queue for MoltBot", key=f"drawer_trigger_moltbot_{parcel_id}"):
        st.session_state["moltbot_prefill_parcel_id"] = parcel_id
        st.info("Parcel prefilled for MoltBot in the automation section below.")
    if action_col4.button("Open Map View", key=f"drawer_open_map_{parcel_id}"):
        st.session_state["drawer_focus_map_parcel_id"] = parcel_id
        st.info("Map focus prepared. Open the Map tab to inspect this parcel.")
    with st.expander("Copy Parcel JSON", expanded=False):
        st.code(json.dumps(_series_to_json_dict(selected_row), indent=2), language="json")
    if parcel_id:
        property_profile_url = _build_property_profile_url(
            parcel_id,
            obscure_identity=obscure_identity,
        )
        st.markdown(
            (
                "<a href=\""
                f"{property_profile_url}"
                "\" target=\"_blank\" rel=\"noopener noreferrer\">Open Property Profile Page</a>"
            ),
            unsafe_allow_html=True,
        )

    with st.expander("Preview Utility Draft", expanded=False):
        draft_preview_df = _prepare_gmail_export_frame(
            pd.DataFrame([selected_row]),
            sender_name=sender_name,
            sender_email=sender_email,
            sender_phone=sender_phone,
            tracking_records=preview_tracking_records,
        )
        if draft_preview_df.empty:
            st.info("Draft preview is unavailable for this parcel.")
        else:
            draft_row = draft_preview_row
            recipient_display = str(draft_row.get("utility_contact_email", "")).strip() or "Missing Recipient"
            st.text_input("To", value=recipient_display, disabled=True, key=f"draft_preview_to_{parcel_id}")
            st.text_input(
                "Subject",
                value=str(draft_row.get("draft_subject", "")),
                disabled=True,
                key=f"draft_preview_subject_{parcel_id}",
            )
            st.text_area(
                "Body",
                value=str(draft_row.get("draft_body", "")),
                height=260,
                disabled=True,
                key=f"draft_preview_body_{parcel_id}",
            )
            tracking_notes_value = str(draft_row.get("notes", "")).strip()
            if tracking_notes_value:
                st.text_area(
                    "Tracking Notes",
                    value=tracking_notes_value,
                    height=120,
                    disabled=True,
                    key=f"draft_preview_notes_{parcel_id}",
                )
            evaluation_snapshot = _evaluation_snapshot(draft_row.to_dict())
            if evaluation_snapshot:
                st.caption(evaluation_snapshot)
            st.caption(
                "Compose opens Gmail with the Workspace mailbox from Sender Email as the account hint. "
                "Use the Gmail Draft Queue section below to create real draft objects in that mailbox."
            )
            if not str(draft_row.get("utility_contact_email", "")).strip():
                st.caption("Recipient is unresolved for this parcel. Gmail will open with the To field blank.")

    st.divider()
    st.markdown("**Tracking Notes**")
    drawer_backend = drawer_store_backend()
    if drawer_backend == "google_sheets":
        st.caption("Parcel-level diligence stored by `parcel_id` in Google Sheets.")
    else:
        st.warning(
            "Google Sheets is not configured. Tracking notes will be saved locally to "
            f"`{drawer_local_store_path()}` on this GridScope instance."
        )

    parcel_state_key = parcel_id or "selected"
    record_cache_key = f"drawer_record_cache_{parcel_state_key}"
    record_error_key = f"drawer_record_error_{parcel_state_key}"

    if record_cache_key not in st.session_state:
        try:
            st.session_state[record_cache_key] = load_drawer_record(parcel_id) or {}
            st.session_state[record_error_key] = ""
        except DrawerStoreError as exc:
            st.session_state[record_cache_key] = {}
            st.session_state[record_error_key] = str(exc)

    load_error = str(st.session_state.get(record_error_key, "")).strip()
    if load_error:
        st.error(f"Unable to load existing tracking record: {load_error}")

    sheet_record = dict(st.session_state.get(record_cache_key) or {})
    defaults = _infer_moltbot_defaults(selected_row, fallback_target_mw=target_capacity_mw)
    owner_record_value = str(
        sheet_record.get("owner_name")
        or _row_first_nonempty_value(selected_row, ("owner_name", "OWNER_NAME", "owner"), default="")
    ).strip()
    address_record_value = str(sheet_record.get("address") or defaults.get("address", "")).strip()
    metro_record_value = str(sheet_record.get("metro") or defaults.get("metro", "")).strip()
    utility_name_record_value = str(
        sheet_record.get("utility_name") or defaults.get("utility_name", "")
    ).strip()
    territory_record_value = str(sheet_record.get("territory") or defaults.get("territory", "")).strip()
    utility_contact_email_record_value = str(
        sheet_record.get("utility_contact_email") or defaults.get("utility_contact_email", "")
    ).strip()
    utility_contact_phone_record_value = str(
        sheet_record.get("utility_contact_phone") or defaults.get("utility_contact_phone", "")
    ).strip()
    source_config_record_value = str(
        sheet_record.get("source_config")
        or _row_first_nonempty_value(selected_row, ("source_config",), default="")
    ).strip()
    acreage_record_value = _format_display_number(acreage_value, decimals=2)
    score_record_value = _format_display_number(score_value, decimals=0)

    status_default = str(sheet_record.get("status", DRAWER_STATUS_OPTIONS[0])).strip()
    if status_default not in DRAWER_STATUS_OPTIONS:
        status_default = DRAWER_STATUS_OPTIONS[0]
    priority_default = str(sheet_record.get("priority", DRAWER_PRIORITY_OPTIONS[1])).strip()
    if priority_default not in DRAWER_PRIORITY_OPTIONS:
        priority_default = DRAWER_PRIORITY_OPTIONS[1]
    evaluation_outcome_default = str(
        sheet_record.get("evaluation_outcome", DRAWER_EVALUATION_OUTCOME_OPTIONS[0])
    ).strip()
    if evaluation_outcome_default not in DRAWER_EVALUATION_OUTCOME_OPTIONS:
        evaluation_outcome_default = DRAWER_EVALUATION_OUTCOME_OPTIONS[0]
    residential_adjacency_risk_default = str(
        sheet_record.get("residential_adjacency_risk", DRAWER_RISK_OPTIONS[0])
    ).strip()
    if residential_adjacency_risk_default not in DRAWER_RISK_OPTIONS:
        residential_adjacency_risk_default = DRAWER_RISK_OPTIONS[0]
    zoning_risk_default = str(sheet_record.get("zoning_risk", DRAWER_RISK_OPTIONS[0])).strip()
    if zoning_risk_default not in DRAWER_RISK_OPTIONS:
        zoning_risk_default = DRAWER_RISK_OPTIONS[0]
    community_risk_default = str(sheet_record.get("community_risk", DRAWER_RISK_OPTIONS[0])).strip()
    if community_risk_default not in DRAWER_RISK_OPTIONS:
        community_risk_default = DRAWER_RISK_OPTIONS[0]
    buildable_acres_estimate_default = str(sheet_record.get("buildable_acres_estimate", "")).strip()

    target_mw_default = pd.to_numeric(
        sheet_record.get("target_mw", defaults.get("target_mw", target_capacity_mw)),
        errors="coerce",
    )
    if pd.isna(target_mw_default):
        target_mw_default = float(target_capacity_mw)

    row1_col1, row1_col2 = st.columns(2)
    status_value = row1_col1.selectbox(
        "Status",
        options=DRAWER_STATUS_OPTIONS,
        index=DRAWER_STATUS_OPTIONS.index(status_default),
        key=f"drawer_record_status_{parcel_state_key}",
    )
    priority_value = row1_col2.selectbox(
        "Risk / Priority",
        options=DRAWER_PRIORITY_OPTIONS,
        index=DRAWER_PRIORITY_OPTIONS.index(priority_default),
        key=f"drawer_record_priority_{parcel_state_key}",
    )

    row2_col1, row2_col2 = st.columns(2)
    evaluation_outcome_value = row2_col1.selectbox(
        "Evaluation Outcome",
        options=DRAWER_EVALUATION_OUTCOME_OPTIONS,
        index=DRAWER_EVALUATION_OUTCOME_OPTIONS.index(evaluation_outcome_default),
        key=f"drawer_record_evaluation_outcome_{parcel_state_key}",
        help="Your current parcel-screening conclusion.",
    )
    buildable_acres_estimate_value = row2_col2.text_input(
        "Buildable Acres Estimate",
        value=buildable_acres_estimate_default,
        key=f"drawer_record_buildable_acres_{parcel_state_key}",
        help="Operator estimate after excluding unusable area.",
    )

    row3_col1, row3_col2, row3_col3 = st.columns(3)
    residential_adjacency_risk_value = row3_col1.selectbox(
        "Residential Adjacency",
        options=DRAWER_RISK_OPTIONS,
        index=DRAWER_RISK_OPTIONS.index(residential_adjacency_risk_default),
        key=f"drawer_record_residential_adjacency_risk_{parcel_state_key}",
    )
    zoning_risk_value = row3_col2.selectbox(
        "Zoning Risk",
        options=DRAWER_RISK_OPTIONS,
        index=DRAWER_RISK_OPTIONS.index(zoning_risk_default),
        key=f"drawer_record_zoning_risk_{parcel_state_key}",
    )
    community_risk_value = row3_col3.selectbox(
        "Community Risk",
        options=DRAWER_RISK_OPTIONS,
        index=DRAWER_RISK_OPTIONS.index(community_risk_default),
        key=f"drawer_record_community_risk_{parcel_state_key}",
    )

    row4_col1, row4_col2 = st.columns(2)
    follow_up_date_value = row4_col1.text_input(
        "Follow-up Date (YYYY-MM-DD)",
        value=str(sheet_record.get("follow_up_date", "")).strip(),
        key=f"drawer_record_follow_up_date_{parcel_state_key}",
    )
    next_action_value = row4_col2.text_input(
        "Next Action",
        value=str(sheet_record.get("next_action", "")).strip(),
        key=f"drawer_record_next_action_{parcel_state_key}",
    )

    row5_col1, row5_col2 = st.columns(2)
    target_mw_value = row5_col1.number_input(
        "Target MW",
        min_value=0.0,
        value=float(target_mw_default),
        step=1.0,
        key=f"drawer_record_target_mw_{parcel_state_key}",
    )
    utility_name_value = row5_col2.text_input(
        "Utility Name",
        value=utility_name_record_value,
        key=f"drawer_record_utility_name_{parcel_state_key}",
    )

    row6_col1, row6_col2 = st.columns(2)
    territory_value = row6_col1.text_input(
        "Territory",
        value=territory_record_value,
        key=f"drawer_record_territory_{parcel_state_key}",
    )
    utility_contact_email_value = row6_col2.text_input(
        "Utility Contact Email",
        value=utility_contact_email_record_value,
        key=f"drawer_record_contact_email_{parcel_state_key}",
    )

    utility_contact_phone_value = st.text_input(
        "Utility Contact Phone",
        value=utility_contact_phone_record_value,
        key=f"drawer_record_contact_phone_{parcel_state_key}",
    )
    notes_value = st.text_area(
        "Notes / Aerial Observations",
        value=str(sheet_record.get("notes", "")).strip(),
        key=f"drawer_record_notes_{parcel_state_key}",
        height=160,
        help="Parcel-level diligence that should travel with outreach and portal validation.",
    )

    button_col1, button_col2 = st.columns(2)
    if button_col1.button(
        "Save Record",
        key=f"drawer_record_save_{parcel_state_key}",
        use_container_width=True,
        type="primary",
    ):
        if not parcel_id:
            st.error("Cannot save drawer record without a parcel_id.")
        else:
            save_payload = {
                "parcel_id": parcel_id,
                "saved_by": str(os.getenv("USER", "")).strip(),
                "status": status_value,
                "priority": priority_value,
                "evaluation_outcome": evaluation_outcome_value,
                "residential_adjacency_risk": residential_adjacency_risk_value,
                "zoning_risk": zoning_risk_value,
                "community_risk": community_risk_value,
                "buildable_acres_estimate": buildable_acres_estimate_value.strip(),
                "follow_up_date": follow_up_date_value.strip(),
                "next_action": next_action_value.strip(),
                "notes": notes_value.strip(),
                "owner_name": owner_record_value,
                "address": address_record_value,
                "metro": metro_record_value,
                "acreage": acreage_record_value,
                "score": score_record_value,
                "target_mw": target_mw_value,
                "utility_name": utility_name_value.strip(),
                "territory": territory_value.strip(),
                "utility_contact_email": utility_contact_email_value.strip(),
                "utility_contact_phone": utility_contact_phone_value.strip(),
                "source_config": source_config_record_value,
            }
            try:
                save_result = upsert_drawer_record(save_payload)
                st.session_state[record_cache_key] = dict(save_result.get("record", {}))
                st.session_state[record_error_key] = ""
                st.session_state.pop(f"moltbot_email_notes_{parcel_state_key}", None)
                row_number = save_result.get("row_number")
                action = "Updated" if bool(save_result.get("updated")) else "Saved"
                storage_label = "Google Sheets" if drawer_backend == "google_sheets" else "local tracking file"
                if drawer_backend == "google_sheets" and row_number is not None:
                    st.success(f"{action} drawer record in {storage_label} (row {row_number}).")
                else:
                    st.success(f"{action} drawer record in {storage_label}.")
            except DrawerStoreError as exc:
                st.error(f"Unable to save tracking record: {exc}")

    if button_col2.button(
        "Reload",
        key=f"drawer_record_reload_{parcel_state_key}",
        use_container_width=True,
    ):
        st.session_state.pop(record_cache_key, None)
        st.session_state.pop(record_error_key, None)
        st.rerun()

    sheet_link = drawer_sheet_url()
    if drawer_backend == "google_sheets" and sheet_link:
        st.markdown(f"[Open Tracking Sheet]({sheet_link})")
        st.caption(
            "Header schema guard is enabled by default. If header columns are changed in the sheet, "
            "writes are blocked until schema is restored."
        )
    elif drawer_backend != "google_sheets":
        st.caption(
            f"Local tracking file: `{drawer_local_store_path()}`. Configure Google Sheets for shared multi-user persistence."
        )
    st.markdown("</div>", unsafe_allow_html=True)


def _google_maps_embed_url(lat: float, lon: float, *, zoom: int = 16) -> str:
    return f"https://maps.google.com/maps?q={lat:.6f},{lon:.6f}&z={int(zoom)}&output=embed"


def _google_maps_link_url(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}"


def _google_street_view_embed_url(lat: float, lon: float) -> str:
    return (
        "https://maps.google.com/maps"
        f"?q=&layer=c&cbll={lat:.6f},{lon:.6f}&cbp=11,0,0,0,0&output=svembed"
    )


def _google_street_view_link_url(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={lat:.6f},{lon:.6f}"


def _build_single_property_map_points(
    selected_row: pd.Series,
    *,
    metro_sources: dict[str, tuple[str, str]],
    target_capacity_mw: float,
) -> pd.DataFrame:
    profile_view = pd.DataFrame([selected_row]).copy()
    profile_view = _ensure_owner_columns(profile_view)
    profile_view = _with_power_capacity_columns(
        profile_view,
        target_capacity_mw=target_capacity_mw,
    )
    profile_view["score"] = _score_series(profile_view).fillna(0)
    profile_view["parcel_id"] = profile_view["parcel_id"].fillna("").astype(str).str.strip()
    profile_view = _attach_coordinates_by_metro(profile_view, metro_sources=metro_sources)

    fallback_parcels_path: str | None = None
    fallback_parcel_id_field: str | None = None
    if len(metro_sources) == 1:
        fallback_parcels_path, fallback_parcel_id_field = next(iter(metro_sources.values()))

    return _build_map_points_from_view(
        view_df=profile_view,
        parcels_path=fallback_parcels_path,
        parcel_id_field=fallback_parcel_id_field,
        top_n=1,
    )


def _render_property_profile_page(
    selected_row: pd.Series,
    *,
    metro_sources: dict[str, tuple[str, str]],
    target_capacity_mw: float,
    obscure_identity: bool,
) -> None:
    parcel_id = _row_first_nonempty_value(selected_row, ("parcel_id",), default="")
    parcel_label = _display_parcel_id(parcel_id, obscure_identity=obscure_identity)
    owner_name = _row_first_nonempty_value(selected_row, ("owner_name", "OWNER_NAME"), default="--")
    owner_label = _display_owner_name(owner_name, obscure_identity=obscure_identity)
    metro_value = _row_first_nonempty_value(selected_row, ("metro",), default="--")
    acreage_value = _row_first_numeric_value(selected_row, ("GIS_AREA", "acreage"), default=np.nan)
    score_value = _row_first_numeric_value(selected_row, ("score",), default=np.nan)
    utility_status = _row_first_nonempty_value(
        selected_row,
        ("utility_capacity_status",),
        default="Not confirmed",
    )
    current_use_label = _row_first_nonempty_value(selected_row, ("current_use_label",), default="Undetermined")
    current_use_screen = _row_first_nonempty_value(selected_row, ("current_use_screen",), default="REVIEW")
    current_use_confidence = _row_first_nonempty_value(
        selected_row,
        ("current_use_confidence",),
        default="low",
    )
    current_use_reason = _row_first_nonempty_value(
        selected_row,
        ("current_use_reason",),
        default="No current land-use signal was inferred.",
    )
    seller_signal = _row_first_nonempty_value(selected_row, ("seller_signal",), default="UNKNOWN")
    owner_profile = _row_first_nonempty_value(selected_row, ("owner_profile",), default="Undetermined Owner")
    seller_signal_reason = _row_first_nonempty_value(
        selected_row,
        ("seller_signal_reason",),
        default="No owner acquisition signal was inferred.",
    )
    inferred_mw = _row_first_nonempty_value(
        selected_row,
        ("mw_likelihood", "inferred_mw_band"),
        default="LOW",
    ).upper()
    profile_lat = _row_first_numeric_value(
        selected_row,
        ("lat", "latitude"),
        default=float("nan"),
    )
    profile_lon = _row_first_numeric_value(
        selected_row,
        ("lon", "longitude"),
        default=float("nan"),
    )
    location_context = _site_location_context(selected_row)
    neighbor_context: dict[str, object] = {}
    parcels_path, parcel_id_field = _parcel_source_for_row(selected_row, metro_sources=metro_sources)
    if parcels_path and parcel_id_field and parcel_id:
        neighbor_context = _nearby_neighbor_context(parcels_path, parcel_id_field, parcel_id)

    st.markdown(
        f"""
        <div class="hero">
          <h1>Property Profile</h1>
          <p>Single-site marketing view for parcel diligence and outreach packaging.</p>
          <p><span class="code-chip">Parcel: {parcel_label}</span></p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    back_to_explorer_url = "./?obscure=1" if obscure_identity else "./"
    st.markdown(
        f"<a href=\"{back_to_explorer_url}\" target=\"_self\">Back to Explorer</a>",
        unsafe_allow_html=True,
    )

    summary_col1, summary_col2, summary_col3, summary_col4 = st.columns(4)
    summary_col1.metric("Parcel", parcel_label)
    summary_col2.metric("Owner", owner_label)
    summary_col3.metric("Score", _format_display_number(score_value, decimals=0))
    summary_col4.metric("Acreage", _format_display_number(acreage_value, decimals=2))

    summary_col5, summary_col6, summary_col7, summary_col8 = st.columns(4)
    summary_col5.metric("Metro", metro_value)
    summary_col6.metric("MW Likelihood", inferred_mw)
    summary_col7.metric("Utility Status", utility_status)
    summary_col8.metric("Seller Signal", seller_signal)

    st.write("### Site Location")
    location_fields_df = pd.DataFrame(
        [
            {"Field": "Location", "Value": location_context["location_label"]},
            {"Field": "Coordinates", "Value": location_context["coordinates"] or "--"},
            {"Field": "Google Maps", "Value": location_context["google_maps_url"] or "--"},
        ]
    )
    st.dataframe(location_fields_df, use_container_width=True, hide_index=True)
    if location_context["google_maps_url"]:
        st.markdown(f"[Open Parcel in Google Maps]({location_context['google_maps_url']})")

    use_col1, use_col2, use_col3 = st.columns(3)
    use_col1.metric("Current Use", current_use_label)
    use_col2.metric("Use Screen", current_use_screen)
    use_col3.metric("Confidence", current_use_confidence)

    st.write("### Current Land Use")
    st.info(
        "This module is an inferred screening layer from owner-name and zoning signals. "
        "It is useful for triage, not a legal land-use determination."
    )
    use_fields_df = pd.DataFrame(
        [
            {"Field": "Inferred Use", "Value": current_use_label},
            {"Field": "Use Screen", "Value": current_use_screen},
            {"Field": "Confidence", "Value": current_use_confidence},
            {"Field": "Reason", "Value": current_use_reason},
        ]
    )
    st.dataframe(use_fields_df, use_container_width=True, hide_index=True)

    st.write("### Owner Signals")
    owner_signal_fields_df = pd.DataFrame(
        [
            {"Field": "Seller Signal", "Value": seller_signal},
            {"Field": "Owner Profile", "Value": owner_profile},
            {"Field": "Reason", "Value": seller_signal_reason},
        ]
    )
    st.dataframe(owner_signal_fields_df, use_container_width=True, hide_index=True)

    if neighbor_context:
        st.write("### Nearby Neighbor Context")
        neighbor_fields_df = pd.DataFrame(
            [
                {"Field": "Touching Parcels", "Value": neighbor_context.get("touching_neighbor_count", 0)},
                {"Field": "Neighbors Within 250m", "Value": neighbor_context.get("nearby_neighbor_count", 0)},
                {"Field": "Residential Neighbors", "Value": neighbor_context.get("residential_neighbor_count", 0)},
                {"Field": "Institutional Neighbors", "Value": neighbor_context.get("institutional_neighbor_count", 0)},
                {"Field": "Commercial Neighbors", "Value": neighbor_context.get("commercial_neighbor_count", 0)},
                {"Field": "Industrial Neighbors", "Value": neighbor_context.get("industrial_neighbor_count", 0)},
            ]
        )
        st.dataframe(neighbor_fields_df, use_container_width=True, hide_index=True)
        nearest_neighbors = pd.DataFrame(neighbor_context.get("nearest_neighbors", []))
        if not nearest_neighbors.empty:
            st.dataframe(nearest_neighbors, use_container_width=True, hide_index=True)

    st.write("### Site Map")
    profile_map_df = _build_single_property_map_points(
        selected_row,
        metro_sources=metro_sources,
        target_capacity_mw=target_capacity_mw,
    )
    if (np.isnan(profile_lat) or np.isnan(profile_lon)) and not profile_map_df.empty:
        map_lat = pd.to_numeric(profile_map_df.iloc[0].get("lat"), errors="coerce")
        map_lon = pd.to_numeric(profile_map_df.iloc[0].get("lon"), errors="coerce")
        if pd.notna(map_lat) and pd.notna(map_lon):
            profile_lat = float(map_lat)
            profile_lon = float(map_lon)
    if profile_map_df.empty:
        st.warning("Map coordinates are unavailable for this parcel in the current profile context.")
    else:
        profile_map_df = _with_identity_display_columns(
            profile_map_df,
            obscure_identity=obscure_identity,
        )
        st.pydeck_chart(
            _build_map(
                profile_map_df,
                zoom=11.5,
                pitch=0,
                bearing=0,
                layer_id="property-parcel",
                opacity=0.9,
            ),
            use_container_width=True,
        )

    st.write("### Google Maps")
    if np.isnan(profile_lat) or np.isnan(profile_lon):
        st.warning("Google Maps embeds are unavailable because latitude/longitude were not resolved.")
    else:
        st.caption(f"Coordinates: {profile_lat:.6f}, {profile_lon:.6f}")
        maps_col, street_col = st.columns(2)
        with maps_col:
            st.markdown("**Location Map**")
            components.iframe(
                _google_maps_embed_url(profile_lat, profile_lon, zoom=16),
                height=360,
                scrolling=False,
            )
            st.markdown(
                f"[Open in Google Maps]({_google_maps_link_url(profile_lat, profile_lon)})"
            )
        with street_col:
            st.markdown("**Street View**")
            components.iframe(
                _google_street_view_embed_url(profile_lat, profile_lon),
                height=360,
                scrolling=False,
            )
            st.markdown(
                f"[Open Street View]({_google_street_view_link_url(profile_lat, profile_lon)})"
            )

    st.write("### Parcel Data")
    parcel_data = pd.DataFrame([selected_row]).copy()
    parcel_data = _ensure_owner_columns(parcel_data)
    parcel_data = _with_power_capacity_columns(parcel_data, target_capacity_mw=target_capacity_mw)
    parcel_data = _obscure_identity_for_display(parcel_data, obscure_identity=obscure_identity)
    preferred_cols = [
        "parcel_id",
        "owner_name",
        "owner_type",
        "seller_signal",
        "owner_profile",
        "seller_signal_reason",
        "current_use_label",
        "current_use_screen",
        "current_use_confidence",
        "current_use_reason",
        "metro",
        "acreage",
        "score",
        "utility_capacity_status",
        "utility_capacity_mw",
        "utility_capacity_confirmed",
        "utility_meets_target_mw",
        "inferred_mw_band",
        "inferred_mw_estimated_range_mw",
        "nearest_substation_id",
        "nearest_substation_kv",
        "distance_power_m",
        "distance_fiber_m",
        "floodplain_overlap_pct",
        "within_water_district",
        "market_signal_score",
        "market_signal_tier",
    ]
    available_cols = [col for col in preferred_cols if col in parcel_data.columns]
    if available_cols:
        st.dataframe(
            parcel_data[available_cols],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.dataframe(parcel_data, use_container_width=True, hide_index=True)

    export_col1, export_col2 = st.columns(2)
    export_col1.download_button(
        "Download Property JSON",
        data=json.dumps(_series_to_json_dict(selected_row), indent=2).encode("utf-8"),
        file_name=f"property_profile_{parcel_id or 'selected'}.json",
        mime="application/json",
        use_container_width=True,
    )
    export_col2.download_button(
        "Download Property CSV",
        data=parcel_data.to_csv(index=False).encode("utf-8"),
        file_name=f"property_profile_{parcel_id or 'selected'}.csv",
        mime="text/csv",
        use_container_width=True,
    )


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
        "metro": st.column_config.TextColumn(
            "Metro",
            help="Metro grouping used for Dallas/Houston combined analysis and filters.",
        ),
        "owner_name": st.column_config.TextColumn(
            "Owner",
            help="Owner of record from parcel data. Use title search for legal ownership confirmation.",
        ),
        "owner_type": st.column_config.TextColumn(
            "Owner Type",
            help="Rule-based owner classification used to hide non-actionable utility/government parcels.",
        ),
        "seller_signal": st.column_config.TextColumn(
            "Seller Signal",
            help="Acquisition-likelihood heuristic from owner type, owner name, and inferred current use.",
        ),
        "owner_profile": st.column_config.TextColumn(
            "Owner Profile",
            help="Owner archetype used for outreach and acquisition triage.",
        ),
        "seller_signal_reason": st.column_config.TextColumn(
            "Seller Signal Reason",
            help="Why the owner was tagged with the current seller signal.",
        ),
        "current_use_label": st.column_config.TextColumn(
            "Current Use (inferred)",
            help="Heuristic current land-use label from owner-name and zoning signals.",
        ),
        "current_use_screen": st.column_config.TextColumn(
            "Use Screen",
            help="Screening recommendation from inferred current use: BLOCKED, REVIEW, or LIKELY_CLEAR.",
        ),
        "current_use_confidence": st.column_config.TextColumn(
            "Use Confidence",
            help="Confidence level for the current-use heuristic.",
        ),
        "current_use_reason": st.column_config.TextColumn(
            "Current Use Reason",
            help="Why the parcel was tagged with the inferred current-use label.",
        ),
        "OWNER_NAME": st.column_config.TextColumn(
            "Owner (Source)",
            help="Raw owner field alias preserved for source-system compatibility.",
        ),
        "owner_normalized": st.column_config.TextColumn(
            "Owner Normalized",
            help="Normalized uppercase owner value used for matching and routing logic.",
        ),
        "owner_is_corporate": st.column_config.CheckboxColumn(
            "Corporate Owner",
            help="True when owner text appears to indicate an entity (LLC, INC, LP, etc.).",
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
        "market_signal_score": st.column_config.NumberColumn(
            "Market Signal Score",
            help="0-100 market stress score derived from ERCOT price/congestion signals for the metro.",
            format="%.0f",
        ),
        "market_signal_tier": st.column_config.TextColumn(
            "Market Signal Tier",
            help="Categorical metro-level market stress tier (LOW_STRESS, MEDIUM_STRESS, HIGH_STRESS).",
        ),
        "spp_lz_latest": st.column_config.NumberColumn(
            "LZ SPP (latest)",
            help="Latest settlement point price for the metro load zone from NP6-905.",
            format="%.2f",
        ),
        "spp_hub_latest": st.column_config.NumberColumn(
            "Hub SPP (latest)",
            help="Latest settlement point price for the metro trading hub from NP6-905.",
            format="%.2f",
        ),
        "spp_lz_hub_spread": st.column_config.NumberColumn(
            "LZ-Hub Spread",
            help="Absolute spread between load zone and hub settlement point prices.",
            format="%.2f",
        ),
        "dam_shadow_p95": st.column_config.NumberColumn(
            "DAM Shadow P95",
            help="95th percentile DAM shadow price (NP4-191) as a congestion stress signal.",
            format="%.2f",
        ),
        "rtm_adder_p90": st.column_config.NumberColumn(
            "RTM Adder P90",
            help="90th percentile RTM adder signal (NP6-793), when parsable.",
            format="%.2f",
        ),
        "rtm_mcpc_p90": st.column_config.NumberColumn(
            "RTM MCPC P90",
            help="90th percentile RTM capacity clearing price signal (NP6-796), when parsable.",
            format="%.2f",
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
        "utility_contact_phone": st.column_config.TextColumn(
            "Utility Contact Phone",
            help="Large-load intake phone for this utility (when available).",
        ),
        "utility_contact_email": st.column_config.TextColumn(
            "Utility Contact Email",
            help="Large-load intake email for this utility (when available).",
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
    metros: list[str] | None,
    capacity_first: bool,
    confidence_only: bool,
    mw_likely_high_only: bool,
    mw_likely_high_medium: bool,
    min_substation_strength_score: int,
    max_market_signal_score: int | None,
    hide_utility_owned: bool,
    hide_government_owned: bool,
    exclude_blocked_current_use: bool,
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
    view = _ensure_owner_columns(view)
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

    if metros and "metro" in filtered.columns:
        allowed = {str(value).strip() for value in metros if str(value).strip()}
        if allowed:
            filtered = filtered.loc[
                filtered["metro"].fillna("").astype(str).str.strip().isin(allowed)
            ].copy()

    if min_acreage is not None:
        filtered = filtered.loc[filtered["acreage"].fillna(-np.inf) >= float(min_acreage)].copy()

    owner_text = (owner_contains or "").strip()
    if owner_text:
        owner_col = _first_existing_column(filtered, ("owner_name", "OWNER_NAME", "owner"))
        if owner_col:
            filtered = filtered.loc[
                filtered[owner_col].fillna("").astype(str).str.contains(
                    owner_text,
                    case=False,
                    regex=False,
                )
            ].copy()
        else:
            filtered = filtered.iloc[0:0].copy()

    if hide_utility_owned and "owner_type" in filtered.columns:
        filtered = filtered.loc[
            filtered["owner_type"].fillna("").astype(str).str.upper().ne(OWNER_TYPE_UTILITY)
        ].copy()

    if hide_government_owned and "owner_type" in filtered.columns:
        filtered = filtered.loc[
            filtered["owner_type"].fillna("").astype(str).str.upper().ne(OWNER_TYPE_GOVERNMENT)
        ].copy()

    if exclude_blocked_current_use and "current_use_screen" in filtered.columns:
        filtered = filtered.loc[
            filtered["current_use_screen"].fillna("").astype(str).str.upper().ne(CURRENT_USE_BLOCKED)
        ].copy()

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

    if max_market_signal_score is not None and "market_signal_score" in filtered.columns:
        market_score = pd.to_numeric(filtered["market_signal_score"], errors="coerce")
        filtered = filtered.loc[
            market_score.isna() | market_score.le(float(max_market_signal_score))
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
    parcels_path: str | None,
    parcel_id_field: str | None,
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
        "metro",
        "score",
        "owner_name",
        "acreage",
        "current_use_label",
        "current_use_screen",
        "current_use_confidence",
        "current_use_reason",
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
        "market_signal_score",
        "market_signal_tier",
        "spp_lz_latest",
        "spp_hub_latest",
        "spp_lz_hub_spread",
        "dam_shadow_p95",
        "rtm_adder_p90",
        "rtm_mcpc_p90",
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
    for col in detail_cols:
        if col not in top_view.columns:
            top_view[col] = pd.NA
    points = top_view[detail_cols].copy()

    has_lat_lon = {"lat", "lon"}.issubset(points.columns)
    if has_lat_lon:
        points["lat"] = pd.to_numeric(points["lat"], errors="coerce")
        points["lon"] = pd.to_numeric(points["lon"], errors="coerce")
        points = points.loc[points["lat"].notna() & points["lon"].notna()].copy()
    if points.empty and parcels_path and parcel_id_field:
        parcels = _load_parcel_geometries(parcels_path, parcel_id_field)
        if parcels.empty:
            return pd.DataFrame()
        merged = parcels.merge(top_view[detail_cols], on="parcel_id", how="inner")
        if merged.empty:
            return pd.DataFrame()
        geo = gpd.GeoDataFrame(merged, geometry="geometry", crs=parcels.crs)
        if geo.crs.is_geographic:
            geo = geo.to_crs("EPSG:3857")
        geo["geometry"] = geo.geometry.representative_point()
        geo = geo.to_crs("EPSG:4326")
        geo["lon"] = geo.geometry.x
        geo["lat"] = geo.geometry.y
        points = geo.drop(columns=["geometry"], errors="ignore")
    if points.empty:
        return pd.DataFrame()

    points["score"] = pd.to_numeric(points.get("score"), errors="coerce").fillna(0)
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
            "metro",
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
            "market_signal_score",
            "market_signal_tier",
            "spp_lz_latest",
            "spp_hub_latest",
            "spp_lz_hub_spread",
            "dam_shadow_p95",
            "rtm_adder_p90",
            "rtm_mcpc_p90",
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


def _build_map(
    map_df: pd.DataFrame,
    *,
    zoom: float = 7,
    pitch: float = 22,
    bearing: float = 8,
    layer_id: str = "ranked-parcels",
    opacity: float = 0.78,
) -> pdk.Deck:
    view_state = pdk.ViewState(
        latitude=float(map_df["lat"].mean()),
        longitude=float(map_df["lon"].mean()),
        zoom=float(zoom),
        pitch=float(pitch),
        bearing=float(bearing),
    )
    layer = pdk.Layer(
        "ScatterplotLayer",
        data=map_df,
        id=layer_id,
        get_position="[lon, lat]",
        get_fill_color="[fill_r, fill_g, fill_b]",
        get_radius="radius_m",
        pickable=True,
        auto_highlight=True,
        stroked=True,
        get_line_color=st.session_state.get("map_line_color", [245, 249, 246]),
        line_width_min_pixels=1,
        opacity=float(opacity),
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
                "<b>Parcel:</b> {parcel_id_display}<br/>"
                "<b>Metro:</b> {metro}<br/>"
                "<b>Owner:</b> {owner_name_display}<br/>"
                "<b>Score:</b> {score}<br/>"
                "<b>Acreage:</b> {acreage}<br/>"
                "<b>Current Use:</b> {current_use_label} ({current_use_screen})<br/>"
                "<b>Use Confidence:</b> {current_use_confidence}<br/>"
                "<b>Market Signal:</b> {market_signal_tier} ({market_signal_score})<br/>"
                "<b>LZ/Hub SPP:</b> {spp_lz_latest} / {spp_hub_latest}<br/>"
                "<b>LZ-Hub Spread:</b> {spp_lz_hub_spread}<br/>"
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
    if "obscure_identity" not in st.session_state:
        st.session_state["obscure_identity"] = _query_param_bool("obscure", default=False)
    obscure_button_label = (
        "Show Parcel ID + Owner"
        if bool(st.session_state.get("obscure_identity", False))
        else "Obscure Parcel ID + Owner"
    )
    if st.sidebar.button(obscure_button_label, use_container_width=True):
        st.session_state["obscure_identity"] = not bool(st.session_state.get("obscure_identity", False))
    obscure_identity = bool(st.session_state.get("obscure_identity", False))
    if obscure_identity:
        st.sidebar.caption("Parcel IDs and owner names are currently obscured in the UI.")
    if "outbound_sender_name" not in st.session_state:
        st.session_state["outbound_sender_name"] = DEFAULT_OUTBOUND_SENDER_NAME
    if "outbound_sender_email" not in st.session_state:
        st.session_state["outbound_sender_email"] = DEFAULT_OUTBOUND_SENDER_EMAIL
    if "outbound_sender_phone" not in st.session_state:
        st.session_state["outbound_sender_phone"] = DEFAULT_OUTBOUND_SENDER_PHONE
    st.sidebar.markdown("**Outbound Profile**")
    st.sidebar.text_input(
        "Sender Name",
        key="outbound_sender_name",
        help="Used in the Gmail draft signoff.",
    )
    st.sidebar.text_input(
        "Sender Email",
        key="outbound_sender_email",
        help="Used in the Gmail draft signoff and as the target mailbox for direct Gmail draft creation.",
    )
    st.sidebar.text_input(
        "Sender Phone",
        key="outbound_sender_phone",
        help="Included in utility email drafts as the callback number.",
    )
    outbound_sender_name = str(st.session_state.get("outbound_sender_name", "")).strip()
    outbound_sender_email = str(st.session_state.get("outbound_sender_email", "")).strip()
    outbound_sender_phone = str(st.session_state.get("outbound_sender_phone", "")).strip()
    gmail_api_status = gmail_draft_status(outbound_sender_email)
    if gmail_api_status.enabled:
        st.sidebar.caption(
            f"Direct Gmail draft creation is enabled for `{gmail_api_status.mailbox_email}`."
        )
    else:
        st.sidebar.caption(gmail_api_status.detail)
    st.sidebar.caption(
        f"Gmail routing is restricted to the @{allowed_gmail_workspace_domain()} Workspace domain."
    )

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
    metro_scope = st.sidebar.selectbox(
        "Metro Scope",
        options=["Active Config Only", "Dallas + Houston Combined"],
        index=1,
        help=(
            "Active Config Only uses the selected config outputs. "
            "Dallas + Houston Combined loads both `config.real.tx.yaml` and "
            "`config.real.tx.houston1h.yaml` outputs into one cross-metro view."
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

    market_summary_df = _load_market_signal_summary()
    metro_sources: dict[str, tuple[str, str]] = {}
    ranked_frames: list[pd.DataFrame] = []
    new_frames: list[pd.DataFrame] = []
    dropped_frames: list[pd.DataFrame] = []

    def _append_bundle(bundle_config_path: str, metro_label: str) -> bool:
        try:
            bundle_cfg = load_config(bundle_config_path)
        except Exception:
            return False
        bundle_paths = _resolve_output_paths(bundle_cfg)
        bundle_ranked, bundle_new, bundle_dropped = _load_outputs(
            ranked_path=str(bundle_paths["ranked"]),
            new_path=str(bundle_paths["new"]),
            dropped_path=str(bundle_paths["dropped"]),
        )
        if bundle_ranked.empty and bundle_new.empty and bundle_dropped.empty:
            return False

        for frame in (bundle_ranked, bundle_new, bundle_dropped):
            if "parcel_id" in frame.columns:
                frame["parcel_id"] = frame["parcel_id"].astype(str).str.strip()
            frame["metro"] = metro_label
            frame["source_config"] = bundle_config_path
        ranked_frames.append(bundle_ranked)
        new_frames.append(bundle_new)
        dropped_frames.append(bundle_dropped)
        metro_sources[metro_label] = (
            bundle_cfg.layers.parcels.path,
            bundle_cfg.layers.parcels.parcel_id_field,
        )
        return True

    if metro_scope == "Dallas + Houston Combined":
        _append_bundle("config.real.tx.yaml", "Dallas")
        _append_bundle("config.real.tx.houston1h.yaml", "Houston")

    if not ranked_frames:
        ranked_df, new_df, dropped_df = _load_outputs(
            ranked_path=str(output_paths["ranked"]),
            new_path=str(output_paths["new"]),
            dropped_path=str(output_paths["dropped"]),
        )
        metro_label = _infer_metro_label_from_config(config_path)
        for frame in (ranked_df, new_df, dropped_df):
            if "parcel_id" in frame.columns:
                frame["parcel_id"] = frame["parcel_id"].astype(str).str.strip()
            frame["metro"] = metro_label
            frame["source_config"] = config_path
        ranked_frames.append(ranked_df)
        new_frames.append(new_df)
        dropped_frames.append(dropped_df)
        metro_sources[metro_label] = (
            config.layers.parcels.path,
            config.layers.parcels.parcel_id_field,
        )

    ranked_raw_df = pd.concat(ranked_frames, ignore_index=True, sort=False)
    new_df = pd.concat(new_frames, ignore_index=True, sort=False)
    dropped_df = pd.concat(dropped_frames, ignore_index=True, sort=False)
    ranked_raw_df = _merge_market_signals(ranked_raw_df, market_summary_df)
    new_df = _merge_market_signals(new_df, market_summary_df)
    dropped_df = _merge_market_signals(dropped_df, market_summary_df)
    ranked_raw_df = _ensure_owner_columns(ranked_raw_df)
    new_df = _ensure_owner_columns(new_df)
    dropped_df = _ensure_owner_columns(dropped_df)
    ranked_raw_df = _attach_coordinates_by_metro(ranked_raw_df, metro_sources=metro_sources)
    new_df = _attach_coordinates_by_metro(new_df, metro_sources=metro_sources)
    dropped_df = _attach_coordinates_by_metro(dropped_df, metro_sources=metro_sources)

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

    requested_view = _query_param_value("view").lower()
    requested_parcel_id = _query_param_value("parcel_id")
    if requested_view == "property_profile":
        if not requested_parcel_id:
            st.error("Missing `parcel_id` query parameter for property profile view.")
        else:
            selected_profile_row = _row_for_selected_parcel(ranked_df, requested_parcel_id)
            if selected_profile_row is None:
                st.error(f"Parcel `{requested_parcel_id}` was not found in the loaded ranked view.")
            else:
                _render_property_profile_page(
                    selected_profile_row,
                    metro_sources=metro_sources,
                    target_capacity_mw=TARGET_CAPACITY_MW,
                    obscure_identity=obscure_identity,
                )
        return

    tab_ranked, tab_matrix, tab_new, tab_dropped, tab_map, tab_history, tab_config = st.tabs(
        ["Ranked", "Matrix", "New", "Dropped", "Map", "Run History", "Config"]
    )
    ranked_filtered_view = pd.DataFrame()
    selected_metros: list[str] = []
    capacity_first_only = False
    confidence_filter_only = False
    mw_likely_high_only = False
    mw_likely_high_medium = False
    min_substation_strength_score = 0
    max_market_signal_score: int | None = None
    hide_utility_owned = True
    hide_government_owned = True
    exclude_blocked_current_use = False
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
            market_bundle = (
                market_summary_df.get("market_data_bundle", pd.Series(dtype=str))
                .dropna()
                .astype(str)
                .unique()
                .tolist()
            )
            if market_bundle:
                st.caption(f"Market signal bundle: `{market_bundle[0]}`")
            if not has_utility_capacity_inputs:
                st.info(
                    f"Utility-confirmed capacity fields are not present in this output. "
                    f"Rows are `power-proxy` only until utility interconnection data is added."
                )
            metro_options = sorted(
                ranked_view.get("metro", pd.Series(dtype=str)).dropna().astype(str).str.strip().unique().tolist()
            )
            if metro_options:
                selected_metros = st.multiselect(
                    "Metro filter",
                    options=metro_options,
                    default=metro_options,
                    help="Apply Dallas/Houston region filter across grid, matrix, and map views.",
                )
            else:
                selected_metros = []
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
            if "market_signal_score" in ranked_view.columns:
                max_market_signal_score = int(
                    st.slider(
                        "Max market signal score (lower = less stressed metro)",
                        min_value=0,
                        max_value=100,
                        value=100,
                    )
                )
            else:
                max_market_signal_score = None
            exclude_upgrade_required = st.toggle(
                "Exclude upgrade-required",
                value=False,
                help="Hide parcels where utility intake indicates upgrade_required=Y.",
            )
            hide_utility_owned = st.toggle(
                "Hide Utility-Owned Parcels",
                value=True,
                help="Exclude owner_type=UTILITY rows from view and exports.",
            )
            hide_government_owned = st.toggle(
                "Hide Government-Owned Parcels",
                value=True,
                help="Exclude owner_type=GOVERNMENT rows from view and exports.",
            )
            exclude_blocked_current_use = st.toggle(
                "Hide Current-Use Blocked Parcels",
                value=False,
                help=(
                    "Exclude parcels where inferred current use is BLOCKED, such as apartments, "
                    "active commercial uses, institutional uses, or public/utility ownership."
                ),
            )
            st.caption(
                "Current-use screening is inferred from owner-name and zoning signals in the loaded data."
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
                metros=selected_metros or None,
                capacity_first=capacity_first_only,
                confidence_only=confidence_filter_only,
                mw_likely_high_only=mw_likely_high_only,
                mw_likely_high_medium=mw_likely_high_medium,
                min_substation_strength_score=min_substation_strength_score,
                max_market_signal_score=max_market_signal_score,
                hide_utility_owned=hide_utility_owned,
                hide_government_owned=hide_government_owned,
                exclude_blocked_current_use=exclude_blocked_current_use,
                exclude_upgrade_required=exclude_upgrade_required,
                delivery_within_years=3 if delivery_within_3_years else None,
                min_score=min_score,
                min_acreage=float(min_acreage) if "acreage" in ranked_view.columns else None,
                owner_contains=owner_query if "owner_name" in ranked_view.columns else "",
                rows_limit=int(row_limit),
                target_capacity_mw=TARGET_CAPACITY_MW,
            )
            ranked_filtered_view = _attach_utility_contact_columns(
                ranked_filtered_view,
                fallback_target_mw=TARGET_CAPACITY_MW,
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
                mode_left, mode_right = st.columns([0.82, 0.18])
                mode_left.caption("Decision workflow view")
                compact_mode = mode_right.toggle(
                    "☰ Compact Mode",
                    value=bool(st.session_state.get("compact_mode", True)),
                    help="Compact matrix (default) or full raw table for advanced users.",
                )
                st.session_state["compact_mode"] = bool(compact_mode)

                if compact_mode:
                    matrix_df = _build_decision_matrix(
                        ranked_table,
                        obscure_identity=obscure_identity,
                    )
                    drawer_open = bool(st.session_state.get("parcel_drawer_open", True))
                    if drawer_open:
                        matrix_col, drawer_col = st.columns([0.68, 0.32], gap="medium")
                    else:
                        matrix_col, drawer_col = st.columns([0.94, 0.06], gap="small")

                    with matrix_col:
                        st.caption("6-column decision matrix. Streamlit dataframe virtualization handles large row counts.")
                        matrix_event = st.dataframe(
                            matrix_df[
                                [
                                    "Parcel ID",
                                    "Owner",
                                    "Owner Type",
                                    "Score",
                                    "MW Likelihood",
                                    "Acreage",
                                ]
                            ],
                            use_container_width=True,
                            hide_index=True,
                            height=620,
                            column_config={
                                "Parcel ID": st.column_config.TextColumn("Parcel ID", width="medium"),
                                "Owner": st.column_config.TextColumn("Owner", width="large"),
                                "Owner Type": st.column_config.TextColumn("Owner Type", width="small"),
                                "Score": st.column_config.NumberColumn("Score", width="small", format="%d"),
                                "MW Likelihood": st.column_config.TextColumn("MW Likelihood", width="small"),
                                "Acreage": st.column_config.NumberColumn("Acreage", width="small", format="%.2f"),
                            },
                            on_select="rerun",
                            selection_mode="single-row",
                            key="ranked_decision_matrix",
                        )
                        selected_row_idx = _extract_selected_row_index(matrix_event)
                        if selected_row_idx is not None and 0 <= selected_row_idx < len(ranked_table):
                            selected_matrix_row = ranked_table.iloc[selected_row_idx]
                            st.session_state["selected_parcel_id"] = str(
                                selected_matrix_row.get("parcel_id", "")
                            ).strip()
                            st.session_state["parcel_drawer_open"] = True

                    with drawer_col:
                        drawer_open = bool(st.session_state.get("parcel_drawer_open", True))
                        drawer_button_label = "Collapse" if drawer_open else "Expand"
                        if st.button(
                            drawer_button_label,
                            use_container_width=True,
                            key="toggle_parcel_drawer",
                        ):
                            drawer_open = not drawer_open
                            st.session_state["parcel_drawer_open"] = drawer_open

                        selected_parcel_id = str(st.session_state.get("selected_parcel_id", "")).strip()
                        selected_parcel_row = _row_for_selected_parcel(ranked_table, selected_parcel_id)
                        if selected_parcel_row is None and not ranked_table.empty:
                            selected_parcel_row = ranked_table.iloc[0]
                            st.session_state["selected_parcel_id"] = str(
                                selected_parcel_row.get("parcel_id", "")
                            ).strip()

                        if drawer_open:
                            if selected_parcel_row is None:
                                st.info("Select a row to open parcel intelligence.")
                            else:
                                _render_parcel_drawer(
                                    selected_parcel_row,
                                    target_capacity_mw=TARGET_CAPACITY_MW,
                                    metro_sources=metro_sources,
                                    obscure_identity=obscure_identity,
                                    sender_name=outbound_sender_name,
                                    sender_email=outbound_sender_email,
                                    sender_phone=outbound_sender_phone,
                                )
                        else:
                            st.caption("Drawer collapsed")
                else:
                    st.caption("Advanced full table mode")
                    ranked_table_display = _obscure_identity_for_display(
                        ranked_table,
                        obscure_identity=obscure_identity,
                    )
                    st.dataframe(
                        ranked_table_display,
                        use_container_width=True,
                        hide_index=True,
                        height=700,
                        column_config=parcel_column_config,
                    )

                # --- Gmail Draft Queue ---
                if not ranked_filtered_view.empty:
                    st.write("---")
                    st.subheader("Gmail Draft Queue")
                    st.info(
                        "Gmail is the primary outbound workflow. Open a selected parcel directly in Gmail for manual review, "
                        "or export the current filtered view as a batch draft queue for Google Sheets and Apps Script. "
                        "No emails are sent automatically."
                    )
                    if gmail_api_status.enabled:
                        st.success(
                            f"Direct Gmail draft creation is enabled for `{gmail_api_status.mailbox_email}`. "
                            "Created drafts land in Gmail Drafts for manual review and send."
                        )
                    else:
                        st.warning(gmail_api_status.detail)

                    gmail_tracking_records, gmail_tracking_error = _load_tracking_records(
                        ranked_filtered_view.get("parcel_id", pd.Series(dtype=str))
                        .fillna("")
                        .astype(str)
                        .str.strip()
                        .tolist()
                    )
                    if gmail_tracking_error:
                        st.warning(f"Unable to load saved tracking notes for Gmail draft queue: {gmail_tracking_error}")
                    export_data = _prepare_gmail_export_frame(
                        ranked_filtered_view,
                        sender_name=outbound_sender_name,
                        sender_email=outbound_sender_email,
                        sender_phone=outbound_sender_phone,
                        tracking_records=gmail_tracking_records,
                    )
                    queued_draft_count = int(
                        export_data.get("draft_status", pd.Series(dtype=str))
                        .fillna("")
                        .astype(str)
                        .eq("Queued")
                        .sum()
                    )
                    missing_recipient_count = int(
                        export_data.get("draft_status", pd.Series(dtype=str))
                        .fillna("")
                        .astype(str)
                        .eq("Missing Recipient")
                        .sum()
                    )
                    metric_col1, metric_col2 = st.columns(2)
                    metric_col1.metric("Queued Drafts", queued_draft_count)
                    metric_col2.metric("Missing Recipient", missing_recipient_count)
                    full_gmail_csv = export_data.to_csv(index=False).encode("utf-8")
                    gmail_parcel_options = (
                        export_data["parcel_id"].fillna("").astype(str).str.strip().tolist()
                        if "parcel_id" in export_data.columns
                        else []
                    )
                    gmail_parcel_options = [parcel_id for parcel_id in gmail_parcel_options if parcel_id]
                    queued_parcel_options = (
                        export_data.loc[
                            export_data.get("draft_status", pd.Series(dtype=str))
                            .fillna("")
                            .astype(str)
                            .eq("Queued"),
                            "parcel_id",
                        ]
                        .fillna("")
                        .astype(str)
                        .str.strip()
                        .tolist()
                        if "parcel_id" in export_data.columns
                        else []
                    )
                    drawer_selected_gmail_parcel_id = str(
                        st.session_state.get("selected_parcel_id", "")
                    ).strip()
                    persisted_gmail_parcel_id = str(
                        st.session_state.get("gmail_workflow_selected_parcel_id", "")
                    ).strip()
                    default_gmail_parcel_id = (
                        persisted_gmail_parcel_id
                        if persisted_gmail_parcel_id in gmail_parcel_options
                        else (
                            drawer_selected_gmail_parcel_id
                            if drawer_selected_gmail_parcel_id in gmail_parcel_options
                            else (
                                queued_parcel_options[0]
                                if queued_parcel_options
                                else (gmail_parcel_options[0] if gmail_parcel_options else "")
                            )
                        )
                    )
                    if not gmail_parcel_options:
                        st.info("No parcel IDs are available for direct Gmail review in the current filtered view.")
                    else:
                        default_gmail_index = (
                            gmail_parcel_options.index(default_gmail_parcel_id)
                            if default_gmail_parcel_id in gmail_parcel_options
                            else 0
                        )
                        selected_gmail_parcel_id = st.selectbox(
                            "Select Parcel for Gmail Review",
                            options=gmail_parcel_options,
                            index=default_gmail_index,
                            key="gmail_workflow_selected_parcel_id",
                            help="Choose a parcel to open directly in Gmail compose for review.",
                        )
                        selected_gmail_row = export_data[
                            export_data["parcel_id"].astype(str).str.strip().eq(str(selected_gmail_parcel_id))
                        ].iloc[0]
                        selected_gmail_compose_url = _build_gmail_compose_url(selected_gmail_row)
                        selected_gmail_csv = (
                            pd.DataFrame([selected_gmail_row]).to_csv(index=False).encode("utf-8")
                        )
                        selected_gmail_recipient = (
                            str(selected_gmail_row.get("utility_contact_email", "")).strip() or "Missing Recipient"
                        )
                        direct_col1, direct_col2, direct_col3 = st.columns(3)
                        if direct_col1.button(
                            "Create Selected Draft in Gmail",
                            key=f"gmail_api_create_selected_{selected_gmail_parcel_id}",
                            disabled=not gmail_api_status.enabled,
                            use_container_width=True,
                        ):
                            try:
                                with st.spinner(
                                    f"Creating Gmail draft in {gmail_api_status.mailbox_email or outbound_sender_email}..."
                                ):
                                    created_result = create_gmail_draft(
                                        selected_gmail_row.to_dict(),
                                        mailbox_email=gmail_api_status.mailbox_email,
                                    )
                                st.session_state["gmail_api_last_results"] = [
                                    {
                                        "parcel_id": selected_gmail_parcel_id,
                                        **created_result,
                                    }
                                ]
                                st.success(
                                    f"Created Gmail draft for parcel `{selected_gmail_parcel_id}` in `{created_result.get('mailbox_email', gmail_api_status.mailbox_email)}`."
                                )
                            except GmailDraftError as exc:
                                st.error(str(exc))
                        direct_col2.link_button(
                            "Open Selected Workspace Gmail Compose",
                            url=selected_gmail_compose_url,
                            use_container_width=True,
                        )
                        direct_col3.download_button(
                            label="Download Selected Draft Row (CSV)",
                            data=selected_gmail_csv,
                            file_name=f"gridscope_gmail_draft_{selected_gmail_parcel_id}.csv",
                            mime="text/csv",
                            use_container_width=True,
                        )
                        if not str(selected_gmail_row.get("utility_contact_email", "")).strip():
                            st.caption(
                                "Selected parcel has no resolved recipient. Gmail will open with a blank To field for manual completion."
                            )
                        st.caption(
                            "Compose uses the Workspace mailbox from Sender Email as the Gmail account hint. "
                            "If that account is not signed into the browser, Google will prompt for the correct Workspace login."
                        )
                        batch_confirm = st.toggle(
                            "Confirm batch Gmail draft creation for queued rows",
                            value=False,
                            key="gmail_api_batch_confirm",
                            help="Prevents accidental bulk draft creation. Re-running will create duplicate drafts.",
                        )
                        batch_col1, batch_col2 = st.columns(2)
                        if batch_col1.button(
                            f"Create {queued_draft_count} Queued Drafts in Gmail",
                            key="gmail_api_create_batch",
                            disabled=not gmail_api_status.enabled or queued_draft_count == 0 or not batch_confirm,
                            use_container_width=True,
                        ):
                            queued_rows = export_data[
                                export_data.get("draft_status", pd.Series(dtype=str))
                                .fillna("")
                                .astype(str)
                                .eq("Queued")
                            ]
                            try:
                                with st.spinner(
                                    f"Creating {len(queued_rows)} Gmail drafts in {gmail_api_status.mailbox_email or outbound_sender_email}..."
                                ):
                                    created_batch = create_gmail_drafts(
                                        queued_rows.to_dict(orient="records"),
                                        mailbox_email=gmail_api_status.mailbox_email,
                                    )
                                batch_results = []
                                for row_data, created_result in zip(
                                    queued_rows.to_dict(orient="records"),
                                    created_batch,
                                ):
                                    batch_results.append(
                                        {
                                            "parcel_id": str(row_data.get("parcel_id", "")).strip(),
                                            **created_result,
                                        }
                                    )
                                st.session_state["gmail_api_last_results"] = batch_results
                                st.success(
                                    f"Created {len(batch_results)} Gmail drafts in `{gmail_api_status.mailbox_email}`."
                                )
                            except GmailDraftError as exc:
                                st.error(str(exc))
                        batch_col2.link_button(
                            "Open Gmail Drafts Folder",
                            url=gmail_drafts_folder_url(),
                            use_container_width=True,
                        )
                        with st.expander("Preview Selected Draft", expanded=False):
                            st.text_input(
                                "To",
                                value=selected_gmail_recipient,
                                disabled=True,
                                key="gmail_queue_preview_to",
                            )
                            st.text_input(
                                "Subject",
                                value=str(selected_gmail_row.get("draft_subject", "")),
                                disabled=True,
                                key="gmail_queue_preview_subject",
                            )
                            st.text_area(
                                "Body",
                                value=str(selected_gmail_row.get("draft_body", "")),
                                height=260,
                                disabled=True,
                                key="gmail_queue_preview_body",
                            )
                            selected_tracking_notes = str(selected_gmail_row.get("notes", "")).strip()
                            if selected_tracking_notes:
                                st.text_area(
                                    "Tracking Notes",
                                    value=selected_tracking_notes,
                                    height=120,
                                    disabled=True,
                                    key="gmail_queue_preview_notes",
                                )
                            selected_evaluation_snapshot = _evaluation_snapshot(selected_gmail_row.to_dict())
                            if selected_evaluation_snapshot:
                                st.caption(selected_evaluation_snapshot)
                        last_results = st.session_state.get("gmail_api_last_results", [])
                        if last_results:
                            st.markdown("**Latest Gmail API Draft Results**")
                            results_df = pd.DataFrame(last_results)
                            if not results_df.empty:
                                st.dataframe(
                                    results_df[
                                        [
                                            col
                                            for col in (
                                                "parcel_id",
                                                "recipient",
                                                "subject",
                                                "draft_id",
                                                "message_id",
                                                "mailbox_email",
                                            )
                                            if col in results_df.columns
                                        ]
                                    ],
                                    use_container_width=True,
                                    hide_index=True,
                                )
                    st.download_button(
                        label="Download Full Gmail Draft Queue (CSV)",
                        data=full_gmail_csv,
                        file_name=f"gridscope_gmail_draft_queue_{Path(config_path).stem}.csv",
                        mime="text/csv",
                        help="Export the current filtered view as a Gmail draft queue for Google Sheets and Apps Script.",
                        use_container_width=True,
                    )

                # --- MoltBot Standalone API Integration ---
                st.write("---")
                st.subheader("MoltBot Web Automation")
                st.caption(
                    "Use MoltBot when outreach requires browser automation, portal submission, or follow-up logic beyond a manual Gmail draft."
                )
                
                with st.expander("Run Web Outreach Automation (MoltBot API)"):
                    st.info(
                        "Triggers the GridScope-MoltBot service for web-heavy automation such as portal interaction, tracking, and structured follow-up."
                    )
                    
                    molt_api_url = st.text_input("MoltBot API URL", value=_default_moltbot_api_url())
                    if _is_running_on_cloud_run() and _is_localhost_url(molt_api_url):
                        st.warning(
                            "Cloud Run runtime detected. `localhost` points to this UI container, not your "
                            "MoltBot service. Set MoltBot API URL to a reachable deployed endpoint."
                        )
                    if _is_running_in_docker():
                        st.caption(
                            "Docker UI detected: `localhost` points to this UI container. "
                            "Use `host.docker.internal:18889` for a service running on your host machine."
                        )
                    default_molt_secret = os.getenv("UI_MOLTBOT_SHARED_SECRET", "").strip()
                    molt_secret = st.text_input(
                        "MoltBot Shared Secret",
                        value=default_molt_secret,
                        type="password",
                        help="Must match MOLTBOT_SHARED_SECRET in gridscope-moltbot/.env",
                    )
                    
                    # Parcel selection from current view
                    parcel_options = (
                        ranked_filtered_view["parcel_id"].fillna("").astype(str).str.strip().tolist()
                    )
                    parcel_options = [parcel_id for parcel_id in parcel_options if parcel_id]
                    if not parcel_options:
                        st.info("No parcel IDs are available in the current filtered view.")
                    else:
                        prefill_parcel_id = str(st.session_state.get("moltbot_prefill_parcel_id", "")).strip()
                        default_index = parcel_options.index(prefill_parcel_id) if prefill_parcel_id in parcel_options else 0
                        selected_parcel_id = st.selectbox(
                            "Select Parcel to Trigger",
                            options=parcel_options,
                            index=default_index,
                        )
                        selected_row = ranked_filtered_view[
                            ranked_filtered_view["parcel_id"].astype(str).str.strip().eq(str(selected_parcel_id))
                        ].iloc[0]
                        defaults = _infer_moltbot_defaults(
                            selected_row,
                            fallback_target_mw=TARGET_CAPACITY_MW,
                        )

                        st.caption(
                            "Auto defaults based on selected parcel and metro. "
                            f"Detected metro: `{defaults.get('metro') or 'Unknown'}`"
                        )
                        edit_col1, edit_col2 = st.columns(2)
                        utility_name_val = edit_col1.text_input(
                            "Utility Name",
                            value=str(defaults.get("utility_name", "")),
                            key=f"moltbot_utility_name_{selected_parcel_id}",
                        )
                        territory_val = edit_col2.text_input(
                            "Territory",
                            value=str(defaults.get("territory", "")),
                            key=f"moltbot_territory_{selected_parcel_id}",
                        )
                        target_mw_val = edit_col1.number_input(
                            "Target MW",
                            min_value=0.0,
                            value=float(defaults.get("target_mw", TARGET_CAPACITY_MW)),
                            step=1.0,
                            key=f"moltbot_target_mw_{selected_parcel_id}",
                        )
                        utility_contact_phone_val = edit_col2.text_input(
                            "Utility Contact Phone (optional)",
                            value=str(defaults.get("utility_contact_phone", "")),
                            key=f"moltbot_utility_phone_{selected_parcel_id}",
                        )
                        utility_contact_email_val = edit_col2.text_input(
                            "Utility Contact Email (optional)",
                            value=str(defaults.get("utility_contact_email", "")),
                            key=f"moltbot_utility_email_{selected_parcel_id}",
                        )
                        ask_for_text = str(defaults.get("utility_contact_ask_for", "")).strip()
                        reference_url = str(defaults.get("utility_contact_reference_url", "")).strip()
                        if utility_contact_phone_val or utility_contact_email_val or ask_for_text:
                            contact_bits = []
                            if utility_contact_phone_val:
                                contact_bits.append(f"Phone: `{utility_contact_phone_val}`")
                            if utility_contact_email_val:
                                contact_bits.append(f"Email: `{utility_contact_email_val}`")
                            if ask_for_text:
                                contact_bits.append(f"Ask for: {ask_for_text}")
                            st.caption(" | ".join(contact_bits))
                        if reference_url:
                            st.caption(f"Reference: {reference_url}")
                        tracking_record, tracking_error = _load_tracking_record(selected_parcel_id)
                        if tracking_error:
                            st.warning(f"Unable to load saved tracking notes: {tracking_error}")
                        email_notes_key = f"moltbot_email_notes_{selected_parcel_id}"
                        if email_notes_key not in st.session_state:
                            st.session_state[email_notes_key] = _tracking_notes_prefill(tracking_record)
                        include_email_context = st.toggle(
                            "Include email routing context",
                            value=False,
                            help=(
                                "Adds optional email fields (`utility_contact_email`, `utility_contact_phone`, `owner_name`, `metro`) "
                                "to payload. Keep off if your MoltBot API enforces a strict request schema."
                            ),
                            key=f"moltbot_include_email_context_{selected_parcel_id}",
                        )
                        email_notes = st.text_area(
                            "Email Notes (optional)",
                            key=email_notes_key,
                            help="Prefilled from saved Tracking Notes when available.",
                        )
                        if _tracking_context(tracking_record):
                            st.caption(
                                "Saved Tracking Notes were loaded for this parcel. Enable email routing context to send them with the MoltBot payload."
                            )

                        if st.button("Trigger Workflow", key=f"moltbot_trigger_{selected_parcel_id}"):
                            if not molt_secret:
                                st.error("Shared Secret is required to communicate with the MoltBot API.")
                            elif _is_running_on_cloud_run() and _is_localhost_url(molt_api_url):
                                st.error(
                                    "Cannot reach MoltBot at `localhost` from Cloud Run. "
                                    "Update MoltBot API URL to your deployed MoltBot endpoint."
                                )
                            else:
                                try:
                                    import requests

                                    owner_name_payload = _row_first_nonempty_value(
                                        selected_row,
                                        ("owner_name", "OWNER_NAME", "owner"),
                                        default=str(defaults.get("owner_name", "")),
                                    )
                                    acreage_payload = _row_first_numeric_value(
                                        selected_row,
                                        ("acreage", "GIS_AREA"),
                                        default=float("nan"),
                                    )
                                    metro_payload = str(defaults.get("metro", "")).strip()
                                    address_payload = _outreach_address(
                                        str(defaults.get("address", "")),
                                        selected_parcel_id,
                                    )
                                    payload = {
                                        "parcel_id": selected_parcel_id,
                                        "address": address_payload,
                                        "target_mw": target_mw_val,
                                        "utility_name": utility_name_val.strip() or str(defaults.get("utility_name", "Unknown")),
                                        "territory": territory_val.strip() or str(defaults.get("territory", defaults.get("metro", "Unknown"))),
                                        "owner_name": owner_name_payload.strip(),
                                    }
                                    if metro_payload:
                                        payload["metro"] = metro_payload
                                    if not np.isnan(acreage_payload):
                                        payload["acreage"] = float(acreage_payload)
                                    if include_email_context:
                                        email_context = {
                                            "utility_contact_email": utility_contact_email_val.strip(),
                                            "utility_contact_phone": utility_contact_phone_val.strip(),
                                            "owner_name": owner_name_payload.strip(),
                                            "metro": metro_payload,
                                            "source_config": str(defaults.get("source_config", "")).strip(),
                                            "capacity_source": str(defaults.get("capacity_source", "")).strip(),
                                            "capacity_confidence": str(defaults.get("capacity_confidence", "")).strip(),
                                            "notes": email_notes.strip(),
                                        }
                                        email_context = {
                                            key: value
                                            for key, value in email_context.items()
                                            if str(value).strip()
                                        }
                                        if email_context:
                                            payload["email_context"] = email_context

                                    with st.spinner("Calling MoltBot API..."):
                                        attempted_urls: list[str] = []
                                        resp = None
                                        connection_error: Exception | None = None
                                        configured_base = molt_api_url.strip().rstrip("/")
                                        for base_url in _moltbot_api_url_candidates(molt_api_url):
                                            attempted_urls.append(base_url)
                                            try:
                                                resp = requests.post(
                                                    f"{base_url.rstrip('/')}/trigger/utility-validation",
                                                    headers={"X-Moltbot-Secret": molt_secret},
                                                    json=payload,
                                                    timeout=10,
                                                )
                                                if configured_base and base_url != configured_base:
                                                    st.info(
                                                        "Primary MoltBot URL was unreachable. "
                                                        f"Used fallback endpoint `{base_url}`."
                                                    )
                                                break
                                            except requests.exceptions.ConnectionError as exc:
                                                connection_error = exc

                                        if resp is None:
                                            attempted_display = ", ".join(
                                                f"`{candidate}`" for candidate in attempted_urls
                                            )
                                            st.error(
                                                "Failed to connect to MoltBot API. "
                                                f"Attempted: {attempted_display}. Error: {connection_error}"
                                            )
                                        elif resp.status_code == 200:
                                            data = resp.json()
                                            st.success(f"Trigger successful! Status: {data.get('status')}")
                                            st.json(data)
                                        else:
                                            detail = resp.text
                                            try:
                                                parsed_error = resp.json()
                                                if isinstance(parsed_error, dict):
                                                    detail = str(parsed_error.get("detail") or parsed_error)
                                            except Exception:
                                                pass

                                            if resp.status_code == 404 and "parcel not found" in detail.lower():
                                                st.error(
                                                    "MoltBot rejected this trigger because the parcel is not "
                                                    "registered in MoltBot's `parcels` table."
                                                )
                                                seed_sql = (
                                                    "insert into parcels "
                                                    "(parcel_id, address, utility_name, territory, target_mw, status) values "
                                                    f"('{_sql_escape(selected_parcel_id)}', "
                                                    f"'{_sql_escape(address_payload)}', "
                                                    f"'{_sql_escape(utility_name_val.strip() or str(defaults.get('utility_name', 'Unknown')))}', "
                                                    f"'{_sql_escape(territory_val.strip() or str(defaults.get('territory', defaults.get('metro', 'Unknown'))))}', "
                                                    f"{float(target_mw_val)}, "
                                                    "'Utility Validation Pending') "
                                                    "on conflict (parcel_id) do update set "
                                                    "address=excluded.address, "
                                                    "utility_name=excluded.utility_name, "
                                                    "territory=excluded.territory, "
                                                    "target_mw=excluded.target_mw;"
                                                )
                                                st.caption("Seed the parcel in MoltBot, then click Trigger Workflow again.")
                                                st.code(
                                                    "docker exec gridscope-moltbot-db-1 sh -lc "
                                                    "\"psql -U moltbot -d moltbot -c \\\""
                                                    + seed_sql
                                                    + "\\\"\"",
                                                    language="bash",
                                                )
                                            else:
                                                st.error(f"API Error ({resp.status_code}): {detail}")
                                except Exception as e:
                                    st.error(f"Failed to connect to MoltBot API: {e}")

                # --- Portal Integrations Agent ---
                st.write("---")
                st.subheader("Portal Integrations Agent")
                with st.expander("Build Portal Validation Automation Packet"):
                    st.info(
                        "Build an automation-ready payload for utility, ERCOT/regulatory, zoning, water, "
                        "and fiber portal validation tied to a selected parcel."
                    )
                    portal_parcel_options = (
                        ranked_filtered_view["parcel_id"].fillna("").astype(str).str.strip().tolist()
                    )
                    portal_parcel_options = [parcel_id for parcel_id in portal_parcel_options if parcel_id]
                    if not portal_parcel_options:
                        st.info("No parcel IDs are available in the current filtered view.")
                    else:
                        prefill_portal_parcel_id = str(
                            st.session_state.get("moltbot_prefill_parcel_id", "")
                        ).strip()
                        portal_default_index = (
                            portal_parcel_options.index(prefill_portal_parcel_id)
                            if prefill_portal_parcel_id in portal_parcel_options
                            else 0
                        )
                        selected_portal_parcel_id = st.selectbox(
                            "Select Parcel for Portal Agent",
                            options=portal_parcel_options,
                            index=portal_default_index,
                            key="portal_agent_selected_parcel_id",
                        )
                        selected_portal_row = ranked_filtered_view[
                            ranked_filtered_view["parcel_id"]
                            .astype(str)
                            .str.strip()
                            .eq(str(selected_portal_parcel_id))
                        ].iloc[0]
                        portal_tracking_record, portal_tracking_error = _load_tracking_record(
                            selected_portal_parcel_id
                        )
                        if portal_tracking_error:
                            st.warning(f"Unable to load saved tracking notes: {portal_tracking_error}")
                        category_options = sorted(
                            {str(entry.get("category", "")).strip() for entry in PORTAL_REFERENCE_CATALOG}
                        )
                        selected_categories = set(
                            st.multiselect(
                                "Portal Categories",
                                options=category_options,
                                default=category_options,
                                key=f"portal_agent_categories_{selected_portal_parcel_id}",
                                help="Select which portal domains the agent should cover for this run.",
                            )
                        )
                        portal_payload = _prepare_portal_agent_payload(
                            selected_portal_row,
                            fallback_target_mw=TARGET_CAPACITY_MW,
                            include_categories=selected_categories,
                            tracking_record=portal_tracking_record,
                        )
                        portal_brief = _build_portal_agent_brief(portal_payload)
                        portal_targets = portal_payload.get("portal_targets", [])
                        st.caption(
                            f"Prepared `{len(portal_targets)}` portal targets for agent execution."
                        )
                        if _tracking_context(portal_tracking_record):
                            st.caption("Included saved Tracking Notes in the portal agent context.")

                        portal_context = portal_payload.get("context", {})
                        summary_col1, summary_col2, summary_col3 = st.columns(3)
                        summary_col1.metric(
                            "Parcel",
                            str(portal_context.get("parcel_id") or "--"),
                        )
                        summary_col2.metric(
                            "Metro",
                            str(portal_context.get("metro") or "--"),
                        )
                        summary_col3.metric(
                            "Target MW",
                            _format_display_number(portal_context.get("target_mw"), decimals=0),
                        )

                        download_col1, download_col2 = st.columns(2)
                        download_col1.download_button(
                            "Download Agent Payload (JSON)",
                            data=json.dumps(portal_payload, indent=2).encode("utf-8"),
                            file_name=f"portal_agent_{selected_portal_parcel_id}.json",
                            mime="application/json",
                            use_container_width=True,
                        )
                        download_col2.download_button(
                            "Download Agent Brief (Markdown)",
                            data=portal_brief.encode("utf-8"),
                            file_name=f"portal_agent_brief_{selected_portal_parcel_id}.md",
                            mime="text/markdown",
                            use_container_width=True,
                        )

                        with st.expander("Preview Agent Brief", expanded=False):
                            st.code(portal_brief, language="markdown")

                        targets_df = pd.DataFrame(portal_targets)
                        if targets_df.empty:
                            st.warning("No portal targets selected. Choose one or more categories.")
                        else:
                            link_df = targets_df[
                                ["category", "portal_name", "metro_scope", "url", "objective"]
                            ].copy()
                            st.dataframe(
                                link_df,
                                use_container_width=True,
                                hide_index=True,
                            )

                        portal_endpoint_path = (
                            st.text_input(
                                "Portal Agent Endpoint Path",
                                value="/trigger/portal-validation",
                                key=f"portal_agent_endpoint_path_{selected_portal_parcel_id}",
                                help=(
                                    "Optional: trigger your deployed agent service directly. "
                                    "Leave default unless your API route differs."
                                ),
                            )
                            .strip()
                        )
                        if st.button(
                            "Trigger Portal Agent",
                            key=f"portal_agent_trigger_{selected_portal_parcel_id}",
                            use_container_width=True,
                        ):
                            if not portal_targets:
                                st.error("Select at least one portal category before triggering.")
                            elif not molt_secret:
                                st.error("Shared Secret is required to communicate with the agent API.")
                            elif _is_running_on_cloud_run() and _is_localhost_url(molt_api_url):
                                st.error(
                                    "Cannot reach portal agent at `localhost` from Cloud Run. "
                                    "Update MoltBot API URL to your deployed endpoint."
                                )
                            else:
                                try:
                                    import requests

                                    normalized_path = "/" + portal_endpoint_path.lstrip("/")
                                    attempted_urls: list[str] = []
                                    resp = None
                                    connection_error: Exception | None = None
                                    configured_base = molt_api_url.strip().rstrip("/")
                                    with st.spinner("Calling portal agent API..."):
                                        for base_url in _moltbot_api_url_candidates(molt_api_url):
                                            attempted_urls.append(base_url)
                                            try:
                                                resp = requests.post(
                                                    f"{base_url.rstrip('/')}{normalized_path}",
                                                    headers={"X-Moltbot-Secret": molt_secret},
                                                    json=portal_payload,
                                                    timeout=15,
                                                )
                                                if configured_base and base_url != configured_base:
                                                    st.info(
                                                        "Primary API URL was unreachable. "
                                                        f"Used fallback endpoint `{base_url}`."
                                                    )
                                                break
                                            except requests.exceptions.ConnectionError as exc:
                                                connection_error = exc
                                    if resp is None:
                                        attempted_display = ", ".join(
                                            f"`{candidate}`" for candidate in attempted_urls
                                        )
                                        st.error(
                                            "Failed to connect to portal agent API. "
                                            f"Attempted: {attempted_display}. Error: {connection_error}"
                                        )
                                    elif resp.status_code in {200, 201, 202}:
                                        try:
                                            data = resp.json()
                                        except Exception:
                                            data = {"raw_response": resp.text}
                                        st.success("Portal agent triggered successfully.")
                                        st.json(data)
                                    elif resp.status_code == 404:
                                        st.warning(
                                            f"Endpoint not found at `{normalized_path}`. "
                                            "Use the downloaded payload/brief or add this route to your agent service."
                                        )
                                    else:
                                        detail = resp.text
                                        try:
                                            parsed_error = resp.json()
                                            if isinstance(parsed_error, dict):
                                                detail = str(parsed_error.get("detail") or parsed_error)
                                        except Exception:
                                            pass
                                        st.error(f"API Error ({resp.status_code}): {detail}")
                                except Exception as exc:
                                    st.error(f"Failed to trigger portal agent API: {exc}")

    with tab_matrix:
        if ranked_filtered_view.empty:
            st.info("No parcels available under current filters for matrix view.")
        else:
            matrix_df = _build_market_matrix(ranked_filtered_view)
            if matrix_df.empty:
                st.info("Metro matrix requires a populated `metro` column.")
            else:
                st.caption(
                    "Dallas/Houston market matrix built from current filtered grid view + latest ERCOT signal bundle."
                )
                st.dataframe(
                    matrix_df,
                    use_container_width=True,
                    hide_index=True,
                )

    with tab_new:
        if new_df.empty:
            st.info(f"No new opportunities found at `{output_paths['new']}`.")
        else:
            view = new_df.copy()
            view["score"] = _score_series(view).fillna(0)
            view = _obscure_identity_for_display(view, obscure_identity=obscure_identity)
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
            view = _obscure_identity_for_display(view, obscure_identity=obscure_identity)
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
                map_view = _attach_coordinates_by_metro(
                    ranked_filtered_view,
                    metro_sources=metro_sources,
                )
                fallback_parcels_path: str | None = None
                fallback_parcel_id_field: str | None = None
                if len(metro_sources) == 1:
                    fallback_parcels_path, fallback_parcel_id_field = next(iter(metro_sources.values()))
                map_df = _build_map_points_from_view(
                    view_df=map_view,
                    parcels_path=fallback_parcels_path,
                    parcel_id_field=fallback_parcel_id_field,
                    top_n=int(top_n),
                )
            except Exception as exc:  # noqa: BLE001
                st.error(f"Unable to build map points: {exc}")
                map_df = pd.DataFrame()
            if map_df.empty:
                st.info("No parcels to plot under current filters.")
            else:
                map_df = _with_identity_display_columns(
                    map_df,
                    obscure_identity=obscure_identity,
                )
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
                focused_parcel_id = str(st.session_state.get("drawer_focus_map_parcel_id", "")).strip()

                detail_cols = [
                    "rank",
                    "parcel_id",
                    "metro",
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
                    "market_signal_score",
                    "market_signal_tier",
                    "spp_lz_latest",
                    "spp_hub_latest",
                    "spp_lz_hub_spread",
                    "dam_shadow_p95",
                    "rtm_adder_p90",
                    "rtm_mcpc_p90",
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
                selected_parcel_id = ""
                if selected_object and "parcel_id" in selected_object:
                    selected_parcel_id = str(selected_object["parcel_id"])
                elif focused_parcel_id:
                    selected_parcel_id = focused_parcel_id
                    st.caption(f"Focused from drawer action: `{focused_parcel_id}`")

                if selected_parcel_id:
                    selected_row = map_df.loc[
                        map_df["parcel_id"].astype(str) == selected_parcel_id,
                        detail_cols,
                    ].head(1)
                    if not selected_row.empty:
                        selected_row_display = _obscure_identity_for_display(
                            selected_row,
                            obscure_identity=obscure_identity,
                        )
                        st.markdown("**Selected Parcel Details**")
                        st.dataframe(
                            selected_row_display,
                            use_container_width=True,
                            hide_index=True,
                            column_config=parcel_column_config,
                        )
                else:
                    st.caption("Click a map point to inspect parcel details.")

                st.markdown("**Ranked Parcels In Map View**")
                map_view_display = _obscure_identity_for_display(
                    map_df[detail_cols],
                    obscure_identity=obscure_identity,
                )
                st.dataframe(
                    map_view_display,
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
        st.write("Metro scope")
        st.code(metro_scope, language="text")
        if metro_sources:
            st.write("Metro parcel sources")
            st.code(
                "\n".join(
                    f"{metro}: path={src[0]} | parcel_id_field={src[1]}"
                    for metro, src in metro_sources.items()
                ),
                language="text",
            )
        if not market_summary_df.empty:
            st.write("Market summary (latest bundle)")
            st.dataframe(market_summary_df, use_container_width=True, hide_index=True)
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
