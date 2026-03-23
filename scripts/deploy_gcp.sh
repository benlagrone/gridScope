#!/bin/bash
# deploy_gcp.sh - Deploy GridScope to Google Cloud Run

set -e

load_env_file() {
  local env_file="$1"
  if [ -f "$env_file" ]; then
    echo "Loading env file: $env_file"
    set -a
    . "$env_file"
    set +a
  fi
}

load_env_file ".env"
load_env_file ".env.local"
load_env_file ".env.gcp"
load_env_file ".env.gcp.local"
if [ -n "${ENV_FILE:-}" ]; then
  load_env_file "$ENV_FILE"
fi

# --- Configuration ---
PROJECT_ID="gridscope-1771989723"
REGION="us-central1"
REPO="gridscope"
RUNTIME_SA="gridscope-runtime@$PROJECT_ID.iam.gserviceaccount.com"
ALLOWED_DOMAIN="lecrownproperties.com"
UI_MIN_INSTANCES="${UI_MIN_INSTANCES:-1}"

DATA_BUCKET="${PROJECT_ID}-gridscope-real-data"
SOURCES_BUCKET="${PROJECT_ID}-gridscope-data-sources"
OUTPUTS_BUCKET="${PROJECT_ID}-gridscope-real-outputs"
UI_MOLTBOT_API_URL="${UI_MOLTBOT_API_URL:-}"
UI_MOLTBOT_SHARED_SECRET="${UI_MOLTBOT_SHARED_SECRET:-}"
UI_OUTBOUND_SENDER_NAME="${UI_OUTBOUND_SENDER_NAME:-}"
UI_OUTBOUND_SENDER_EMAIL="${UI_OUTBOUND_SENDER_EMAIL:-}"
UI_GMAIL_DEFAULT_MAILBOX="${UI_GMAIL_DEFAULT_MAILBOX:-}"
UI_GMAIL_SERVICE_ACCOUNT_JSON_B64="${UI_GMAIL_SERVICE_ACCOUNT_JSON_B64:-}"
UI_GOOGLE_SHEETS_SPREADSHEET_ID="${UI_GOOGLE_SHEETS_SPREADSHEET_ID:-}"
UI_GOOGLE_SHEETS_WORKSHEET="${UI_GOOGLE_SHEETS_WORKSHEET:-}"
UI_GOOGLE_SHEETS_STRICT_SCHEMA="${UI_GOOGLE_SHEETS_STRICT_SCHEMA:-}"
UI_GOOGLE_SHEETS_PROTECT_HEADER="${UI_GOOGLE_SHEETS_PROTECT_HEADER:-}"
UI_GOOGLE_SHEETS_PROTECT_WARNING_ONLY="${UI_GOOGLE_SHEETS_PROTECT_WARNING_ONLY:-}"
UI_GOOGLE_SHEETS_PROTECTED_EDITOR_EMAILS="${UI_GOOGLE_SHEETS_PROTECTED_EDITOR_EMAILS:-}"
UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON_B64="${UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON_B64:-}"

echo "Using Project: $PROJECT_ID"
gcloud config set project "$PROJECT_ID"

# 1. Enable APIs
echo "Enabling APIs..."
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  cloudscheduler.googleapis.com \
  storage.googleapis.com

# 2. Create Artifact Registry
echo "Ensuring Artifact Registry exists..."
if ! gcloud artifacts repositories describe "$REPO" --location="$REGION" &>/dev/null; then
    gcloud artifacts repositories create "$REPO" \
      --repository-format=docker \
      --location="$REGION" \
      --description="GridScope container images"
fi

# 3. Create Buckets
echo "Ensuring GCS buckets exist..."
for BUCKET in "$DATA_BUCKET" "$SOURCES_BUCKET" "$OUTPUTS_BUCKET"; do
    if ! gcloud storage buckets describe "gs://$BUCKET" &>/dev/null; then
        gcloud storage buckets create "gs://$BUCKET" --location="$REGION"
    fi
done

# 4. Create Service Account and IAM
echo "Ensuring Service Account and IAM permissions..."
if ! gcloud iam service-accounts describe "$RUNTIME_SA" &>/dev/null; then
    gcloud iam service-accounts create gridscope-runtime --display-name="GridScope Runtime"
    sleep 5
fi

gcloud storage buckets add-iam-policy-binding "gs://$DATA_BUCKET" \
  --member="serviceAccount:$RUNTIME_SA" --role="roles/storage.objectViewer" --quiet
gcloud storage buckets add-iam-policy-binding "gs://$SOURCES_BUCKET" \
  --member="serviceAccount:$RUNTIME_SA" --role="roles/storage.objectViewer" --quiet
gcloud storage buckets add-iam-policy-binding "gs://$OUTPUTS_BUCKET" \
  --member="serviceAccount:$RUNTIME_SA" --role="roles/storage.objectAdmin" --quiet

# 5. Sync Data
echo "Uploading local data to GCS..."
if [ -d "real_data" ]; then
  gcloud storage rsync -r real_data/ "gs://$DATA_BUCKET/"
else
  echo "Warning: real_data/ not found; skipping."
fi

if [ -d "data_sources" ]; then
  gcloud storage rsync -r data_sources/ "gs://$SOURCES_BUCKET/"
else
  echo "Warning: data_sources/ not found; skipping."
fi

if [ -d "real_outputs" ]; then
  gcloud storage rsync -r real_outputs/ "gs://$OUTPUTS_BUCKET/"
else
  echo "Warning: real_outputs/ not found; skipping."
fi

# 6. Build and Push
DEPLOY_TAG="$(date +%Y%m%d-%H%M%S)"
IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPO/gridscope:$DEPLOY_TAG"
echo "Building container with Cloud Build: $IMAGE"
gcloud builds submit --tag "$IMAGE"

UI_ENV_VARS="APP_MODE=ui,CONFIG_PATH=/app/config.real.tx.yaml,LOG_LEVEL=INFO,UI_PORT=8501"
if [ -n "$UI_MOLTBOT_API_URL" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_MOLTBOT_API_URL=${UI_MOLTBOT_API_URL}"
else
  echo "Warning: UI_MOLTBOT_API_URL is not set. MoltBot trigger defaults may point to localhost."
fi
if [ -n "$UI_MOLTBOT_SHARED_SECRET" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_MOLTBOT_SHARED_SECRET=${UI_MOLTBOT_SHARED_SECRET}"
else
  echo "Warning: UI_MOLTBOT_SHARED_SECRET is not set."
fi
if [ -n "$UI_OUTBOUND_SENDER_NAME" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_OUTBOUND_SENDER_NAME=${UI_OUTBOUND_SENDER_NAME}"
fi
if [ -n "$UI_OUTBOUND_SENDER_EMAIL" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_OUTBOUND_SENDER_EMAIL=${UI_OUTBOUND_SENDER_EMAIL}"
fi
if [ -n "$UI_GMAIL_DEFAULT_MAILBOX" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_GMAIL_DEFAULT_MAILBOX=${UI_GMAIL_DEFAULT_MAILBOX}"
fi
if [ -n "$UI_GMAIL_SERVICE_ACCOUNT_JSON_B64" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_GMAIL_SERVICE_ACCOUNT_JSON_B64=${UI_GMAIL_SERVICE_ACCOUNT_JSON_B64}"
else
  echo "Warning: UI_GMAIL_SERVICE_ACCOUNT_JSON_B64 is not set. Direct Gmail API draft creation will be disabled."
fi
if [ -n "$UI_GOOGLE_SHEETS_SPREADSHEET_ID" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_GOOGLE_SHEETS_SPREADSHEET_ID=${UI_GOOGLE_SHEETS_SPREADSHEET_ID}"
else
  echo "Warning: UI_GOOGLE_SHEETS_SPREADSHEET_ID is not set. Drawer Google Sheets persistence will be disabled."
fi
if [ -n "$UI_GOOGLE_SHEETS_WORKSHEET" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_GOOGLE_SHEETS_WORKSHEET=${UI_GOOGLE_SHEETS_WORKSHEET}"
fi
if [ -n "$UI_GOOGLE_SHEETS_STRICT_SCHEMA" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_GOOGLE_SHEETS_STRICT_SCHEMA=${UI_GOOGLE_SHEETS_STRICT_SCHEMA}"
fi
if [ -n "$UI_GOOGLE_SHEETS_PROTECT_HEADER" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_GOOGLE_SHEETS_PROTECT_HEADER=${UI_GOOGLE_SHEETS_PROTECT_HEADER}"
fi
if [ -n "$UI_GOOGLE_SHEETS_PROTECT_WARNING_ONLY" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_GOOGLE_SHEETS_PROTECT_WARNING_ONLY=${UI_GOOGLE_SHEETS_PROTECT_WARNING_ONLY}"
fi
if [ -n "$UI_GOOGLE_SHEETS_PROTECTED_EDITOR_EMAILS" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_GOOGLE_SHEETS_PROTECTED_EDITOR_EMAILS=${UI_GOOGLE_SHEETS_PROTECTED_EDITOR_EMAILS}"
fi
if [ -n "$UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON_B64" ]; then
  UI_ENV_VARS="${UI_ENV_VARS},UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON_B64=${UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON_B64}"
else
  echo "Warning: UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON_B64 is not set. Drawer Google Sheets persistence will be disabled."
fi

# 7. Deploy to Cloud Run
echo "Deploying GridScope UI..."
gcloud run deploy gridscope-ui \
  --image "$IMAGE" \
  --region "$REGION" \
  --no-allow-unauthenticated \
  --service-account "$RUNTIME_SA" \
  --min-instances "$UI_MIN_INSTANCES" \
  --port 8501 \
  --set-env-vars "$UI_ENV_VARS" \
  --add-volume name=realdata,type=cloud-storage,bucket="$DATA_BUCKET",readonly=true \
  --add-volume name=sources,type=cloud-storage,bucket="$SOURCES_BUCKET",readonly=true \
  --add-volume name=outputs,type=cloud-storage,bucket="$OUTPUTS_BUCKET" \
  --add-volume-mount volume=realdata,mount-path=/app/real_data \
  --add-volume-mount volume=sources,mount-path=/app/data_sources \
  --add-volume-mount volume=outputs,mount-path=/app/real_outputs

# 8. Restrict access to domain
echo "Restricting access to domain: @$ALLOWED_DOMAIN"
gcloud run services add-iam-policy-binding gridscope-ui \
  --region "$REGION" \
  --member="domain:$ALLOWED_DOMAIN" \
  --role="roles/run.invoker"

echo "----------------------------------------------------"
echo "Deployment Complete!"
SERVICE_URL=$(gcloud run services describe gridscope-ui --region "$REGION" --format='value(status.url)')
echo "Access the app at: $SERVICE_URL"
echo "Image deployed: $IMAGE"
echo "Note: Only users with @$ALLOWED_DOMAIN emails can access after signing in."
echo "----------------------------------------------------"
