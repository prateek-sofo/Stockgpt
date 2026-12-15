# Single-container deploy: build the UI, then serve UI + API with uvicorn.
FROM node:22-slim AS ui
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY --from=ui /app/frontend/dist frontend/dist
# Run as an unprivileged user that can write only the data and results folders.
RUN mkdir -p data/raw artifacts .cache && useradd -r -u 10001 -d /app stockgpt && chown -R stockgpt /app/data /app/artifacts /app/.cache
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app/backend
USER stockgpt
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=4).status==200 else 1)"
# Build artifacts on first boot if missing, then serve.
CMD ["sh", "-c", "[ -f ../artifacts/meta.json ] || python -m stockgpt.pipeline; exec uvicorn stockgpt.api:app --host 0.0.0.0 --port 8000 --no-server-header --limit-concurrency 200"]
