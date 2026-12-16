# [chatrag.app](https://chatrag.app)

Hybrid RAG app: upload files, chat with them, share links.

- **Frontend** — Vue 3 + TypeScript
- **Backend** — Node.js + Koa + TypeScript
- **Python engine** — FastAPI server + LangChain (indexing & answering)
- **Vector store** - PostgreSQL/pgvector
- **Metadata DB** — PostgreSQL

See [ARCHITECTURE.md](ARCHITECTURE.md) for flow diagrams.

## Supported file types

- PDF
- TXT / MD / CSV / JSON / HTML / XML
- DOCX
- XLS / XLSX
- Images (JPEG, PNG, WebP — with EXIF extraction and optional OCR)

## Quick start

### 1. Install dependencies

#### Frontend
```bash
cd frontend
npm install
```

#### Backend
```bash
cd backend
npm install
```

#### Python
```bash
cd python
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Start infrastructure locally

If you have Docker:
```bash
docker compose up -d
```

This starts PostgreSQL with pgvector, plus the development tracing and Pub/Sub services.

If you do not have Docker:
- run PostgreSQL with the pgvector extension yourself
- configure `DATABASE_URL` for both Node and Python
- apply `backend/sql/018-rag-vectors.sql` after the main schema

### 3. Configure environment

Copy the examples:
```bash
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env
cp python/.env.example python/.env
```

### 4. Run database schema

Run the SQL schema from the project root:

```bash
docker exec -i chatrag-postgres psql -U chatrag -d chatrag < backend/sql/schema.sql
```

### 5. Start services

#### Backend
```bash
cd backend
npm run dev
```

#### Frontend
```bash
cd frontend
npm run dev
```

#### Python
Python is called by the backend, so it does not need a long-running server for MVP.

## Testing the Pub/Sub worker locally

By default the backend runs indexing inline (`WORKER_MODE=inline`) — fine for casual dev, but it doesn't exercise the `chatrag-worker` code path that runs in production. To run the full publish → subscribe → index flow on your laptop, use the bundled GCP Pub/Sub emulator:

```bash
# 1. Start emulator + bootstrap topic/subscription (idempotent)
docker compose up -d pubsub-emulator pubsub-init

# 2. Worker (terminal A)
cd python && source .venv/bin/activate
export PUBSUB_EMULATOR_HOST=localhost:8085
export GCP_PROJECT_ID=chatrag-local
export PUBSUB_TOPIC=chatrag-indexing
export PUBSUB_SUBSCRIPTION=chatrag-indexing-sub
python worker_pubsub.py

# 3. Backend (terminal B) — same env + cloud_run mode
cd backend
export PUBSUB_EMULATOR_HOST=localhost:8085
export GCP_PROJECT_ID=chatrag-local
export PUBSUB_TOPIC=chatrag-indexing
export WORKER_MODE=cloud_run
npm run dev
```

Both `@google-cloud/pubsub` (Node) and `google-cloud-pubsub` (Python) auto-detect `PUBSUB_EMULATOR_HOST` — no GCP credentials needed and no code changes between local and prod. Progress events still flow back through the existing `indexing_events` → Postgres NOTIFY → SSE pipeline.

Verify the emulator is healthy:
```bash
curl -sS http://localhost:8085/v1/projects/chatrag-local/topics
curl -sS http://localhost:8085/v1/projects/chatrag-local/subscriptions
```

## Default URLs

- Frontend: `http://localhost:5173`
- Backend: `http://localhost:3000`
- PostgreSQL: `localhost:5432`

## Production deployment

### GCP
Recommended simple route:
- frontend build served by backend, or deploy frontend separately
- backend on **Cloud Run**
- PostgreSQL on **Cloud SQL**
- file storage on local persistent volume for MVP, later **Cloud Storage**
- pgvector in the existing Cloud SQL database; no separate vector service

Cloud Run supports mapping a custom domain to a service after verifying the domain.

## Domain: chatrag.app

If you buy the domain on GoDaddy:
1. deploy the app first and get its target hostname / service endpoint
2. add DNS records in GoDaddy that point to the deployed app
3. for GCP Cloud Run, verify the domain and add the mapping records Google gives you.

## Root URL behavior

- `https://chatrag.app/` shows a blank upload page
- once files are uploaded, the app redirects the user to:
  - `https://chatrag.app/c/<conversationId>`

That URL is shareable and reopens the same uploaded knowledge base.

## Production debugging

```
# App errors (Cloud Run)
gcloud logging read 'severity>="ERROR"' --project=chatbotqa-app --limit=2000 --freshness=1h --format='value(timestamp, severity, textPayload)'

# PostgreSQL logs (Cloud SQL)
gcloud logging read 'resource.type="cloudsql_database" AND resource.labels.database_id="chatbotqa-app:chatrag-db-instance" AND log_name="projects/chatbotqa-app/logs/cloudsql.googleapis.com%2Fpostgres.log"' --project=chatbotqa-app --limit=50 --freshness=1h --format='value(timestamp, severity, textPayload)'
```

## Python debugging entry points

The backend calls the Python FastAPI server (`src/server.py`) over HTTP. For local debugging:

```bash
# Index a file directly
python3.11 python/src/index_documents.py \
  --conversation-id <id> \
  --collection-name <collection> \
  --file /absolute/path/file.pdf

# Ask a question directly
python3.11 python/src/answer_question.py \
  --conversation-id <id> \
  --collection-name <collection> \
  --question "What is this document about?"
```

## Remote SQL access

Install the Cloud SQL proxy:

```
gcloud components install cloud-sql-proxy
```

Option 1: Interactive psql session (simplest)

```
gcloud sql connect chatrag-db-instance --user=chatrag --database=chatrag --project=chatbotqa-app
```

Option 2: One-liner with query piped in:

```
echo "SELECT * FROM conversation_messages ORDER BY created_at DESC LIMIT 20;" | \
  gcloud sql connect chatrag-db-instance --user=chatrag --database=chatrag --project=chatbotqa-app
```

Option 3: Load credentials from .env.gcp automatically

```
source infra/cloudrun/.env.gcp && \
  PGPASSWORD="$DB_PASSWORD" gcloud sql connect chatrag-db-instance \
    --user=chatrag --database=chatrag --project="$GCP_PROJECT_ID"
```

Or for a non-interactive query:

```
source infra/cloudrun/.env.gcp && \
  echo "SELECT * FROM conversation_messages ORDER BY created_at DESC LIMIT 20;" | \
  PGPASSWORD="$DB_PASSWORD" gcloud sql connect chatrag-db-instance \
    --user=chatrag --database=chatrag --project="$GCP_PROJECT_ID"
```

## Shareable multi-conversation links

You can generate a single URL that gives any recipient instant access to a set of conversations (they appear in the left sidebar automatically).

### 1. Prepare a tokens JSON file

Create a file (e.g. `my-tokens.json`) with the viewer tokens for the conversations you want to share:

```json
[
  { "conversationId": "abc123XYZ789", "token": "tok_viewer_abc..." },
  { "conversationId": "def456UVW012", "token": "tok_viewer_def..." }
]
```

You can find each conversation's **viewer token** in the PostgreSQL `conversation_access_tokens` table (`role = 'viewer'`), or from the chatrag.app debug panel.

### 2. Generate the shareable link

```bash
node scripts/generate-conversations-link.mjs my-tokens.json
# → https://chatrag.app?conversations=<base64url-encoded-tokens>
```

Custom base URL (e.g. for staging):

```bash
node scripts/generate-conversations-link.mjs my-tokens.json https://staging.chatrag.app
```

### 3. Share the link

Send the generated URL to any user. When they open it:

1. The frontend decodes the `conversations=` query parameter.
2. Each `{conversationId, token}` pair is saved into their local IndexedDB.
3. The conversations appear in their left sidebar immediately.
4. The `?conversations=` param is removed from the URL so it doesn't persist in the address bar.

