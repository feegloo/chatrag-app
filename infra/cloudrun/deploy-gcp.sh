#!/usr/bin/env bash
#
# deploy-gcp.sh — Deploy ChatRAG to Google Cloud Run (macOS)
#
# Usage:
#   chmod +x infra/cloudrun/deploy-gcp.sh
#   ./infra/cloudrun/deploy-gcp.sh
#
set -euo pipefail

# ── Load .env.gcp if present ─────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${SCRIPT_DIR}/.env.gcp"
if [[ -f "$ENV_FILE" ]]; then
  set -a
  source "$ENV_FILE"
  set +a
fi

# ── Configuration (edit these) ───────────────────────────────────────────────
PROJECT_ID="${GCP_PROJECT_ID:-}"
REGION="europe-west1"
SERVICE_NAME="chatrag"
IMAGE="europe-west1-docker.pkg.dev/${PROJECT_ID}/chatrag/chatrag-api"
INDEX_IMAGE="europe-west1-docker.pkg.dev/${PROJECT_ID}/chatrag/chatrag-indexer"
APP_DOCKERFILE="Dockerfile"
RUNTIME_ROLE="api"
ON_DEMAND_INDEXING=true
# Keep the API modest; large PDF work runs in its separate on-demand job.
SERVICE_CPU="${SERVICE_CPU:-1}"
if [[ "$RUNTIME_ROLE" == "api" ]]; then
  SERVICE_MEMORY="${SERVICE_MEMORY:-768Mi}"
else
  SERVICE_MEMORY="${SERVICE_MEMORY:-1Gi}"
fi
INDEX_CPU="${INDEX_CPU:-1}"
INDEX_MEMORY="${INDEX_MEMORY:-2Gi}"

DB_INSTANCE_NAME="chatrag-db-instance"
DB_PASSWORD="${DB_PASSWORD:-$(openssl rand -base64 16)}"
DB_USER="chatrag"
DB_NAME="chatrag"

GCS_BUCKET="${GCS_BUCKET:-chatrag-storage-${PROJECT_ID}}"
OPENAI_API_KEY="${OPENAI_API_KEY:-}"
REPLICATE_API_TOKEN="${REPLICATE_API_TOKEN:-}"
STRIPE_SECRET_KEY="${STRIPE_SECRET_KEY:-}"
USER_WIKI_ENABLED="${USER_WIKI_ENABLED:-false}"


# ── Colors ───────────────────────────────────────────────────────────────────
GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
info()  { echo -e "${GREEN}[✓]${NC} $*"; }
warn()  { echo -e "${YELLOW}[!]${NC} $*"; }
error() { echo -e "${RED}[✗]${NC} $*"; exit 1; }

# ── Init env ─────────────────────────────────────────────────────────────────
# In CI the vars are injected as environment variables; the file is only needed locally.
if [[ -f "infra/cloudrun/.env.gcp" ]]; then
  set -a
  source infra/cloudrun/.env.gcp
  set +a
fi

# ── Pre-flight checks ───────────────────────────────────────────────────────
[[ -z "$PROJECT_ID" ]] && error "Set GCP_PROJECT_ID env var first:\n  export GCP_PROJECT_ID=my-project-id"
[[ -z "$OPENAI_API_KEY" ]] && error "Set OPENAI_API_KEY env var"
[[ -z "$REPLICATE_API_TOKEN" ]] && warn "REPLICATE_API_TOKEN not set — /generate-video and /generate-music will fail at runtime"

# ── Step 1: Install prerequisites ────────────────────────────────────────────
info "Step 1/8: Checking prerequisites..."

# In CI (GitHub Actions) all tools are pre-installed; skip macOS/brew setup.
if [[ -z "${CI:-}" ]]; then
  if ! command -v brew &>/dev/null; then
    warn "Installing Homebrew..."
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  fi

  if ! command -v gcloud &>/dev/null; then
    warn "Installing Google Cloud SDK..."
    brew install --cask google-cloud-sdk
  fi

  if ! command -v docker &>/dev/null; then
    warn "Installing Docker..."
    brew install --cask docker
    echo "Please start Docker Desktop, then re-run this script."
    exit 1
  fi


fi

# ── Step 2: Authenticate & set project ───────────────────────────────────────
info "Step 2/8: Authenticating with GCP..."
if ! gcloud auth print-access-token &>/dev/null; then
  gcloud auth login --quiet 2>/dev/null || true
fi
gcloud config set project "$PROJECT_ID"
# In CI all APIs are already enabled; skip to avoid requiring serviceusage.serviceUsageAdmin.
if [[ -z "${CI:-}" ]]; then
  gcloud services enable \
    run.googleapis.com \
    artifactregistry.googleapis.com \
    sqladmin.googleapis.com \
    containerregistry.googleapis.com \
    cloudbuild.googleapis.com \
    servicenetworking.googleapis.com \
    compute.googleapis.com
fi

# ── Step 2b: Set up Private Service Connection ───────────────────────────────
# Skipped in CI — VPC peering is already configured in production.
if [[ -z "${CI:-}" ]]; then
  info "Step 2b/8: Setting up Private Service Connection..."
  if ! gcloud compute addresses describe google-managed-services-default --global &>/dev/null; then
    warn "  Creating private connection address..."
    gcloud compute addresses create google-managed-services-default \
      --global \
      --purpose=VPC_PEERING \
      --prefix-length=16 \
      --network=default
  fi

  if ! gcloud services vpc-peerings list --service=servicenetworking.googleapis.com 2>/dev/null | grep -q "servicenetworking-googleapis-com"; then
    warn "  Creating VPC peering connection..."
    gcloud services vpc-peerings connect \
      --service=servicenetworking.googleapis.com \
      --ranges=google-managed-services-default \
      --network=default
  fi
  info "  Private Service Connection ready"
else
  info "Step 2b/8: Skipped Private Service Connection setup (CI)"
fi

# ── Steps 3 & 4: Cloud SQL setup — skipped in CI (already provisioned) ───────
if [[ -z "${CI:-}" ]]; then
  info "Step 3/8: Creating Cloud SQL PostgreSQL instance..."
  if ! gcloud sql instances describe "$DB_INSTANCE_NAME" --project="$PROJECT_ID" &>/dev/null; then
    gcloud sql instances create "$DB_INSTANCE_NAME" \
      --database-version=POSTGRES_16 \
      --edition=ENTERPRISE \
      --tier=db-f1-micro \
      --region="$REGION" \
      --root-password="$DB_PASSWORD" \
      --storage-size=10GB \
      --storage-auto-increase \
      --no-assign-ip \
      --network=default
    info "  Created instance: $DB_INSTANCE_NAME"
    gcloud sql instances patch "$DB_INSTANCE_NAME" \
      --backup-start-time="03:00" \
      --retained-backups-count=1 \
      --quiet
    info "  Enabled automatic backups"
  else
    warn "  Instance $DB_INSTANCE_NAME already exists, skipping."
  fi

  if ! gcloud sql databases describe "$DB_NAME" --instance="$DB_INSTANCE_NAME" &>/dev/null; then
    gcloud sql databases create "$DB_NAME" --instance="$DB_INSTANCE_NAME"
    info "  Created database $DB_NAME"
  else
    warn "  Database $DB_NAME already exists, skipping."
  fi
  if ! gcloud sql users list --instance="$DB_INSTANCE_NAME" --format='value(name)' | grep -qx "$DB_USER"; then
    gcloud sql users create "$DB_USER" --instance="$DB_INSTANCE_NAME" --password="$DB_PASSWORD"
    info "  Created user $DB_USER"
  else
    warn "  User $DB_USER already exists, skipping."
  fi

  DB_CONNECTION_NAME=$(gcloud sql instances describe "$DB_INSTANCE_NAME" --format='value(connectionName)')
  info "  Connection name: $DB_CONNECTION_NAME"

  info "Step 4/8: Getting Cloud SQL instance details..."
  DB_PRIVATE_IP=$(gcloud sql instances describe "$DB_INSTANCE_NAME" \
    --format=json 2>/dev/null | jq -r '.ipAddresses[] | select(.type=="PRIVATE") | .ipAddress' | head -1)
  [[ -z "$DB_PRIVATE_IP" ]] && error "Could not get private IP."
  info "  Cloud SQL private IP: $DB_PRIVATE_IP"
else
  info "Step 3/8: Skipped Cloud SQL provisioning (CI)"
  info "Step 4/8: Skipped Cloud SQL IP lookup (CI) — DATABASE_URL injected via secret"
fi

# ── Step 5: Create GCS bucket for file storage ──────────────────────────────
if [[ -z "${CI:-}" ]]; then
  info "Step 5/9: Creating GCS bucket for file storage..."
  gcloud services enable storage.googleapis.com
  if ! gcloud storage buckets describe "gs://${GCS_BUCKET}" &>/dev/null; then
    gcloud storage buckets create "gs://${GCS_BUCKET}" --location="$REGION"
    info "  Created bucket: ${GCS_BUCKET}"
  else
    warn "  Bucket ${GCS_BUCKET} already exists, skipping."
  fi
  CORS_FILE="${SCRIPT_DIR}/gcs-cors.json"
  if [[ -f "$CORS_FILE" ]]; then
    gcloud storage buckets update "gs://${GCS_BUCKET}" --cors-file="$CORS_FILE"
    info "  Applied CORS config to bucket ${GCS_BUCKET}"
  else
    warn "  CORS config file not found at ${CORS_FILE}, skipping."
  fi
else
  info "Step 5/9: Skipped GCS bucket setup (CI)"
fi

# ── Step 6: Build Docker image ───────────────────────────────────────────────
info "Step 6/9: Building Docker image..."

gcloud auth configure-docker europe-west1-docker.pkg.dev --quiet

# In CI use buildx with GHA layer cache for fast rebuilds; locally use plain docker build.
if [[ -n "${CI:-}" ]]; then
  docker buildx build \
    --file "$APP_DOCKERFILE" \
    --cache-from type=gha \
    --cache-to   type=gha,mode=max \
    --load \
    -t "${IMAGE}:latest" .
else
  docker build \
    --file "$APP_DOCKERFILE" \
    -t "${IMAGE}:latest" .
fi

# ── Step 7: Push to GCR ─────────────────────────────────────────────────────
info "Step 7/9: Pushing image to Container Registry..."
docker push "${IMAGE}:latest"
if [[ "${ON_DEMAND_INDEXING:-false}" == "true" ]]; then
  docker build -f python/Dockerfile.indexer -t "${INDEX_IMAGE}:latest" python/
  docker push "${INDEX_IMAGE}:latest"
fi

# ── Step 8: Deploy to Cloud Run ──────────────────────────────────────────────
info "Step 8/9: Deploying to Cloud Run..."

# In CI, DATABASE_URL is injected as a secret; locally it's built from the private IP.
if [[ -z "${CI:-}" ]]; then
  DATABASE_URL="postgres://${DB_USER}:${DB_PASSWORD}@${DB_PRIVATE_IP}:5432/${DB_NAME}"
  warn "  DATABASE_URL: postgres://${DB_USER}:****@${DB_PRIVATE_IP}:5432/${DB_NAME}"
else
  [[ -z "${DATABASE_URL:-}" ]] && { echo "ERROR: DATABASE_URL secret not set in CI"; exit 1; }
  warn "  DATABASE_URL: injected from secret"
fi

# ── Step 8a: On-demand indexing ────────────────────────────────────────────
INDEXING_WORKER_MODE="inline"
VECTOR_MODE="postgres"
INDEXING_RUN_JOB=""
if [[ "${ON_DEMAND_INDEXING:-false}" == "true" ]]; then
  INDEXING_WORKER_MODE="cloud_run"
  VECTOR_MODE="postgres"
  INDEXING_RUN_JOB="projects/${PROJECT_ID}/locations/${REGION}/jobs/chatrag-index-on-demand"
  info "Step 8a/9: Deploying the on-demand indexing job"
  gcloud run jobs deploy chatrag-index-on-demand \
    --project "$PROJECT_ID" --region "$REGION" --image "${INDEX_IMAGE}:latest" \
    --network default --subnet default --vpc-egress private-ranges-only \
    --memory "$INDEX_MEMORY" --cpu "$INDEX_CPU" --max-retries 1 --task-timeout 30m \
    --command /app/python/.venv/bin/python --args /app/python/src/run_indexing_job.py \
    --set-env-vars "DATABASE_URL=${DATABASE_URL},OPENAI_API_KEY=${OPENAI_API_KEY},GCS_BUCKET=${GCS_BUCKET},STORAGE_PROVIDER=gcs,VECTOR_BACKEND=postgres,WORKER_MODE=cloud_run,OTEL_SDK_DISABLED=true,INDEX_JOB_MAX_RETRIES=1,JOB_TIMEOUT_SEC=1740,PDF_PAGE_WORKERS=1,PDF_IMAGE_WORKERS=2" \
    --quiet
fi

# --cpu-boost \
gcloud run deploy "$SERVICE_NAME" \
  --image "${IMAGE}:latest" \
  --region "$REGION" \
  --platform managed \
  --allow-unauthenticated \
  --network default \
  --subnet default \
  --vpc-egress private-ranges-only \
  --port 8080 \
  --memory "$SERVICE_MEMORY" \
  --cpu "$SERVICE_CPU" \
  --timeout=1800 \
  --min-instances 0 \
  --max-instances 1 \
  --startup-probe "httpGet.path=/health,httpGet.port=8080,initialDelaySeconds=10,periodSeconds=10,timeoutSeconds=5,failureThreshold=20" \
  --set-env-vars "\
NODE_ENV=production,\
CHATRAG_RUNTIME_ROLE=${RUNTIME_ROLE},\
DATABASE_URL=${DATABASE_URL},\
VECTOR_BACKEND=${VECTOR_MODE},\
OTEL_ENABLED=false,\
OTEL_SDK_DISABLED=true,\
OPENAI_API_KEY=${OPENAI_API_KEY},\
REPLICATE_API_TOKEN=${REPLICATE_API_TOKEN},\
STORAGE_PROVIDER=gcs,
GCS_BUCKET=${GCS_BUCKET},
PYTHON_BIN=/app/python/.venv/bin/python3,\
PYTHON_PROJECT_ROOT=/app/python,\
PYTHON_SERVER_URL=http://localhost:8321,\
DEBUG_USER=${DEBUG_USER:-chatrag},\
DEBUG_PASS=${DEBUG_PASS:-chatragadmin},\
STRIPE_SECRET_KEY=${STRIPE_SECRET_KEY},\
WORKER_MODE=${INDEXING_WORKER_MODE},\
INDEXING_RUN_JOB=${INDEXING_RUN_JOB},\
LIFECYCLE_BUCKET=${LIFECYCLE_BUCKET:-}"

# ── Step 9: Get URL ─────────────────────────────────────────────────────────
info "Step 9/10: Getting service URL..."
SERVICE_URL=$(gcloud run services describe "$SERVICE_NAME" --region "$REGION" --format='value(status.url)')

echo ""
echo "═══════════════════════════════════════════════════════════════"
echo -e "  ${GREEN}Deployed!${NC}  $SERVICE_URL"
echo "  Worker mode:    ${INDEXING_WORKER_MODE}"
echo "  Frontend:       Firebase Hosting"
echo "═══════════════════════════════════════════════════════════════"
