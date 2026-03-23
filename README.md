# Automated 25MW Data Center Site Discovery Engine

Deterministic, CLI-only spatial filtering and scoring pipeline for identifying viable 25MW data center parcels.

## What It Does

For each run, the engine:

1. Ingests parcel, transmission, floodplain, fiber, water district, and optional substation/ERCOT backbone GIS layers.
2. Reprojects all layers into a projected CRS for valid meter-based distance calculations.
3. Filters parcels using acreage, zoning, floodplain overlap, and contiguity rules.
4. Filters transmission lines to `voltage >= 138kV` (configurable).
5. Calculates nearest distances (transmission/fiber/substation/backbone) with spatial index-backed nearest joins.
6. Scores parcels with power/fiber/acreage/water/flood factors plus voltage/density/backbone strategic bonuses.
7. Persists current run results to SQLAlchemy-backed DB (PostGIS preferred, SQLite fallback).
8. Computes run-to-run deltas (`new` and `dropped` opportunities).
9. Writes ranked CSV outputs.
10. Generates `utility_capacity_enrichment.csv` for capacity overlay workflows.

## Project Structure

```text
.
├── .dockerignore
├── Dockerfile
├── config.example.yaml
├── data_center_bird_dog
│   ├── __init__.py
│   ├── config.py
│   ├── filters.py
│   ├── ingest.py
│   ├── logging_utils.py
│   ├── enrichment
│   │   ├── __init__.py
│   │   └── utility_capacity.py
│   ├── persistence.py
│   ├── pipeline.py
│   ├── scheduler.py
│   └── scoring.py
├── docker
│   └── entrypoint.sh
├── docker-compose.yml
├── requirements.txt
├── run_pipeline.py
├── scripts
│   ├── fetch_substations_osm.py
│   └── generate_utility_capacity_enrichment.py
├── ui_app.py
└── schedule_pipeline.py
```

## Requirements

- Python 3.11+
- GeoPandas, Shapely, Fiona, PyProj, Pandas
- SQLAlchemy
- APScheduler
- PostGIS preferred, SQLite fallback

## Configuration

Copy and edit:

```bash
cp config.example.yaml config.yaml
```

Texas-first template:

```bash
cp config.tx.template.yaml config.tx.yaml
```

Set:

- Input GIS paths and field mappings
- Substation voltage field mapping (optional): `layers.substation.voltage_field`
- ERCOT backbone layer mapping (optional): `layers.ercot_backbone.path`
- Thresholds
- Utility territory name (optional)
- State filter settings (optional)
- Owner-type exclusions (optional): `filters.exclude_owner_types`
- Database URL
- Output directory/file names
- Schedule cron/timezone

Notes:

- Config paths authored as `/app/...` (container style) are auto-mapped to project-local paths when running outside Docker.

## Local CLI Run

Install:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run once:

```bash
python run_pipeline.py --config config.yaml --log-level INFO
```

Run once with CLI state override:

```bash
python run_pipeline.py --config config.yaml --state OR --state WA,ID --log-level INFO
```

Texas example:

```bash
python run_pipeline.py --config config.tx.yaml --state TX --log-level INFO
```

Houston IAH 10-mile Group A criteria example:

```bash
python run_pipeline.py --config config.real.tx.iah10mi.groupa.yaml --state TX --log-level INFO
```

Fetch public OSM substations (TX example):

```bash
python scripts/fetch_substations_osm.py --output real_data/tx/substations.geojson
```

Generate utility enrichment CSV from ranked output:

```bash
python scripts/generate_utility_capacity_enrichment.py --config config.real.tx.yaml --target-mw 25
```

Run scheduler:

```bash
python schedule_pipeline.py --config config.yaml --log-level INFO
```

Run scheduler with CLI state override:

```bash
python schedule_pipeline.py --config config.yaml --state OR --log-level INFO
```

Run web UI:

```bash
streamlit run ui_app.py
```

Run API server:

```bash
uvicorn data_center_bird_dog.api:app --host 0.0.0.0 --port 8080
```

The UI lets you:

- Trigger pipeline runs
- Pass optional state overrides
- Review ranked/new/dropped outputs
- Explore top-ranked parcels on a map
- Inspect run history from the configured database
- Screen parcels by inferred current land use from owner-name and zoning signals

### Drawer Persistence via Google Sheets (No App DB Changes)

The parcel drawer can store operator fields (status, priority, follow-up date, next action, contact values, notes) by `parcel_id` in Google Sheets.

Use a local `.env` file. Start from [.env.example](/Users/benjaminlagrone/Documents/projects/real-estate/data-center-bird-dog/.env.example).

```dotenv
UI_GOOGLE_SHEETS_SPREADSHEET_ID="your_spreadsheet_id"
UI_GOOGLE_SHEETS_WORKSHEET="parcel_drawer"
UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_FILE="/abs/path/key.json"
```

Optional guardrails:

```dotenv
UI_GOOGLE_SHEETS_STRICT_SCHEMA="true"
UI_GOOGLE_SHEETS_PROTECT_HEADER="true"
UI_GOOGLE_SHEETS_PROTECT_WARNING_ONLY="false"
UI_GOOGLE_SHEETS_PROTECTED_EDITOR_EMAILS="you@company.com"
```

Notes:

- Share the spreadsheet with the service account email from your credentials JSON.
- The app auto-creates the worksheet/header if missing.
- If someone changes header columns, strict schema mode will block writes until restored.

### Gmail Draft Queue (Manual Review First)

GridScope now supports two Gmail-first review workflows. Both create or prepare drafts only. Neither path sends email automatically.

Direct Gmail API draft creation in-app uses `.env` locally and `.env.gcp` for deploys.

Local `.env`:

```dotenv
UI_OUTBOUND_SENDER_NAME="Benjamin LaGrone"
UI_OUTBOUND_SENDER_EMAIL="benjamin@lecrownproperties.com"
UI_OUTBOUND_SENDER_PHONE="214-000-0000"
UI_GMAIL_DEFAULT_MAILBOX="benjamin@lecrownproperties.com"
UI_GMAIL_SERVICE_ACCOUNT_FILE="/abs/path/gmail-delegated-service-account.json"
UI_ADDRESS_LOOKUP_ENABLED="true"
UI_ADDRESS_LOOKUP_TIMEOUT_SECONDS="5"
UI_ADDRESS_LOOKUP_NOMINATIM_URL="https://nominatim.openstreetmap.org/reverse"
```

Cloud Run deploy `.env.gcp`:

```dotenv
UI_OUTBOUND_SENDER_NAME="Benjamin LaGrone"
UI_OUTBOUND_SENDER_EMAIL="benjamin@lecrownproperties.com"
UI_OUTBOUND_SENDER_PHONE="214-000-0000"
UI_GMAIL_DEFAULT_MAILBOX="benjamin@lecrownproperties.com"
UI_GMAIL_SERVICE_ACCOUNT_JSON_B64="replace-with-single-line-base64-json"
UI_ADDRESS_LOOKUP_ENABLED="true"
UI_ADDRESS_LOOKUP_TIMEOUT_SECONDS="5"
UI_ADDRESS_LOOKUP_NOMINATIM_URL="https://nominatim.openstreetmap.org/reverse"
```

Requirements:

- The service account JSON must have Google Workspace domain-wide delegation enabled.
- Your Google Workspace admin must authorize the scope `https://www.googleapis.com/auth/gmail.compose`.
- The target mailbox comes from `Sender Email` in the sidebar, or `UI_GMAIL_DEFAULT_MAILBOX` if the sidebar value is blank.
- When the parcel layer has no situs field, Gmail drafts will reverse-geocode parcel coordinates before composing the email.

What you get:

- `Create Selected Draft in Gmail` writes a real draft into the mailbox's Gmail Drafts folder.
- `Create N Queued Drafts in Gmail` writes the whole queued set into Gmail Drafts after an explicit confirmation toggle.
- `Open Gmail Drafts Folder` jumps straight to Gmail for review and manual send.

Batch draft queue fallback via Google Sheets + Apps Script:

1. In GridScope, download `Full Gmail Draft Queue (CSV)` from the ranked view or `Export Draft Queue` from a parcel drawer.
2. Import the CSV into a Google Sheet.
3. Open `Extensions > Apps Script` in that sheet.
4. Paste in `docs/gmail_draft_queue_apps_script.gs`.
5. Run `queueGridScopeDrafts()`.

Result:

- Rows with `draft_status=Queued` create drafts in your Gmail Drafts folder.
- Rows without a recipient are marked `Missing Recipient`.
- Nothing is auto-sent by either workflow.

MoltBot remote defaults (optional):

```dotenv
UI_MOLTBOT_API_URL="http://89.117.151.145:18889"
UI_MOLTBOT_SHARED_SECRET="your-shared-secret"
```

Deploy note:

- `scripts/deploy_gcp.sh` now auto-loads `.env`, `.env.local`, `.env.gcp`, and `.env.gcp.local` before building and deploying.
- Real env files are ignored by git. Use [.env.example](/Users/benjaminlagrone/Documents/projects/real-estate/data-center-bird-dog/.env.example) and [.env.gcp.example](/Users/benjaminlagrone/Documents/projects/real-estate/data-center-bird-dog/.env.gcp.example) as templates.

## Container Deployment

Build image:

```bash
docker build -t data-center-bird-dog:latest .
```

Run one pipeline execution:

```bash
docker run --rm \
  -e APP_MODE=run \
  -e CONFIG_PATH=/app/config.yaml \
  -e LOG_LEVEL=INFO \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -v "$(pwd)/data:/app/data:ro" \
  -v "$(pwd)/outputs:/app/outputs" \
  data-center-bird-dog:latest
```

Run scheduled service in-container:

```bash
docker run --rm \
  -e APP_MODE=schedule \
  -e CONFIG_PATH=/app/config.yaml \
  -e LOG_LEVEL=INFO \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -v "$(pwd)/data:/app/data:ro" \
  -v "$(pwd)/outputs:/app/outputs" \
  data-center-bird-dog:latest
```

Run web UI in-container:

```bash
docker run --rm \
  -e APP_MODE=ui \
  -e CONFIG_PATH=/app/config.yaml \
  -e LOG_LEVEL=INFO \
  -e UI_PORT=8501 \
  -p 8501:8501 \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -v "$(pwd)/data:/app/data:ro" \
  -v "$(pwd)/outputs:/app/outputs" \
  data-center-bird-dog:latest
```

Then open `http://localhost:8501`.

Run API in-container:

```bash
docker run --rm \
  -e APP_MODE=api \
  -e CONFIG_PATH=/app/config.yaml \
  -e LOG_LEVEL=INFO \
  -e API_PORT=8080 \
  -p 8080:8080 \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -v "$(pwd)/data:/app/data:ro" \
  -v "$(pwd)/outputs:/app/outputs" \
  data-center-bird-dog:latest
```

Then open `http://localhost:8080/docs` for interactive API docs.

## Docker Compose

Single-run service:

```bash
docker compose up --build site_scoring
```

UI service:

```bash
docker compose up --build site_scoring_ui
```

API service:

```bash
docker compose up --build site_scoring_api
```

The included `docker-compose.yml` mounts:

- `./config.yaml` to `/app/config.yaml`
- `./data` to `/app/data`
- `./outputs` to `/app/outputs`

## Google Cloud Deployment

For production deployment on Google Cloud Run with Google Workspace access control, see:

- `docs/deployment_runbook_gcp_cloud_run.md`
- `docs/portal_integrations_agent_tx.md` (Texas utility/zoning/water/fiber portal reference + agent automation workflow)

## API Endpoints

- `GET /healthz`: health/status.
- `GET /v1/configs`: list config YAML files visible to API container.
- `POST /v1/pipeline/run`: trigger pipeline run.
  - Body example:
    ```json
    {
      "config_path": "config.real.tx.iah10mi.groupa.yaml",
      "log_level": "INFO",
      "state_codes": ["TX"]
    }
    ```
- `GET /v1/criteria/schema`: JSON schema for structured criteria payloads.
- `POST /v1/pipeline/run_from_criteria`: trigger run from structured criteria JSON.
  - No LLM is used in this flow; field-to-config mapping is deterministic in `data_center_bird_dog/api.py`.
  - Body example:
    ```json
    {
      "base_config_path": "config.real.tx.houston1h.yaml",
      "log_level": "INFO",
      "state_codes": ["TX"],
      "output_suffix": "api_structured",
      "criteria": {
        "location": {
          "state_codes": ["TX"],
          "boundaries_path": "real_data/houston_iah_10mi_boundary.geojson"
        },
        "acreage": {
          "min_acres": 20,
          "max_acres": 50
        },
        "power": {
          "min_voltage_kv": 138,
          "max_transmission_distance_m": 1609
        },
        "flood": {
          "layer_path": "real_data/tx_houston/floodplain_fema_iah10mi.geojson",
          "zone_field": "FEMA_EXCLUDE",
          "exclude_values": ["Y"],
          "max_overlap_pct": 0
        },
        "parcel_shape": {
          "min_contiguous_ratio": 0.8
        }
      }
    }
    ```
- `GET /v1/outputs`: output file metadata and row counts.
- `GET /v1/outputs/{kind}?limit=100`: returns rows (`kind` in `ranked|new|dropped`).
- `GET /v1/outputs/{kind}/download`: download CSV output.

Optional PostGIS service is included as commented example in `docker-compose.yml`.

## Outputs

Each run writes:

- `ranked_parcels.csv`
- `new_opportunities.csv`
- `dropped_opportunities.csv`
- `utility_capacity_enrichment.csv` (proxy baseline + utility-study + manual-override merge)
- `utility_capacity_enrichment_<ranked_filename_stem>.csv` (config-specific enrichment variant for multi-config workflows)

All sorted by score descending.

## State Filtering

State filtering is optional.

- Enable `state_filter.enabled: true` in config.
- Provide `state_filter.boundaries_path` to a state polygon layer.
- Set `state_filter.state_code_field` to the state abbreviation column (default `STUSPS`).
- Set one or more `state_filter.state_codes` values (for example: `["OR", "WA"]`).
- Optional single-state fallback: set `state_filter.dataset_state_code` (for example `OR`) when no state boundary layer is available. In this mode, mismatched `--state` values fail fast, and fallback runs are blocked unless the dataset state can be verified (via an existing boundaries layer or recognizable TIGER-style filenames like `tl_2024_48***_*`).

You can also override configured state codes at runtime with `--state` on both entrypoints (`run_pipeline.py` and `schedule_pipeline.py`).

## Filtering and Scoring Rules

- Parcel acreage: `10 <= acreage <= 40`
- Zoning: industrial OR unrestricted OR null/blank
- Floodplain overlap: `<= 10%` of parcel area (100-year floodplain only)
- Parcel contiguity: largest geometry fragment ratio `>= 0.70`
- Transmission qualification: `voltage >= 138kV`
- Parcel power distance max: `<= 3218m` (2 miles), using nearest substation when available and falling back to transmission distance
- Fiber distance used in scoring up to configurable max (default 3218m)
- Substation density count within configurable radius (default 2km)
- ERCOT backbone proximity score when corridor distance is within configured threshold (default 2km)

Score components:

- Power proximity: max 40
- Fiber proximity: max 30
- Acreage fit: max 15
- Water district inclusion: max 10
- Floodplain safety: max 5
- Substation voltage adjustment: `+10` (>=345kV), `0` (>=138kV), `-15` (<138kV)
- Substation cluster bonus: `+5` (>=3 within 2km), `+10` (>=5 within 2km)
- ERCOT backbone bonus: `+8` (<=2km)

Base score is 100 before strategic adjustments.

## Database Schema

Primary required table (`parcels_scored` by default):

- `parcel_id`
- `owner_name`
- `acreage`
- `zoning`
- `distance_transmission_m`
- `distance_fiber_m`
- `within_water_district`
- `floodplain_overlap_pct`
- `score`
- `run_timestamp`

Run tracking table (`pipeline_runs`) stores one row per run for reliable delta detection, including empty runs.

## Performance Notes

- Vectorized GeoPandas operations are used throughout.
- Nearest-distance calculations use `sjoin_nearest` with spatial indexes.
- Filtering is applied early to reduce downstream compute.

For moderate county datasets, this is structured to meet sub-minute runtime when spatial indexes and local I/O are healthy.
