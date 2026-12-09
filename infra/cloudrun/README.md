# ChatRAG production on Google Cloud

## Current architecture

The production project is `chatbotqa-app` in `europe-west1`.

| Component | Purpose | Idle behaviour |
| --- | --- | --- |
| Firebase Hosting | Static HTML, JavaScript, CSS, custom domain and HTTPS | Serves the UI while the backend sleeps |
| Cloud Run `chatrag` | Application API | Minimum instances 0 |
| Cloud Run `chatrag-lifecycle` | HTTP wake endpoint and authenticated idle callback | Minimum instances 0, request-based CPU |
| Cloud SQL `chatrag-db-instance` | PostgreSQL and pgvector | Activation policy `NEVER` after inactivity |
| Cloud Run Job `chatrag-index-on-demand` | Document indexing | Executes on demand, no idle worker |
| Cloud Tasks queue `chatrag-idle` | Delayed idle callbacks | Tasks are created after wake, no permanent polling |
| Cloud Storage | Uploaded files and lifecycle state | Retained storage is billed |

The former HTTPS load balancer and its reserved public IP were removed. The old `chatrag-cloudsql-idle` Scheduler job is paused. The legacy worker pool and upload service are disabled; they are not required for the current upload and indexing path.

## Wake and sleep

The frontend immediately renders from Firebase and calls `POST /api/wake`. Firebase routes this endpoint to the lifecycle service. The controller starts Cloud SQL if necessary and checks the backend readiness endpoint. Cloud Run starts when requested. The frontend sends one accepted wake request, then polls the backend's read-only readiness endpoint. It displays initialization progress and waits before database-dependent operations. A fully stopped Cloud SQL instance can take several minutes to start.

Wake requests also schedule a deduplicated Cloud Tasks callback. The callback checks the last explicit activity signal and active inline-indexing leases. If work is ongoing, it schedules a later check. Active or recently completed indexing executions prevent shutdown. Pointer, keyboard and scroll activity is coalesced into separate, non-blocking signals at most once per minute. An idle page sends no recurring activity heartbeat. Ordinary API endpoints do not read or write Cloud Storage activity state. After at least 30 minutes of recorded inactivity, the controller requests SQL activation policy `NEVER`. The task chain ends when SQL is stopped or stopping. There is no minute-by-minute wake polling in Cloud Scheduler.

Lifecycle state uses generation-conditional writes in `lifecycle/activity.json` in the existing application bucket. Idle callbacks require the configured bearer token. CORS controls browser access; it does not authenticate callers.

Relevant source files are `backend/src/lifecycle.ts`, `frontend/src/backendLifecycle.ts`, and `firebase.json`.

## Costs and verification

Scale-to-zero does not mean a zero bill. Stopped Cloud SQL retains its disk and backups. Cloud Storage, image storage, Firebase traffic, task operations and actual execution can also incur charges. Use Cloud Billing for actual charges rather than the old flat monthly estimate.

Inspect SQL without opening the application or waking it:

```bash
gcloud sql instances describe chatrag-db-instance \
  --project=chatbotqa-app \
  --format='yaml(state,settings.activationPolicy)'

gcloud run services describe chatrag \
  --project=chatbotqa-app --region=europe-west1 \
  --format='yaml(spec.template.metadata.annotations,status.latestReadyRevisionName)'

gcloud tasks queues describe chatrag-idle \
  --project=chatbotqa-app --location=europe-west1
```

A fully stopped database reports `state: STOPPED` and `activationPolicy: NEVER`. Check indexing job executions before deliberately stopping a database that is in use.

## Deployment

`infra/cloudrun/deploy-gcp.sh` is the general provisioning and deployment script. Review its settings before using it on the existing production project. Historical options can provision a load balancer, worker pool or upload function and are not a description of the current production setup. Firebase Hosting configuration and the lifecycle service must be preserved during deployment. A backend image deployment does not automatically update the separately deployed lifecycle controller.

## Conversation sharing

Private shares use `/c/<id>` and expose only the document introduction; a visitor prompt creates a separate thread. Public shares use `/c/<id>?t=<owner-token>`. The frontend sends link credentials as `x-conversation-share-token`, never stores them in the owner token table, and the backend grants the `participant` role only while `is_public` is true. Participants can read history and generate messages in the original conversation. Missing or invalid link credentials retain the private visitor/branch flow. Owner credentials in `x-conversation-token` retain existing owner access.

The share link deliberately contains the same secret as the owner credential. The separate header limits normal browser behavior, but cannot prevent a recipient from manually replaying that secret as an owner header. Use a distinct share secret if independent owner authorization or revocation is required.
