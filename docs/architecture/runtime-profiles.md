# Production runtime profiles

The production API and document indexer use separate container images. PostgreSQL with pgvector remains the persistent vector store; this change does not migrate or rewrite existing indexes.

## API

`Dockerfile` installs `python/requirements-api.txt` and the production Node backend. Firebase Hosting serves the frontend. The image contains no embedded Chroma/ONNX stack, pandas, Office importers, development dependencies or test fixtures. PDF rendering remains available for book covers and image references. URL submissions retain their existing character chunker. The API image omits pip, setuptools and OTLP exporters. OpenTelemetry API calls use the disabled production provider, while Sentry tracing remains available.

The resident Python process loads the answer, retrieval and generation paths. It does not import the document indexing pipeline during startup. Translation uses the same v2 REST endpoints and Google application credentials without the unused v3/gRPC translation SDK. Pub/Sub dependencies are removed from both runtimes.

`CHATRAG_RUNTIME_ROLE=api` disables inline `/index` and `/index-stream` calls. Initial uploads, additional files and retries use the on-demand job. Local development retains inline indexing, using the same PostgreSQL/pgvector backend. Chroma is retired; existing SQL vectors and their embedding models remain unchanged.

## Indexer

`Dockerfile --target lifecycle` builds the Node-only wake/idle controller without Python. Production uses the on-demand indexing job. The former Pub/Sub worker pool is retired.

`python/Dockerfile.indexer` builds a Python-only image with `requirements-indexer.txt`. It has no Node server or frontend assets. It downloads files from GCS, processes the documents, writes vectors and metadata to PostgreSQL, persists indexing artifacts, reports progress, then exits. The existing job manifest, lifecycle and retry mechanisms are retained.

`infra/cloudrun/deploy-gcp.sh` provisions the split API and indexer for manual setup; local development runs the services directly.

## Memory and validation

The API uses 1 CPU and 768 MiB; the index job uses 1 CPU and 2 GiB with a 30-minute limit. CPU allocation/billing behavior is preserved because the application has background tasks.

An offline container test also passed at 512 MiB, reaching approximately 427 MiB of cgroup memory with two long-context answer preparations, image-reference preprocessing and a 32 MiB simulated upload buffer. Production uses 768 MiB to leave headroom for live SDK traffic, monitoring and caches.

Validation includes the Python suite, backend suite, a minimal-image test blocking Chroma and document-importer imports, real PDF cover conversion, saved chapter-context expansion, URL chunking, and 500-page native/scanned PDF preprocessing in the isolated image. External OCR/model responses in resource tests are mocked; those tests do not represent full paid OCR indexing.

The scoped deployment workflow checks the exact candidate revision and health before switching traffic. On failure it restores the prior traffic revision and indexing job configuration. Registry protection runs in a separate concurrency group so metadata maintenance cannot cancel a queued application deployment.

## Registry and dependency retention

All three production images use `europe-west1-docker.pkg.dev/chatbotqa-app/chatrag`, colocated with Cloud Run and Cloud SQL. The controller remains a separate Node-only image because it must wake the SQL database while the API is sleeping. Its dependency closure is pruned separately from the API.

After a successful deployment, registry cleanup inventories service templates, active/tagged revisions, jobs and running executions across regions. It retains the deployed release of each package and any child manifests. It refuses pruning if multiple releases are live, and removes legacy repositories only when no live resource references them. Background policies retain `deployed-current` and expire unused build candidates after 24 hours.

Cleanup also waits while another image build/deploy is queued or running. Superseded image builds share their own cancellation group; production deployments and registry maintenance use separate queues.

CI needs Artifact Registry Repository Administrator only on the regional `chatrag` repository to delete unused versions. Repository policy configuration and one-time legacy-repository removal use the project owner's session, not a project-wide administrator role for CI. The optional CLI setup flags are `--apply --configure-policies --remove-legacy`; regular deployments use only `--apply`.

| Dependency | Production decision |
| --- | --- |
| Google Translation SDK (Node) | Replaced with the same v2 REST endpoints and Google ADC authentication; unused v3/gRPC client removed. |
| Node standalone OTLP collector SDKs | Local development dependencies, dynamically loaded only when enabled. Optional collector peers are omitted from production; Sentry's actual runtime instrumentation remains an explicit dependency. |
| Direct koa-static and uuid dependencies | Removed: koa-static was unused; application UUIDv4 uses Node's built-in `crypto.randomUUID`. SDKs retain their own required transitive dependencies. |
| Sentry, Koa, PostgreSQL and GCS clients | Retained for error reporting, API routing, vectors/history and stored assets. |
| pandas (Python) | Removed; XLSX uses streaming openpyxl, legacy XLS uses xlrd. |
| NumPy and Chonkie | Retained: NumPy is a declared base dependency of the actual chunking library. |
| PyMuPDF and Pillow | Retained for PDF covers, chapter/page extraction and image-reference preprocessing. |
| Google Vision and its gRPC/auth dependencies | Retained for reverse-image metadata enrichment exposed by the API. |
| LangChain OpenAI/Core and LangSmith | Retained as the active model integration and its declared dependencies; unused LangChain/community meta-packages removed from local requirements. |
| Python installer and bytecode caches | pip/setuptools removed from virtual environments after dependency validation; installs omit compiled bytecode. |

Image checks print per-package Node/Python sizes and enforce absence of development tools and removed packages. Image-size and preprocessing benchmarks run before publication. `backend/package-lock.json` is regenerated against the declared dependency ranges, with router 15.7.2 or newer for its middleware fixes; major upgrades are not assumed to reduce size.

Message state uses `disabled` throughout SQL, API, events and UI. Migration `021-message-disabled.sql` preserves old flags while renaming the legacy column. Disabled turns remain visible to the user but are excluded from model context; enabling restores the same response/prompt pair. `/m/` links remain available.

## Verified image audit: 2026-12-19

Validated build `91fc96eb6df6291cbc849ad0988415a47599d164`, compared with the previous deployed build `cb7917fcfc58d16860cce55200e60c0e2aa300b3`. Sizes below are Docker's reported image sizes, using decimal MB.

| Image | Before | After |
| --- | ---: | ---: |
| chatrag-api | 231.3 MB | 206.4 MB |
| chatrag-indexer | 186.9 MB | 140.2 MB |
| chatrag-lifecycle | 100.0 MB | 82.7 MB |
| Total before shared-layer deduplication | 518.3 MB | 429.4 MB |

The API installs 185 Node packages (86.4 MB of package files) and 69 Python distributions (270.6 MB). The controller installs 125 Node packages (11.6 MB). The indexer installs 80 Python distributions (284.0 MB). Installed-file sizes differ from registry storage, which shares image layers. The [build audit](https://github.com/feegloo/chatrag-app/actions/runs/50483401063) records the full per-package inventory and enabled-Sentry, resource and 500-page PDF checks.

Artifact Registry storage has the same price in regional and multi-regional repositories. The first 0.5 GiB is free across the billing account, then storage is approximately USD 0.10/GiB-month. Same-region transfers to Cloud Run are free. Other projects share that free allowance; see [Google's pricing](https://cloud.google.com/artifact-registry/pricing).
