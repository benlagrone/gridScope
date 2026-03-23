# External API Isolated Build

Date: March 18, 2026

## Rule

The external API is being built in isolation from the current frontend.

This means:

- no imports from the new API package into `ui_app.py`
- no edits to the current UI deploy path to support the API
- no cutover until the API is complete and parity-tested

## New Isolated Service

Files:

- `gridscope_external_api/app.py`
- `gridscope_external_api/contract.py`
- `gridscope_external_api/engine.py`
- `gridscope_external_api/markets.py`
- `gridscope_external_api/mode_registry.py`
- `gridscope_external_api/service.py`
- `gridscope_external_api/store.py`
- `Dockerfile.external_api`
- `requirements.external_api.txt`
- `scripts/start_external_api.sh`

## Current Scope

The isolated service currently provides:

- `GET /healthz`
- `GET /v1/meta/contract`
- `GET /v1/meta/boundary`
- `GET /v1/modes`
- `GET /v1/modes/{slug}`
- `GET /v1/markets`
- `GET /v1/markets/{slug}`
- `POST /v1/parcel/resolve`
- `POST /v1/evaluations/preview`
- `POST /v1/evaluate`
- `POST /v1/evaluate/compare-modes`
- `GET /v1/evaluations/{id}`
- `GET /v1/reports/{id}`

Current implementation notes:

- runs in a separate package and container path from the current UI
- uses file-backed persistence under `external_api_outputs/`
- supports deterministic scoring for `data_center`, `industrial_logistics`, and `outside_storage_flex`
- loads the same local config and data assets without modifying the frontend service

## Why Preview Still Exists

The preview endpoint still matters because it validates:

- request shape
- contract version
- mode selection
- normalized parcel identity shape

without forcing a full persisted evaluation.

## Safe Migration Path

1. Deploy the isolated API to a separate Cloud Run service.
2. Add deterministic parity tests against the current frontend-backed outputs.
3. Verify parity in staging with golden parcels and stored reports.
4. Migrate the frontend through a thin adapter and keep rollback ready.
5. Remove the old path only after the adapter has proven stable.

The frontend should not consume this service before step 3 is complete.
