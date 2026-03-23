from __future__ import annotations

from pathlib import Path
import os
import tempfile
import threading
from typing import Literal
from typing import Optional
import uuid

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import yaml

from .config import load_config
from .env_loader import load_project_dotenv
from .pipeline import run_pipeline

load_project_dotenv()


API_TITLE = "Data Center Bird Dog API"
API_VERSION = "1.0.0"
DEFAULT_CONFIG_PATH = os.getenv("CONFIG_PATH", "/app/config.yaml")
_RUN_LOCK = threading.Lock()


class PipelineRunRequest(BaseModel):
    config_path: Optional[str] = Field(
        default=None,
        description="Config YAML path. Defaults to CONFIG_PATH.",
    )
    log_level: str = Field(
        default="INFO",
        description="Logging level for this run.",
    )
    state_codes: list[str] = Field(
        default_factory=list,
        description="Optional state override, e.g. ['TX'] or ['TX,OK'].",
    )


class CriteriaLocation(BaseModel):
    state_codes: list[str] = Field(
        default_factory=list,
        description="State filter codes to apply (for example ['TX']).",
    )
    boundaries_path: Optional[str] = Field(
        default=None,
        description="Optional polygon boundary layer path.",
    )


class CriteriaAcreage(BaseModel):
    min_acres: Optional[float] = None
    max_acres: Optional[float] = None


class CriteriaPower(BaseModel):
    min_voltage_kv: Optional[float] = None
    max_transmission_distance_m: Optional[float] = None


class CriteriaFlood(BaseModel):
    layer_path: Optional[str] = None
    zone_field: Optional[str] = None
    exclude_values: list[str] = Field(
        default_factory=list,
        description="Values in zone_field considered flood-risk.",
    )
    exclude_contains: list[str] = Field(
        default_factory=list,
        description="Substring tokens in zone_field considered flood-risk.",
    )
    max_overlap_pct: Optional[float] = None


class CriteriaFiber(BaseModel):
    max_distance_m: Optional[float] = None


class CriteriaParcelShape(BaseModel):
    min_contiguous_ratio: Optional[float] = None
    accepted_zoning_keywords: list[str] = Field(default_factory=list)


class CriteriaScoring(BaseModel):
    power_near_m: Optional[float] = None
    power_mid_m: Optional[float] = None
    power_near_points: Optional[int] = None
    power_mid_points: Optional[int] = None
    power_far_points: Optional[int] = None
    fiber_near_m: Optional[float] = None
    fiber_mid_m: Optional[float] = None
    fiber_near_points: Optional[int] = None
    fiber_mid_points: Optional[int] = None
    fiber_far_points: Optional[int] = None
    acreage_ideal_min: Optional[float] = None
    acreage_ideal_max: Optional[float] = None
    acreage_ideal_points: Optional[int] = None
    acreage_edge_points: Optional[int] = None
    water_inside_points: Optional[int] = None
    floodplain_zero_points: Optional[int] = None
    floodplain_partial_points: Optional[int] = None


class StructuredCriteria(BaseModel):
    location: CriteriaLocation = Field(default_factory=CriteriaLocation)
    acreage: CriteriaAcreage = Field(default_factory=CriteriaAcreage)
    power: CriteriaPower = Field(default_factory=CriteriaPower)
    flood: CriteriaFlood = Field(default_factory=CriteriaFlood)
    fiber: CriteriaFiber = Field(default_factory=CriteriaFiber)
    parcel_shape: CriteriaParcelShape = Field(default_factory=CriteriaParcelShape)
    scoring: CriteriaScoring = Field(default_factory=CriteriaScoring)


class CriteriaRunRequest(BaseModel):
    base_config_path: Optional[str] = Field(
        default=None,
        description="Base config to clone and override. Defaults to CONFIG_PATH.",
    )
    log_level: str = Field(default="INFO")
    state_codes: list[str] = Field(
        default_factory=list,
        description="Optional state override at request level.",
    )
    output_suffix: Optional[str] = Field(
        default=None,
        description="Optional suffix added to output filenames and sqlite DB filename.",
    )
    criteria: StructuredCriteria


app = FastAPI(
    title=API_TITLE,
    version=API_VERSION,
    description="HTTP API for running and querying the site scoring pipeline.",
)


def _normalize_state_codes(raw_codes: list[str]) -> list[str]:
    normalized: list[str] = []
    for raw in raw_codes:
        for token in str(raw).split(","):
            value = token.strip().upper()
            if value:
                normalized.append(value)
    return sorted(set(normalized))


def _resolve_requested_config_path(config_path: Optional[str]) -> str:
    return config_path or DEFAULT_CONFIG_PATH


def _resolve_output_paths(config_path: str) -> dict[str, Path]:
    cfg = load_config(config_path)
    output_dir = Path(cfg.output.directory)
    return {
        "ranked": output_dir / cfg.output.ranked_filename,
        "new": output_dir / cfg.output.new_filename,
        "dropped": output_dir / cfg.output.dropped_filename,
    }


def _csv_data_row_count(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8") as fh:
        line_count = sum(1 for _ in fh)
    return max(line_count - 1, 0)


def _coerce_user_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (FileNotFoundError, ValueError)):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=f"Pipeline failed: {exc}")


def _read_raw_config(config_path: str) -> dict[str, object]:
    config_file = Path(config_path).expanduser().resolve()
    if not config_file.exists():
        raise FileNotFoundError(f"Config file not found: {config_file}")
    with config_file.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    if not isinstance(raw, dict):
        raise ValueError("Base config must parse into a mapping.")
    return raw


def _with_filename_suffix(filename: str, suffix: str) -> str:
    path = Path(filename)
    return f"{path.stem}_{suffix}{path.suffix}"


def _apply_criteria_to_raw_config(
    raw: dict[str, object],
    criteria: StructuredCriteria,
    output_suffix: Optional[str],
) -> dict[str, object]:
    out = dict(raw)

    layers = dict(out.get("layers", {}))
    thresholds = dict(out.get("thresholds", {}))
    scoring = dict(out.get("scoring", {}))
    state_filter = dict(out.get("state_filter", {}))
    output = dict(out.get("output", {}))
    database = dict(out.get("database", {}))

    # Location/state overrides
    if criteria.location.state_codes:
        state_filter["enabled"] = True
        state_filter["state_codes"] = _normalize_state_codes(criteria.location.state_codes)
    if criteria.location.boundaries_path:
        state_filter["enabled"] = True
        state_filter["boundaries_path"] = criteria.location.boundaries_path

    # Acreage
    if criteria.acreage.min_acres is not None:
        thresholds["min_acreage"] = float(criteria.acreage.min_acres)
    if criteria.acreage.max_acres is not None:
        thresholds["max_acreage"] = float(criteria.acreage.max_acres)

    # Power
    if criteria.power.min_voltage_kv is not None:
        thresholds["min_voltage_kv"] = float(criteria.power.min_voltage_kv)
    if criteria.power.max_transmission_distance_m is not None:
        thresholds["max_transmission_distance_m"] = float(criteria.power.max_transmission_distance_m)

    # Flood
    flood_layer = dict(layers.get("floodplain", {}))
    if criteria.flood.layer_path:
        flood_layer["path"] = criteria.flood.layer_path
    if criteria.flood.zone_field is not None:
        flood_layer["zone_field"] = criteria.flood.zone_field
    if criteria.flood.exclude_values:
        flood_layer["hundred_year_values"] = criteria.flood.exclude_values
    if criteria.flood.exclude_contains:
        flood_layer["hundred_year_contains"] = criteria.flood.exclude_contains
    if criteria.flood.max_overlap_pct is not None:
        thresholds["max_floodplain_overlap_pct"] = float(criteria.flood.max_overlap_pct)
    if flood_layer:
        layers["floodplain"] = flood_layer

    # Fiber
    if criteria.fiber.max_distance_m is not None:
        thresholds["max_fiber_distance_m"] = float(criteria.fiber.max_distance_m)

    # Parcel shape/zoning
    if criteria.parcel_shape.min_contiguous_ratio is not None:
        thresholds["multipolygon_contiguous_ratio"] = float(criteria.parcel_shape.min_contiguous_ratio)
    if criteria.parcel_shape.accepted_zoning_keywords:
        thresholds["accepted_zoning_keywords"] = criteria.parcel_shape.accepted_zoning_keywords

    # Scoring overrides (deterministic key mapping)
    scoring_overrides = criteria.scoring.model_dump(exclude_none=True)
    for key, value in scoring_overrides.items():
        scoring[key] = value

    if output_suffix:
        safe_suffix = output_suffix.strip().replace(" ", "_")
        if safe_suffix:
            if "ranked_filename" in output:
                output["ranked_filename"] = _with_filename_suffix(output["ranked_filename"], safe_suffix)
            if "new_filename" in output:
                output["new_filename"] = _with_filename_suffix(output["new_filename"], safe_suffix)
            if "dropped_filename" in output:
                output["dropped_filename"] = _with_filename_suffix(output["dropped_filename"], safe_suffix)
            db_url = str(database.get("url", ""))
            if db_url.startswith("sqlite:///"):
                db_rel = db_url.removeprefix("sqlite:///")
                db_path = Path(db_rel)
                database["url"] = f"sqlite:///{_with_filename_suffix(str(db_path), safe_suffix)}"

    out["layers"] = layers
    out["thresholds"] = thresholds
    out["scoring"] = scoring
    out["state_filter"] = state_filter
    out["output"] = output
    out["database"] = database
    return out


def _write_temp_config(base_config_path: str, raw_config: dict[str, object]) -> str:
    base_path = Path(base_config_path).expanduser().resolve()
    temp_name = f"{base_path.stem}.criteria.{uuid.uuid4().hex[:8]}.yaml"
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        suffix=".yaml",
        prefix=temp_name + ".",
        dir=base_path.parent,
        delete=False,
    ) as fh:
        yaml.safe_dump(raw_config, fh, sort_keys=False)
        return fh.name


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {
        "status": "ok",
        "default_config_path": DEFAULT_CONFIG_PATH,
        "api_version": API_VERSION,
    }


@app.get("/v1/configs")
def list_configs() -> dict[str, list[str]]:
    configs = sorted(str(path) for path in Path(".").glob("config*.yaml"))
    return {"configs": configs}


@app.post("/v1/pipeline/run")
def run_pipeline_endpoint(payload: PipelineRunRequest) -> dict[str, object]:
    config_path = _resolve_requested_config_path(payload.config_path)
    state_codes = _normalize_state_codes(payload.state_codes)

    locked = _RUN_LOCK.acquire(blocking=False)
    if not locked:
        raise HTTPException(
            status_code=409,
            detail="Another pipeline run is already in progress.",
        )

    try:
        result = run_pipeline(
            config_path=config_path,
            log_level=payload.log_level,
            state_codes_override=state_codes or None,
        )
    except Exception as exc:  # noqa: BLE001
        raise _coerce_user_error(exc) from exc
    finally:
        _RUN_LOCK.release()

    output_paths = _resolve_output_paths(config_path)
    output_info: dict[str, dict[str, object]] = {}
    for key, path in output_paths.items():
        output_info[key] = {
            "path": str(path),
            "exists": path.exists(),
            "rows": _csv_data_row_count(path),
        }

    return {
        "result": result.to_dict(),
        "outputs": output_info,
    }


@app.get("/v1/criteria/schema")
def get_criteria_schema() -> dict[str, object]:
    return CriteriaRunRequest.model_json_schema()


@app.post("/v1/pipeline/run_from_criteria")
def run_pipeline_from_criteria(payload: CriteriaRunRequest) -> dict[str, object]:
    base_config_path = _resolve_requested_config_path(payload.base_config_path)
    request_state_codes = _normalize_state_codes(payload.state_codes)
    criteria_state_codes = _normalize_state_codes(payload.criteria.location.state_codes)
    state_codes = request_state_codes or criteria_state_codes

    locked = _RUN_LOCK.acquire(blocking=False)
    if not locked:
        raise HTTPException(
            status_code=409,
            detail="Another pipeline run is already in progress.",
        )

    temp_config_path: Optional[str] = None
    try:
        raw = _read_raw_config(base_config_path)
        raw = _apply_criteria_to_raw_config(raw, payload.criteria, payload.output_suffix)
        temp_config_path = _write_temp_config(base_config_path, raw)

        result = run_pipeline(
            config_path=temp_config_path,
            log_level=payload.log_level,
            state_codes_override=state_codes or None,
        )
        output_paths = _resolve_output_paths(temp_config_path)
    except Exception as exc:  # noqa: BLE001
        raise _coerce_user_error(exc) from exc
    finally:
        _RUN_LOCK.release()
        if temp_config_path:
            Path(temp_config_path).unlink(missing_ok=True)

    output_info: dict[str, dict[str, object]] = {}
    for key, path in output_paths.items():
        output_info[key] = {
            "path": str(path),
            "exists": path.exists(),
            "rows": _csv_data_row_count(path),
        }

    return {
        "result": result.to_dict(),
        "outputs": output_info,
    }


@app.get("/v1/outputs")
def get_outputs(
    config_path: Optional[str] = Query(default=None, description="Optional config override."),
) -> dict[str, dict[str, object]]:
    resolved_config = _resolve_requested_config_path(config_path)
    try:
        output_paths = _resolve_output_paths(resolved_config)
    except Exception as exc:  # noqa: BLE001
        raise _coerce_user_error(exc) from exc

    payload: dict[str, dict[str, object]] = {}
    for key, path in output_paths.items():
        payload[key] = {
            "path": str(path),
            "exists": path.exists(),
            "rows": _csv_data_row_count(path),
            "size_bytes": path.stat().st_size if path.exists() else 0,
        }
    return payload


@app.get("/v1/outputs/{kind}")
def get_output_rows(
    kind: Literal["ranked", "new", "dropped"],
    config_path: Optional[str] = Query(default=None, description="Optional config override."),
    limit: int = Query(default=100, ge=1, le=5000),
) -> dict[str, object]:
    resolved_config = _resolve_requested_config_path(config_path)
    try:
        output_paths = _resolve_output_paths(resolved_config)
    except Exception as exc:  # noqa: BLE001
        raise _coerce_user_error(exc) from exc

    path = output_paths[kind]
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Output file not found: {path}")

    try:
        frame = pd.read_csv(path, nrows=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Failed reading CSV: {exc}") from exc

    return {
        "kind": kind,
        "path": str(path),
        "limit": limit,
        "returned_rows": int(len(frame)),
        "total_rows": _csv_data_row_count(path),
        "rows": frame.to_dict(orient="records"),
    }


@app.get("/v1/outputs/{kind}/download")
def download_output(
    kind: Literal["ranked", "new", "dropped"],
    config_path: Optional[str] = Query(default=None, description="Optional config override."),
) -> FileResponse:
    resolved_config = _resolve_requested_config_path(config_path)
    try:
        output_paths = _resolve_output_paths(resolved_config)
    except Exception as exc:  # noqa: BLE001
        raise _coerce_user_error(exc) from exc

    path = output_paths[kind]
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Output file not found: {path}")
    return FileResponse(path=str(path), media_type="text/csv", filename=path.name)
