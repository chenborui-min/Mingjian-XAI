FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MINGJIAN_ROOT=/app MINGJIAN_HOST=0.0.0.0 \
    MPLCONFIGDIR=/app/.cache/matplotlib MLFLOW_DISABLE_AGENT_HINT=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml alembic.ini requirements-linux-lock.txt ./
COPY backend/ ./backend/
RUN pip install --no-cache-dir 'torch==2.14.1+cpu' --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements-linux-lock.txt \
    && pip install --no-cache-dir --no-deps -e .
COPY scripts/ ./scripts/
COPY configs/ ./configs/
COPY --from=frontend /build/dist ./frontend/dist
RUN chmod -R go-w /app/backend /app/scripts /app/configs /app/frontend \
    && useradd --uid 10001 --create-home appuser && mkdir -p /app/.runtime /app/.cache /app/artifacts /app/data && chown -R appuser:appuser /app/.runtime /app/.cache /app/artifacts /app/data
USER appuser
EXPOSE 8181
CMD ["python", "-m", "mingjian.cli", "serve"]
