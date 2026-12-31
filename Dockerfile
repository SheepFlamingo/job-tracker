# Stage 1: Build React + Vite + Tailwind SPA
FROM node:22-alpine AS frontend-builder

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY frontend/ ./
RUN npm run build

# Stage 2: FastAPI Backend + Static SPA Fallback + Bundled Worker (for In-UI Scrape Trigger)
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/app/data \
    STATIC_DIR=/app/static

WORKDIR /app

COPY backend/requirements.txt ./backend/requirements.txt
COPY worker/requirements.txt ./worker/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt -r worker/requirements.txt

COPY backend/ ./backend/
COPY worker/ ./worker/
COPY --from=frontend-builder /frontend/dist /app/static

RUN mkdir -p /app/data/backups /app/data/resumes \
    && useradd -u 1000 -m -s /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /app

ENTRYPOINT ["python", "/app/backend/entrypoint.py"]

EXPOSE 8000

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
