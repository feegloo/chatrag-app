# Production runtime profiles

The production API and document indexer use separate container images. PostgreSQL with pgvector remains the persistent vector store; this change does not migrate or rewrite existing indexes.

## API

`Dockerfile.api` installs `python/requirements-api.txt` and the production Node backend. Firebase Hosting serves the frontend. The image contains no embedded Chroma/ONNX stack, pandas, Office importers, development dependencies or test fixtures. PDF rendering remains available for book covers and image references. URL submissions retain their existing character chunker. The API image omits pip, setuptools and OTLP exporters. OpenTelemetry API calls use the disabled production provider, while Sentry tracing remains available.

The resident Python process loads the answer, retrieval and generation paths. It does not import the document indexing pipeline during startup. The Node process loads the legacy Pub/Sub client and caption translation client only when those features are used.

`CHATRAG_RUNTIME_ROLE=api` disables inline `/index` and `/index-stream` calls. Initial uploads, additional files and retries use the on-demand job. Local development retains inline indexing, using the same PostgreSQL/pgvector backend. Chroma is retired; existing SQL vectors and their embedding models remain unchanged.

## Indexer

`Dockerfile.api --target lifecycle` builds the Node-only wake/idle controller without Python. Production uses the on-demand indexing job. The former Pub/Sub worker pool is retired.

`python/Dockerfile.indexer` builds a Python-only image with `requirements-indexer.txt`. It has no Node server or frontend assets. It downloads files from GCS, processes the documents, writes vectors and metadata to PostgreSQL, persists indexing artifacts, reports progress, then exits. The existing job manifest, lifecycle and retry mechanisms are retained.

`infra/cloudrun/deploy-gcp.sh` selects these split images when `ON_DEMAND_INDEXING=true`; the full local image remains available otherwise.

## Memory and validation

The API uses 1 CPU and 768 MiB; the index job uses 1 CPU and 2 GiB with a 30-minute limit. CPU allocation/billing behavior is preserved because the application has background tasks.

An offline container test also passed at 512 MiB, reaching approximately 448 MiB of cgroup memory with two long-context answer preparations, image-reference preprocessing and a 32 MiB simulated upload buffer. Production uses 768 MiB to leave headroom for live SDK traffic, monitoring and caches.

Validation includes the Python suite, backend suite, a minimal-image test blocking Chroma and document-importer imports, real PDF cover conversion, saved chapter-context expansion, URL chunking, and 500-page native/scanned PDF preprocessing in the isolated image. External OCR/model responses in resource tests are mocked; those tests do not represent full paid OCR indexing.

The scoped deployment workflow checks the exact candidate revision and health before switching traffic. On failure it restores the prior traffic revision and indexing job configuration. Registry protection runs in a separate concurrency group so metadata maintenance cannot cancel a queued application deployment.
