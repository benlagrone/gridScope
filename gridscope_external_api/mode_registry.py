from __future__ import annotations

from typing import List

from .contract import ModeDefinition, ServiceBoundary


MODE_DEFINITIONS = (
    ModeDefinition(
        slug="data_center",
        version="2026-03-18.2",
        name="Data Center",
        delivery_status="pilot",
        summary="Deterministic screening for large-load digital infrastructure sites.",
        evaluation_objective="Rank parcels for hyperscale and enterprise data center suitability.",
        primary_customer="Developers, brokers, investors, and origination teams.",
        shared_fact_keys=[
            "acreage",
            "distance_power_m",
            "nearest_substation_kv",
            "distance_fiber_m",
            "floodplain_overlap_pct",
            "within_water_district",
            "regional_pending_mw",
            "current_use_screen",
            "seller_signal",
            "substation_strength_score",
            "inferred_mw_band",
        ],
        score_component_keys=[
            "power_score",
            "fiber_score",
            "acreage_score",
            "water_score",
            "floodplain_score",
            "substation_tier_score",
            "substation_density_score",
            "topology_score",
            "backbone_score",
            "congestion_score",
            "substation_upgrade_score",
        ],
        hard_blocker_keys=[
            "acreage",
            "distance_power_m",
            "floodplain_overlap_pct",
            "current_use_screen",
            "owner_type",
        ],
        notes=[
            "Uses the current deterministic data-center scoring model and evidence layer.",
            "This is the parity anchor for frontend migration.",
        ],
    ),
    ModeDefinition(
        slug="industrial_logistics",
        version="2026-03-18.2",
        name="Industrial / Logistics",
        delivery_status="pilot",
        summary="Rule-based land-use screening for warehouse and logistics parcels.",
        evaluation_objective="Compare parcels for industrial and logistics fit using shared parcel facts.",
        primary_customer="Industrial developers, land teams, and brokers.",
        shared_fact_keys=[
            "acreage",
            "floodplain_overlap_pct",
            "current_use_screen",
            "seller_signal",
            "distance_power_m",
            "distance_fiber_m",
            "within_water_district",
        ],
        score_component_keys=[
            "acreage_score",
            "floodplain_score",
            "current_use_score",
            "seller_signal_score",
            "utility_readiness_score",
            "marketability_score",
        ],
        hard_blocker_keys=["acreage", "floodplain_overlap_pct", "current_use_screen", "owner_type"],
        notes=[
            "Built on shared parcel facts so the external app can compare modes through one API.",
            "Road and neighbor-context enrichment can be layered in later without changing the contract.",
        ],
    ),
    ModeDefinition(
        slug="outside_storage_flex",
        version="2026-03-18.2",
        name="Outside Storage / Flex",
        delivery_status="pilot",
        summary="Lower-friction land-use screening for IOS and flex industrial users.",
        evaluation_objective="Identify parcels suitable for outside storage and flex industrial occupancy.",
        primary_customer="Operators, brokers, and land investors targeting lighter industrial use.",
        shared_fact_keys=[
            "acreage",
            "floodplain_overlap_pct",
            "current_use_screen",
            "seller_signal",
            "distance_power_m",
            "within_water_district",
            "largest_fragment_ratio",
        ],
        score_component_keys=[
            "acreage_score",
            "floodplain_score",
            "current_use_score",
            "seller_signal_score",
            "utility_readiness_score",
            "land_flexibility_score",
        ],
        hard_blocker_keys=["acreage", "floodplain_overlap_pct", "current_use_screen", "owner_type"],
        notes=[
            "Uses a more permissive utility fit profile than the data-center mode.",
            "Kept isolated from the frontend until parity and cutover are complete.",
        ],
    ),
)

SERVICE_BOUNDARY = ServiceBoundary(
    gridscope_responsibilities=[
        "Resolve parcel identity, geometry, and normalized parcel facts.",
        "Compute reusable enrichment facts, evidence, and deterministic mode scores.",
        "Persist evaluations, report payloads, and audit metadata keyed by evaluation_id.",
        "Serve internal analyst workflows and asynchronous evaluation jobs.",
    ],
    external_app_responsibilities=[
        "Own customer authentication, authorization, accounts, and billing.",
        "Own lead capture, CRM workflow, saved searches, and customer-facing presentation.",
        "Own branded report display, subscription packaging, and product analytics.",
        "Call GridScope through a stable API rather than embedding scoring logic locally.",
    ],
    planned_internal_services=[
        "parcel_resolution_service",
        "shared_enrichment_service",
        "mode_scoring_service",
        "comparison_service",
        "report_assembly_service",
        "evaluation_store",
        "summary_generation_service",
    ],
)


def list_modes() -> List[ModeDefinition]:
    return [mode.model_copy(deep=True) for mode in MODE_DEFINITIONS]


def get_mode(slug: str) -> ModeDefinition:
    normalized = str(slug).strip().lower()
    for mode in MODE_DEFINITIONS:
        if mode.slug == normalized:
            return mode.model_copy(deep=True)
    raise KeyError("Unknown mode: {slug}".format(slug=slug))


def get_service_boundary() -> ServiceBoundary:
    return SERVICE_BOUNDARY.model_copy(deep=True)
