# [ChatRAG](https://chatrag.app)

Upload documents and images, ask questions, generate content and share conversations.

Vue/TypeScript frontend, Node/Koa API and Python/FastAPI engine. PostgreSQL with pgvector stores conversations and embeddings.

## Local development

Requires Node.js 22+, Python 3.11+ and Docker. Set `OPENAI_API_KEY` and `DATABASE_URL` in `backend/.env` and `python/.env`. The local database URL is `postgresql://chatrag:chatrag@localhost:5432/chatrag`.

```bash
docker compose up -d postgres
docker exec -i chatrag-postgres psql -U chatrag -d chatrag < backend/sql/schema.sql
docker exec -i chatrag-postgres psql -U chatrag -d chatrag < backend/sql/018-rag-vectors.sql
npm --prefix backend ci
npm --prefix frontend ci
python3.11 -m venv python/.venv
python/.venv/bin/python -m pip install -r python/requirements.txt
```

Run each service in a separate terminal.

```bash
python/.venv/bin/uvicorn server:app --app-dir python/src --env-file python/.env --port 8321 --reload
npm --prefix backend run dev
npm --prefix frontend run dev
```

Open `http://localhost:5173`. The backend listens on port 3000.

## Production

Firebase Hosting serves the frontend. Cloud Run hosts the API and wake/idle controller. An on-demand Cloud Run Job indexes files into Cloud SQL PostgreSQL. GCS stores uploaded files and generated assets.

Production images live in `europe-west1-docker.pkg.dev/chatbotqa-app/chatrag`: `chatrag-api`, `chatrag-indexer`, and the small `chatrag-lifecycle` wake/idle controller. After a successful deployment, cleanup retains one deployed release per image. Temporary build candidates may coexist until deployment finishes; unused candidates expire after one day.

The ChatGPT task **Chatrag wybudzenie Lalka** requests `POST https://chatrag.app/api/wake` daily at **17:50 Europe/Warsaw**. Normal inactivity-based shutdown remains enabled.

- [Architecture](ARCHITECTURE.md)
- [Google Cloud deployment](infra/cloudrun/README.md)
- [Runtime images and validation](docs/architecture/runtime-profiles.md)
- [Python development and tests](python/README.md)
