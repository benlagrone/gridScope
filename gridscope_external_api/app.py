from __future__ import annotations

from typing import Dict, List

from fastapi import FastAPI, HTTPException

from .contract import (
    EvaluationPreview,
    EvaluationRequest,
    EvaluationResponse,
    ModeComparisonResponse,
    ParcelResolveRequest,
    ParcelResolveResponse,
    ReportPayload,
    build_contract_snapshot,
)
from .markets import get_market, get_default_market, list_markets
from .mode_registry import get_mode, get_service_boundary, list_modes
from .service import build_preview, load_evaluation, load_report, resolve_request, run_evaluation, run_mode_comparison


app = FastAPI(
    title="GridScope External API",
    version="1.0.0",
    description="Isolated external-facing API service kept separate from the current UI runtime.",
)


@app.get("/healthz")
def healthz() -> Dict[str, object]:
    default_market = get_default_market()
    return {
        "status": "ok",
        "service": "gridscope_external_api",
        "default_market": default_market.slug,
        "isolation": "frontend_untouched",
    }


@app.get("/v1/meta/contract")
def get_contract() -> Dict[str, object]:
    return build_contract_snapshot(
        modes=list_modes(),
        boundary=get_service_boundary(),
        markets=list_markets(),
    )


@app.get("/v1/meta/boundary")
def get_boundary() -> Dict[str, object]:
    return get_service_boundary().model_dump()


@app.get("/v1/modes")
def get_modes() -> Dict[str, List[Dict[str, object]]]:
    return {"modes": [mode.model_dump() for mode in list_modes()]}


@app.get("/v1/modes/{slug}")
def get_mode_detail(slug: str) -> Dict[str, object]:
    try:
        return get_mode(slug).model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/v1/markets")
def get_markets() -> Dict[str, List[Dict[str, object]]]:
    return {"markets": [market.model_dump() for market in list_markets()]}


@app.get("/v1/markets/{slug}")
def get_market_detail(slug: str) -> Dict[str, object]:
    try:
        return get_market(slug).model_dump()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/v1/parcel/resolve", response_model=ParcelResolveResponse)
def resolve_parcel_endpoint(payload: ParcelResolveRequest) -> ParcelResolveResponse:
    try:
        return resolve_request(payload.parcel)
    except KeyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/v1/evaluations/preview", response_model=EvaluationPreview)
def preview_evaluation(payload: EvaluationRequest) -> EvaluationPreview:
    try:
        return build_preview(payload)
    except KeyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/v1/evaluate", response_model=EvaluationResponse)
def evaluate(payload: EvaluationRequest) -> EvaluationResponse:
    try:
        return run_evaluation(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/v1/evaluate/compare-modes", response_model=ModeComparisonResponse)
def compare_modes_endpoint(payload: EvaluationRequest) -> ModeComparisonResponse:
    try:
        return run_mode_comparison(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/v1/evaluations/{evaluation_id}", response_model=EvaluationResponse)
def get_evaluation_endpoint(evaluation_id: str) -> EvaluationResponse:
    try:
        return load_evaluation(evaluation_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/v1/reports/{report_id}", response_model=ReportPayload)
def get_report_endpoint(report_id: str) -> ReportPayload:
    try:
        return load_report(report_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
