#!/bin/bash
# deploy_gcp.sh - Deploy GridScope to Google Cloud Run

set -e

# --- Configuration ---
PROJECT_ID="gridscope-1771989723"
REGION="us-central1"
REPO="gridscope"
RUNTIME_SA="gridscope-runtime@$PROJECT_ID.iam.gserviceaccount.com"
ALLOWED_DOMAIN="lecrownproperties.com"

DATA_BUCKET="${PROJECT_ID}-gridscope-real-data"
SOURCES_BUCKET="${PROJECT_ID}-gridscope-data-sources"
OUTPUTS_BUCKET="${PROJECT_ID}-gridscope-real-outputs"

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
gcloud storage rsync -r real_data/ "gs://$DATA_BUCKET/"
gcloud storage rsync -r data_sources/ "gs://$SOURCES_BUCKET/"

# 6. Build and Push
echo "Building container with Cloud Build..."
IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPO/gridscope:latest"
gcloud builds submit --tag "$IMAGE"

# 7. Deploy to Cloud Run
echo "Deploying GridScope UI..."
gcloud run deploy gridscope-ui \
  --image "$IMAGE" \
  --region "$REGION" \
  --no-allow-unauthenticated \
  --service-account "$RUNTIME_SA" \
  --port 8501 \
  --set-env-vars APP_MODE=ui,CONFIG_PATH=/app/config.real.tx.yaml,LOG_LEVEL=INFO,UI_PORT=8501 \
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
echo "Note: Only users with @$ALLOWED_DOMAIN emails can access after signing in."
echo "----------------------------------------------------"
