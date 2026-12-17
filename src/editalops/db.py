"""Conexão e schema do Postgres.

Um único banco guarda: documentos, chunks (vetor + full-text), cache semântico,
análises, telemetria de tokens e os checkpoints do LangGraph.
"""

from __future__ import annotations

from functools import lru_cache

import psycopg
from pgvector.psycopg import register_vector
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from editalops.config import get_settings


def _configure(conn: Connection) -> None:
    # A extensão precisa existir antes de registrar o tipo `vector` na conexão;
    # sem isso, um banco novo (sem o init.sql do compose) nunca conectaria.
    if not conn.execute("SELECT 1 FROM pg_type WHERE typname = 'vector'").fetchone():
        try:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        except psycopg.errors.UniqueViolation:
            pass  # outra conexão do pool criou ao mesmo tempo
    register_vector(conn)


@lru_cache
def get_pool() -> ConnectionPool:
    settings = get_settings()
    pool = ConnectionPool(
        settings.database_url,
        min_size=1,
        max_size=10,
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": None},
        configure=_configure,
        open=True,
    )
    return pool


def schema_sql(dim: int) -> str:
    return f"""
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS documents (
    id            BIGSERIAL PRIMARY KEY,
    title         TEXT NOT NULL,
    collection    TEXT NOT NULL,              -- 'edital' | 'legislacao'
    content_hash  TEXT NOT NULL UNIQUE,       -- ingestão idempotente
    metadata      JSONB NOT NULL DEFAULT '{{}}',
    summary       TEXT,
    status        TEXT NOT NULL DEFAULT 'processing',
    error         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS chunks (
    id           BIGSERIAL PRIMARY KEY,
    document_id  BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    collection   TEXT NOT NULL,
    ord          INT NOT NULL,
    section      TEXT,
    content      TEXT NOT NULL,
    context      TEXT,                        -- Contextual Retrieval
    metadata     JSONB NOT NULL DEFAULT '{{}}',
    embedding    vector({dim}),
    tsv          tsvector GENERATED ALWAYS AS (
                   to_tsvector('portuguese', coalesce(context, '') || ' ' || coalesce(section, '') || ' ' || content)
                 ) STORED
);
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_tsv_gin ON chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_doc_idx ON chunks (document_id);
CREATE INDEX IF NOT EXISTS chunks_meta_gin ON chunks USING gin (metadata jsonb_path_ops);

CREATE TABLE IF NOT EXISTS semantic_cache (
    id          BIGSERIAL PRIMARY KEY,
    scope       TEXT NOT NULL,
    query       TEXT NOT NULL,
    embedding   vector({dim}) NOT NULL,
    response    JSONB NOT NULL,
    hits        INT NOT NULL DEFAULT 0,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS semantic_cache_scope_idx ON semantic_cache (scope);
CREATE INDEX IF NOT EXISTS semantic_cache_hnsw ON semantic_cache USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS analyses (
    id           TEXT PRIMARY KEY,            -- também é o thread_id do LangGraph
    document_id  BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    status       TEXT NOT NULL DEFAULT 'queued',
    progress     TEXT,
    report       JSONB,
    error        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS llm_calls (
    id                 BIGSERIAL PRIMARY KEY,
    analysis_id        TEXT,
    agent              TEXT NOT NULL,
    model              TEXT NOT NULL,
    prompt_tokens      INT NOT NULL DEFAULT 0,
    completion_tokens  INT NOT NULL DEFAULT 0,
    cached_tokens      INT NOT NULL DEFAULT 0,
    cost_usd           NUMERIC(12, 6) NOT NULL DEFAULT 0,
    latency_ms         INT NOT NULL DEFAULT 0,
    cache_hit          BOOLEAN NOT NULL DEFAULT false,  -- true = cache semântico evitou a chamada
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS llm_calls_analysis_idx ON llm_calls (analysis_id);

-- Perfil estruturado da empresa (linha única). Vai inteiro no system prompt:
-- pequeno, sempre relevante e cacheável — não precisa de RAG.
CREATE TABLE IF NOT EXISTS company_profile (
    id          INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    data        JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Memória de longo prazo: decisões do usuário sobre riscos ("ignorar para nós" / "relevante").
-- Recuperada por similaridade nas próximas análises.
CREATE TABLE IF NOT EXISTS feedback_memory (
    id           BIGSERIAL PRIMARY KEY,
    analysis_id  TEXT,
    area         TEXT,
    risk_title   TEXT NOT NULL,
    decision     TEXT NOT NULL CHECK (decision IN ('relevante', 'ignorar')),
    comment      TEXT,
    embedding    vector({dim}) NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS feedback_memory_hnsw ON feedback_memory USING hnsw (embedding vector_cosine_ops);
"""


def init_schema() -> None:
    settings = get_settings()
    with get_pool().connection() as conn:
        conn.execute(schema_sql(settings.embedding_dim))
