# GridScope Deployment Runbook (Google Cloud Run + Google Workspace)

## Purpose

Deploy GridScope in Google Cloud with:

- Streamlit UI on Cloud Run (`APP_MODE=ui`)
- Optional API service on Cloud Run (`APP_MODE=api`)
- Pipeline execution as Cloud Run Job (`APP_MODE=run`)
- Access restricted to your Google Workspace users/groups

This runbook uses your existing `Dockerfile` and `config.real.tx.yaml`.
It intentionally uses Cloud Run Jobs for scheduled pipeline execution; it does not run `APP_MODE=schedule` as a long-lived service.

## Target Architecture

- Container image: Artifact Registry
- Runtime:
  - `gridscope-ui` (Cloud Run service, authenticated)
  - `gridscope-api` (optional Cloud Run service, authenticated)
  - `gridscope-run` (Cloud Run Job for pipeline runs)
- Storage:
  - GCS bucket for `real_data/`
  - GCS bucket for `data_sources/`
  - GCS bucket for `real_outputs/`
- Scheduling:
  - Cloud Scheduler HTTP job calling Cloud Run Jobs API

## Prerequisites

- Google Cloud project under your Workspace org
- `gcloud` CLI installed and authenticated
- Billing enabled
- You have permissions to create IAM, Artifact Registry, Cloud Run, Cloud Scheduler, and GCS resources

## 1) Set Environment Variables

```bash
export PROJECT_ID="your-project-id"
export REGION="us-central1"
export REPO="gridscope"

export UI_SERVICE="gridscope-ui"
export API_SERVICE="gridscope-api"
export RUN_JOB="gridscope-run"

export DATA_BUCKET="${PROJECT_ID}-gridscope-real-data"
export SOURCES_BUCKET="${PROJECT_ID}-gridscope-data-sources"
export OUTPUTS_BUCKET="${PROJECT_ID}-gridscope-real-outputs"

export WORKSPACE_GROUP="gridscope-users@yourdomain.com"
export RUNTIME_SA="gridscope-runtime@$PROJECT_ID.iam.gserviceaccount.com"
export UI_MOLTBOT_API_URL="https://your-moltbot-host:18889"
export UI_MOLTBOT_SHARED_SECRET="your-shared-secret"
```

## 2) Project Setup

```bash
gcloud components update
gcloud config set project "$PROJECT_ID"

gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  cloudscheduler.googleapis.com \
  storage.googleapis.com
```

## 3) Create Artifact Registry and Buckets

```bash
gcloud artifacts repositories create "$REPO" \
  --repository-format=docker \
  --location="$REGION" \
  --description="GridScope container images"

gcloud storage buckets create "gs://$DATA_BUCKET" --location="$REGION"
gcloud storage buckets create "gs://$SOURCES_BUCKET" --location="$REGION"
gcloud storage buckets create "gs://$OUTPUTS_BUCKET" --location="$REGION"
```

## 4) Create Runtime Service Account and Bucket Access

```bash
gcloud iam service-accounts create gridscope-runtime --display-name="GridScope Runtime"

gcloud storage buckets add-iam-policy-binding "gs://$DATA_BUCKET" \
  --member="serviceAccount:$RUNTIME_SA" \
  --role="roles/storage.objectViewer"

gcloud storage buckets add-iam-policy-binding "gs://$SOURCES_BUCKET" \
  --member="serviceAccount:$RUNTIME_SA" \
  --role="roles/storage.objectViewer"

gcloud storage buckets add-iam-policy-binding "gs://$OUTPUTS_BUCKET" \
  --member="serviceAccount:$RUNTIME_SA" \
  --role="roles/storage.objectAdmin"
```

## 5) Upload Runtime Data

Your config uses `/app/real_data`, `/app/data_sources`, and `/app/real_outputs`.
Upload local folders to matching bucket roots:

```bash
gcloud storage cp --recursive real_data/* "gs://$DATA_BUCKET/"
gcloud storage cp --recursive data_sources/* "gs://$SOURCES_BUCKET/"
gcloud storage cp --recursive real_outputs/* "gs://$OUTPUTS_BUCKET/"
```

## 6) Build and Push Container

```bash
export IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPO/gridscope:$(date +%Y%m%d-%H%M%S)"
gcloud builds submit --tag "$IMAGE"
```

## 7) Deploy Streamlit UI Service (Private)

```bash
gcloud run deploy "$UI_SERVICE" \
  --image "$IMAGE" \
  --region "$REGION" \
  --no-allow-unauthenticated \
  --service-account "$RUNTIME_SA" \
  --port 8501 \
  --set-env-vars APP_MODE=ui,CONFIG_PATH=/app/config.real.tx.yaml,LOG_LEVEL=INFO,UI_PORT=8501,UI_MOLTBOT_API_URL="$UI_MOLTBOT_API_URL",UI_MOLTBOT_SHARED_SECRET="$UI_MOLTBOT_SHARED_SECRET" \
  --add-volume name=realdata,type=cloud-storage,bucket="$DATA_BUCKET",readonly=true \
  --add-volume name=sources,type=cloud-storage,bucket="$SOURCES_BUCKET",readonly=true \
  --add-volume name=outputs,type=cloud-storage,bucket="$OUTPUTS_BUCKET" \
  --add-volume-mount volume=realdata,mount-path=/app/real_data \
  --add-volume-mount volume=sources,mount-path=/app/data_sources \
  --add-volume-mount volume=outputs,mount-path=/app/real_outputs
```

Grant Workspace group access:

```bash
gcloud run services add-iam-policy-binding "$UI_SERVICE" \
  --region "$REGION" \
  --member="group:$WORKSPACE_GROUP" \
  --role="roles/run.invoker"
```

## 8) Deploy API Service (Optional)

```bash
gcloud run deploy "$API_SERVICE" \
  --image "$IMAGE" \
  --region "$REGION" \
  --no-allow-unauthenticated \
  --service-account "$RUNTIME_SA" \
  --port 8080 \
  --set-env-vars APP_MODE=api,CONFIG_PATH=/app/config.real.tx.yaml,LOG_LEVEL=INFO,API_PORT=8080 \
  --add-volume name=realdata,type=cloud-storage,bucket="$DATA_BUCKET",readonly=true \
  --add-volume name=sources,type=cloud-storage,bucket="$SOURCES_BUCKET",readonly=true \
  --add-volume name=outputs,type=cloud-storage,bucket="$OUTPUTS_BUCKET" \
  --add-volume-mount volume=realdata,mount-path=/app/real_data \
  --add-volume-mount volume=sources,mount-path=/app/data_sources \
  --add-volume-mount volume=outputs,mount-path=/app/real_outputs
```

Grant Workspace group access:

```bash
gcloud run services add-iam-policy-binding "$API_SERVICE" \
  --region "$REGION" \
  --member="group:$WORKSPACE_GROUP" \
  --role="roles/run.invoker"
```

## 9) Create Pipeline Cloud Run Job

```bash
gcloud run jobs create "$RUN_JOB" \
  --image "$IMAGE" \
  --region "$REGION" \
  --service-account "$RUNTIME_SA" \
  --set-env-vars APP_MODE=run,CONFIG_PATH=/app/config.real.tx.yaml,LOG_LEVEL=INFO \
  --add-volume name=realdata,type=cloud-storage,bucket="$DATA_BUCKET",readonly=true \
  --add-volume name=sources,type=cloud-storage,bucket="$SOURCES_BUCKET",readonly=true \
  --add-volume name=outputs,type=cloud-storage,bucket="$OUTPUTS_BUCKET" \
  --add-volume-mount volume=realdata,mount-path=/app/real_data \
  --add-volume-mount volume=sources,mount-path=/app/data_sources \
  --add-volume-mount volume=outputs,mount-path=/app/real_outputs
```

Run once manually:

```bash
gcloud run jobs execute "$RUN_JOB" --region "$REGION" --wait
```

## 10) Schedule Pipeline Job

Create scheduler service account:

```bash
export SCHEDULER_SA="gridscope-scheduler@$PROJECT_ID.iam.gserviceaccount.com"
gcloud iam service-accounts create gridscope-scheduler --display-name="GridScope Scheduler"
```

Allow it to run Cloud Run jobs:

```bash
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$SCHEDULER_SA" \
  --role="roles/run.developer"
```

Create nightly trigger (6:00 UTC):

```bash
gcloud scheduler jobs create http gridscope-nightly \
  --location "$REGION" \
  --schedule "0 6 * * *" \
  --uri "https://run.googleapis.com/v2/projects/$PROJECT_ID/locations/$REGION/jobs/$RUN_JOB:run" \
  --http-method POST \
  --oauth-service-account-email "$SCHEDULER_SA" \
  --oauth-token-scope "https://www.googleapis.com/auth/cloud-platform"
```

## 11) Verify Deployment

Get URLs:

```bash
gcloud run services describe "$UI_SERVICE" --region "$REGION" --format='value(status.url)'
gcloud run services describe "$API_SERVICE" --region "$REGION" --format='value(status.url)'
```

Browser test:

- Open UI URL with a Workspace user in `WORKSPACE_GROUP`.
- Confirm Streamlit loads and reads current outputs.

API test (authenticated):

```bash
export API_URL="$(gcloud run services describe "$API_SERVICE" --region "$REGION" --format='value(status.url)')"
curl -s -H "Authorization: Bearer $(gcloud auth print-identity-token)" "$API_URL/healthz"
```

Run logs:

```bash
gcloud run services logs read "$UI_SERVICE" --region "$REGION" --limit 100
gcloud run jobs executions list --job "$RUN_JOB" --region "$REGION"
```

## 12) Release / Update Procedure

```bash
export IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPO/gridscope:$(date +%Y%m%d-%H%M%S)"
gcloud builds submit --tag "$IMAGE"

gcloud run services update "$UI_SERVICE" --region "$REGION" --image "$IMAGE"
gcloud run services update "$API_SERVICE" --region "$REGION" --image "$IMAGE"
gcloud run jobs update "$RUN_JOB" --region "$REGION" --image "$IMAGE"
```

## 13) Rollback

List revisions:

```bash
gcloud run revisions list --service "$UI_SERVICE" --region "$REGION"
```

Route all traffic back to a known-good revision:

```bash
gcloud run services update-traffic "$UI_SERVICE" \
  --region "$REGION" \
  --to-revisions REVISION_NAME=100
```

## 14) Troubleshooting

- `Config file not found at /app/config.real.tx.yaml`:
  - Ensure your image includes `config.real.tx.yaml`.
- No data in UI:
  - Confirm buckets are mounted at `/app/real_data`, `/app/data_sources`, `/app/real_outputs`.
  - Confirm `real_outputs/ranked_parcels.csv` exists in outputs bucket.
- `403 Forbidden` on UI/API:
  - Add `roles/run.invoker` for the correct Workspace group/user.
- Scheduler not triggering job:
  - Check Cloud Scheduler execution logs and scheduler SA IAM role.
- Slow cold starts:
  - Increase Cloud Run min instances for UI.

## 15) Security Baseline

- Keep services private (`--no-allow-unauthenticated`).
- Grant `roles/run.invoker` only to approved Workspace groups.
- Use dedicated service accounts for runtime and scheduler.
- Do not place secrets in config files committed to Git.

## 16) Workspace App Launcher (Optional)

For easier access, add the UI URL as a private web app in Google Admin Console and assign it to your target OU/group.
