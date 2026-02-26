#!/bin/bash
PROJECT_ID="gridscope-1771989723"
IMAGE="us-central1-docker.pkg.dev/$PROJECT_ID/gridscope/gridscope:latest"
echo "Starting build for $IMAGE..."
gcloud builds submit --tag "$IMAGE" --project "$PROJECT_ID" --quiet
