from __future__ import annotations

from typing import List

from .contract import (
    EvaluationPreview,
    EvaluationRequest,
    EvaluationResponse,
    ModeComparisonResponse,
    ParcelResolveResponse,
    ReportPayload,
)
from .engine import build_resolve_response, compare_modes, evaluate_parcel, resolve_parcel
from .mode_registry import get_mode
from .store import FileEvaluationStore


def get_store() -> FileEvaluationStore:
    return FileEvaluationStore()


def build_preview(request: EvaluationRequest) -> EvaluationPreview:
    resolved = resolve_parcel(request.parcel)
    warnings = list(resolved.warnings)
    if resolved.status == "unresolved":
        warnings.append("Preview completed without a resolved parcel geometry.")
    if len(request.modes) > 1:
        warnings.append("Mode comparison is available through /v1/evaluate/compare-modes.")
    return EvaluationPreview(
        normalized_parcel=resolved.normalized_parcel,
        requested_modes=[get_mode(slug) for slug in request.modes],
        warnings=warnings,
    )


def resolve_request(request_parcel) -> ParcelResolveResponse:
    return build_resolve_response(request_parcel)


def run_evaluation(request: EvaluationRequest) -> EvaluationResponse:
    evaluation, report = evaluate_parcel(
        request.parcel,
        request.modes,
        include_report=request.include_report,
        include_ai_summary=request.include_ai_summary,
    )
    store = get_store()
    store.save_evaluation(evaluation)
    if report is not None:
        store.save_report(report)
    return evaluation


def run_mode_comparison(request: EvaluationRequest) -> ModeComparisonResponse:
    comparison, evaluation, report = compare_modes(
        request.parcel,
        request.modes,
        include_report=request.include_report,
        include_ai_summary=request.include_ai_summary,
    )
    store = get_store()
    store.save_evaluation(evaluation)
    if report is not None:
        store.save_report(report)
    return comparison


def load_evaluation(evaluation_id: str) -> EvaluationResponse:
    return get_store().load_evaluation(evaluation_id)


def load_report(report_id: str) -> ReportPayload:
    return get_store().load_report(report_id)
