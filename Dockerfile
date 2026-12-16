# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# Instala dependências primeiro (camada cacheável)
COPY pyproject.toml README.md ./
RUN mkdir -p src/editalops && touch src/editalops/__init__.py \
    && pip install ".[observability]" \
    && pip uninstall -y editalops

COPY src ./src
COPY data ./data
COPY evals ./evals
RUN pip install --no-deps -e .

EXPOSE 8000 8501
CMD ["uvicorn", "editalops.api:app", "--host", "0.0.0.0", "--port", "8000"]

# ---------- Imagem de desenvolvimento (devcontainer) ----------
FROM base AS dev
RUN apt-get update \
    && apt-get install -y --no-install-recommends git make postgresql-client \
    && rm -rf /var/lib/apt/lists/*
RUN pip install "pytest>=8.3" "ruff>=0.8"
