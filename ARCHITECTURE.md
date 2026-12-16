# Architecture

ChatRAG uses a Vue/TypeScript frontend, a Node/Koa API and a Python/FastAPI engine. PostgreSQL stores conversation data and pgvector embeddings. GCS stores files and generated assets.

```mermaid
flowchart TD
  UI[Firebase frontend] --> API[Cloud Run API and FastAPI]
  UI --> Controller[Wake and idle controller]
  API -->|Retrieval and metadata| SQL[PostgreSQL and pgvector]
  API -->|Files and manifests| GCS[GCS]
  API -->|Start execution| Indexer[Cloud Run indexing job]
  Indexer -->|Read files and save artifacts| GCS
  Indexer -->|Vectors and progress| SQL
  Controller -->|Start or stop| SQL
  Controller --> Tasks[Cloud Tasks]
  Tasks -->|Delayed idle callback| Controller
```

## Uploads and indexing

The API validates access, stores uploads in GCS and writes an indexing manifest. It starts `chatrag-index-on-demand` with `INDEX_JOB_MANIFEST`. The Python job extracts content, creates embeddings, writes PostgreSQL vectors and progress events, then exits. The backend relays `indexing_events` to browsers through SSE. Adding files uses the same path and preserves the existing collection.

Local development uses inline indexing. CPU slots are released only when the process acquired them.

## Answers and generated content

The resident FastAPI server embeds questions, retrieves relevant PostgreSQL chunks, assembles the prompt and invokes the model. Answers retain citations, conversation history and saved chapter context. PDF rendering and image preparation support generated illustrations and references.

## Wake and idle

Firebase serves the UI while the backend sleeps. The frontend calls `POST /api/wake`; the Node-only lifecycle controller starts Cloud SQL and checks backend readiness. Delayed Cloud Tasks callbacks stop the database after inactivity, accounting for active indexing executions and activity leases.

## Persistent data

- `conversations`, `uploaded_files` and `conversation_messages` store conversation metadata and history.
- `rag_vectors` stores text, embeddings and chunk metadata per collection.
- `pdf_pages` stores extracted pages and chapter information.
- `indexing_events` persists indexing progress for replay after reconnects.
- Access-token and access-request tables control conversation permissions.

See [production deployment](infra/cloudrun/README.md) and [runtime images](docs/architecture/runtime-profiles.md).
