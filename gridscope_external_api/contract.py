from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field


CONTRACT_VERSION = "2026-03-18.v1"
MODE_SLUG = Literal["data_center", "industrial_logistics", "outside_storage_flex"]
CONFIDENCE_LEVEL = Literal["low", "moderate", "high"]
RESOLUTION_STATUS = Literal["resolved", "approximate", "unresolved"]
EVALUATION_STATUS = Literal["complete", "partial"]


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParcelLocatorInput(ContractModel):
    parcel_id: Optional[str] = Field(default=None, description="Caller-supplied parcel identifier.")
    apn: Optional[str] = Field(default=None, description="Assessor parcel number when known.")
    address: Optional[str] = Field(default=None, description="Freeform street address.")
    county: Optional[str] = Field(default=None, description="County hint for parcel lookup.")
    state_code: Optional[str] = Field(default=None, description="Two-letter state code.")
    latitude: Optional[float] = Field(default=None, description="Optional centroid latitude.")
    longitude: Optional[float] = Field(default=None, description="Optional centroid longitude.")


class ParcelGeometryInput(ContractModel):
    wkt: Optional[str] = Field(default=None, description="Optional WKT polygon geometry.")
    geojson: Optional[Dict[str, Any]] = Field(default=None, description="Optional GeoJSON geometry.")


class ParcelInput(ContractModel):
    locator: ParcelLocatorInput
    geometry: Optional[ParcelGeometryInput] = None
    market: Optional[str] = Field(default=None, description="Market slug such as tx-statewide.")


class ParcelResolveRequest(ContractModel):
    parcel: ParcelInput


class NormalizedParcel(ContractModel):
    parcel_id: Optional[str] = None
    apn: Optional[str] = None
    address: Optional[str] = None
    county: Optional[str] = None
    state_code: Optional[str] = None
    acreage: Optional[float] = None
    centroid_latitude: Optional[float] = None
    centroid_longitude: Optional[float] = None
    market: Optional[str] = None
    geometry_source: Optional[str] = None
    resolution_confidence: Optional[CONFIDENCE_LEVEL] = None


class SharedFact(ContractModel):
    key: str
    label: str
    value: Optional[Union[str, float, int, bool]] = None
    unit: Optional[str] = None
    confidence: Optional[CONFIDENCE_LEVEL] = None
    source: Optional[str] = None
    source_date: Optional[str] = None


class EvidenceItem(ContractModel):
    key: str
    label: str
    finding: str
    severity: Literal["positive", "neutral", "warning", "blocker"]
    confidence: CONFIDENCE_LEVEL
    source: Optional[str] = None


class ScoreComponent(ContractModel):
    key: str
    label: str
    contribution: float
    reason: str


class NextAction(ContractModel):
    action: str
    reason: str


class ModeEvaluation(ContractModel):
    mode: MODE_SLUG
    mode_version: str
    fit_score: float = Field(ge=0, le=100)
    confidence: CONFIDENCE_LEVEL
    disposition: Literal["strong_fit", "needs_review", "poor_fit", "blocked"]
    blockers: List[EvidenceItem] = Field(default_factory=list)
    positives: List[EvidenceItem] = Field(default_factory=list)
    score_components: List[ScoreComponent] = Field(default_factory=list)
    next_actions: List[NextAction] = Field(default_factory=list)


class ExecutiveSummary(ContractModel):
    status: Literal["not_requested", "pending", "complete"]
    summary: Optional[str] = None
    model: Optional[str] = None


class EvaluationRequest(ContractModel):
    parcel: ParcelInput
    modes: List[MODE_SLUG] = Field(default_factory=lambda: ["data_center"], min_length=1)
    include_report: bool = Field(default=True)
    include_ai_summary: bool = Field(default=False)


class EvaluationResponse(ContractModel):
    contract_version: str = Field(default=CONTRACT_VERSION)
    evaluation_id: Optional[str] = None
    report_id: Optional[str] = None
    evaluation_status: EVALUATION_STATUS = "complete"
    normalized_parcel: NormalizedParcel
    shared_facts: List[SharedFact] = Field(default_factory=list)
    mode_evaluations: List[ModeEvaluation] = Field(default_factory=list)
    executive_summary: Optional[ExecutiveSummary] = None
    warnings: List[str] = Field(default_factory=list)


class ModeComparisonResponse(ContractModel):
    contract_version: str = Field(default=CONTRACT_VERSION)
    evaluation_id: Optional[str] = None
    report_id: Optional[str] = None
    normalized_parcel: NormalizedParcel
    shared_facts: List[SharedFact] = Field(default_factory=list)
    ranked_modes: List[ModeEvaluation] = Field(default_factory=list)
    recommended_mode: Optional[MODE_SLUG] = None
    warnings: List[str] = Field(default_factory=list)


class ModeDefinition(ContractModel):
    slug: MODE_SLUG
    version: str
    name: str
    delivery_status: Literal["pilot", "planned", "deprecated"]
    summary: str
    evaluation_objective: str
    primary_customer: str
    shared_fact_keys: List[str] = Field(default_factory=list)
    score_component_keys: List[str] = Field(default_factory=list)
    hard_blocker_keys: List[str] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)


class MarketDefinition(ContractModel):
    slug: str
    name: str
    summary: str
    state_codes: List[str] = Field(default_factory=list)
    config_path: str
    delivery_status: Literal["pilot", "planned", "deprecated"] = "pilot"
    is_default: bool = False


class ServiceBoundary(ContractModel):
    gridscope_responsibilities: List[str]
    external_app_responsibilities: List[str]
    planned_internal_services: List[str]


class EvaluationPreview(ContractModel):
    contract_version: str = Field(default=CONTRACT_VERSION)
    implementation_status: Literal["preview_available"] = "preview_available"
    normalized_parcel: NormalizedParcel
    requested_modes: List[ModeDefinition]
    warnings: List[str] = Field(default_factory=list)


class ParcelResolveResponse(ContractModel):
    contract_version: str = Field(default=CONTRACT_VERSION)
    resolution_status: RESOLUTION_STATUS
    normalized_parcel: NormalizedParcel
    warnings: List[str] = Field(default_factory=list)


class ReportModeSummary(ContractModel):
    mode: MODE_SLUG
    disposition: str
    fit_score: float
    confidence: CONFIDENCE_LEVEL
    top_positives: List[str] = Field(default_factory=list)
    top_blockers: List[str] = Field(default_factory=list)
    next_actions: List[str] = Field(default_factory=list)


class ReportPayload(ContractModel):
    contract_version: str = Field(default=CONTRACT_VERSION)
    report_id: str
    evaluation_id: str
    generated_at: str
    headline: str
    normalized_parcel: NormalizedParcel
    shared_facts: List[SharedFact] = Field(default_factory=list)
    mode_summaries: List[ReportModeSummary] = Field(default_factory=list)


def build_contract_snapshot(
    modes: List[ModeDefinition],
    boundary: ServiceBoundary,
    markets: List[MarketDefinition],
) -> Dict[str, Any]:
    return {
        "contract_version": CONTRACT_VERSION,
        "request_schema": EvaluationRequest.model_json_schema(),
        "resolve_request_schema": ParcelResolveRequest.model_json_schema(),
        "resolve_response_schema": ParcelResolveResponse.model_json_schema(),
        "response_schema": EvaluationResponse.model_json_schema(),
        "comparison_schema": ModeComparisonResponse.model_json_schema(),
        "preview_schema": EvaluationPreview.model_json_schema(),
        "report_schema": ReportPayload.model_json_schema(),
        "mode_schema": ModeDefinition.model_json_schema(),
        "market_schema": MarketDefinition.model_json_schema(),
        "service_boundary": boundary.model_dump(),
        "modes": [mode.model_dump() for mode in modes],
        "markets": [market.model_dump() for market in markets],
    }
