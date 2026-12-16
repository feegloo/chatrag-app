# API-only production image. Firebase Hosting serves the frontend.
FROM node:22-slim AS backend-build
WORKDIR /app/backend
COPY backend/package.json backend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY backend/ ./
RUN npm run build && npm prune --omit=dev --no-audit --no-fund && npm cache clean --force

FROM node:22-slim AS lifecycle
WORKDIR /app/backend
COPY --from=backend-build /app/backend/node_modules ./node_modules
COPY --from=backend-build /app/backend/dist ./dist
COPY backend/package.json ./package.json
ENV NODE_ENV=production PORT=8080
CMD ["node", "dist/lifecycle-controller.js"]

FROM node:22-slim AS api
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV TIKTOKEN_CACHE_DIR=/app/tiktoken-cache
COPY python/requirements-api.txt /app/python/requirements-api.txt
RUN python3 -m venv /app/python/.venv \
    && /app/python/.venv/bin/python -m pip install --no-cache-dir -r /app/python/requirements-api.txt \
    && /app/python/.venv/bin/python -m pip check \
    && /app/python/.venv/bin/python -m pip uninstall --yes pip setuptools
RUN /app/python/.venv/bin/python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
COPY python/src /app/python/src
COPY --from=backend-build /app/backend/node_modules /app/backend/node_modules
COPY --from=backend-build /app/backend/dist /app/backend/dist
COPY backend/package.json /app/backend/package.json
COPY backend/sql /app/backend/sql
COPY backend/entrypoint.sh /app/backend/entrypoint.sh
RUN chmod +x /app/backend/entrypoint.sh && mkdir -p /app/storage /app/logs
ENV NODE_ENV=production PORT=8080 CHATRAG_RUNTIME_ROLE=api VECTOR_BACKEND=postgres WORKER_MODE=cloud_run \
    PYTHON_BIN=/app/python/.venv/bin/python3 PYTHON_PROJECT_ROOT=/app/python \
    PYTHON_SERVER_URL=http://localhost:8321 STORAGE_ROOT=/app/storage LOGS_ROOT=/app/logs \
    OTEL_ENABLED=false OTEL_SDK_DISABLED=true ANONYMIZED_TELEMETRY=False
EXPOSE 8080
WORKDIR /app/backend
CMD ["./entrypoint.sh"]
