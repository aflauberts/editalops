"""Casos de uso: análise (grafo), perguntas (RAG + cache) e telemetria."""

from __future__ import annotations

import logging
import uuid
from functools import lru_cache
from typing import Any

from psycopg.types.json import Jsonb

from editalops.company import get_profile, profile_prompt
from editalops.config import get_settings
from editalops.db import get_pool
from editalops.llm import Trace, chat, embed_one, record_call
from editalops.rag import cache
from editalops.rag.budget import fit_to_budget, format_context
from editalops.rag.search import search

log = logging.getLogger(__name__)


@lru_cache
def get_graph():
    from editalops.graph.build import build_graph, get_checkpointer

    return build_graph(checkpointer=get_checkpointer())


# ------------------------------------------------------------------ análise

def create_analysis(document_id: int) -> str:
    analysis_id = uuid.uuid4().hex[:12]
    with get_pool().connection() as conn:
        doc = conn.execute("SELECT status FROM documents WHERE id = %s", (document_id,)).fetchone()
        if not doc:
            raise ValueError(f"documento {document_id} não existe")
        if doc["status"] != "ready":
            raise ValueError(f"documento {document_id} ainda não está pronto (status={doc['status']})")
        conn.execute("INSERT INTO analyses (id, document_id) VALUES (%s, %s)", (analysis_id, document_id))
    return analysis_id


def run_analysis(analysis_id: str, document_id: int | None = None, use_cache: bool = True,
                 resume: bool = False, force: bool = False) -> dict:
    """Executa (ou retoma) o grafo. thread_id = analysis_id → checkpoints no Postgres."""
    config = {"configurable": {"thread_id": analysis_id}, "max_concurrency": 6}
    graph_input = None if resume else {
        "analysis_id": analysis_id, "document_id": document_id, "use_cache": use_cache, "force": force,
        "results": [],
    }
    try:
        final = get_graph().invoke(graph_input, config)
        report = final["report"]
        report["uso"] = usage_summary(analysis_id)
        with get_pool().connection() as conn:
            conn.execute(
                """UPDATE analyses SET status='done', progress='Concluída', report=%s, finished_at=now()
                   WHERE id=%s""",
                (Jsonb(report), analysis_id),
            )
        return report
    except Exception as err:
        log.exception("análise %s falhou", analysis_id)
        with get_pool().connection() as conn:
            conn.execute("UPDATE analyses SET status='error', error=%s WHERE id=%s", (str(err), analysis_id))
        raise


def get_analysis(analysis_id: str) -> dict | None:
    with get_pool().connection() as conn:
        row = conn.execute("SELECT * FROM analyses WHERE id = %s", (analysis_id,)).fetchone()
    if not row:
        return None
    row = dict(row)
    row["uso"] = usage_summary(analysis_id)
    return row


def latest_analysis(document_id: int) -> dict | None:
    with get_pool().connection() as conn:
        row = conn.execute(
            "SELECT id FROM analyses WHERE document_id=%s AND status='done' ORDER BY created_at DESC LIMIT 1",
            (document_id,),
        ).fetchone()
    return get_analysis(row["id"]) if row else None


def usage_summary(analysis_id: str) -> dict[str, Any]:
    with get_pool().connection() as conn:
        rows = conn.execute(
            """SELECT split_part(agent, ':', 1) AS agente,
                      count(*) FILTER (WHERE NOT cache_hit)  AS chamadas,
                      count(*) FILTER (WHERE cache_hit)      AS cache_hits,
                      sum(prompt_tokens)::int                AS prompt_tokens,
                      sum(completion_tokens)::int            AS completion_tokens,
                      sum(cached_tokens)::int                AS cached_tokens,
                      sum(cost_usd)::float                   AS custo_usd,
                      sum(latency_ms)::int                   AS latencia_ms
               FROM llm_calls WHERE analysis_id = %s GROUP BY 1 ORDER BY 1""",
            (analysis_id,),
        ).fetchall()
    por_agente = [dict(r) for r in rows]
    total = {
        k: sum((r[k] or 0) for r in por_agente)
        for k in ("chamadas", "cache_hits", "prompt_tokens", "completion_tokens", "cached_tokens", "custo_usd")
    }
    return {"por_agente": por_agente, "total": total}


# ------------------------------------------------------------------ Q&A

def ask(question: str, document_id: int | None = None, use_cache: bool = True) -> dict[str, Any]:
    """RAG híbrido + cache semântico, com resposta citada."""
    settings = get_settings()
    trace = Trace("ask")
    scope = f"ask:doc:{document_id or 'all'}"
    qvec = embed_one(question)

    if use_cache and (hit := cache.lookup(scope, qvec)):
        record_call(trace, "semantic-cache", cache_hit=True)
        return {**hit["response"], "cached": True, "similar_to": hit["query"], "similarity": hit["similarity"]}

    hits = search(question, document_id=document_id, collection="edital" if document_id else None)
    hits += search(question, top_k=3, collection="legislacao")
    hits += search(question, top_k=3, collection="empresa")  # "eu atendo a ...?" precisa dos docs da empresa
    ctx = fit_to_budget(hits, settings.worker_context_budget)
    if not ctx:
        return {"answer": "Não encontrei trechos relevantes nos documentos ingeridos.", "sources": [],
                "cached": False}

    result = chat(
        trace,
        settings.model_large,
        [
            {"role": "system", "content": (
                "Responda em português, com base SOMENTE nos trechos e no perfil da empresa. Cite como [C<id>]. "
                "Se a resposta não estiver nos trechos, diga que não encontrou.\n"
                f"Perfil da empresa: {profile_prompt(get_profile())}")},
            {"role": "user", "content": f"<trechos>\n{format_context(ctx)}\n</trechos>\n\nPergunta: {question}"},
        ],
        max_tokens=500,
    )
    response = {
        "answer": result.text.strip(),
        "sources": [{"id": c["id"], "title": c["title"], "section": c["section"],
                     "excerpt": c["content"][:300]} for c in ctx],
        "usage": {"prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens},
    }
    if use_cache:
        cache.store(scope, question, qvec, response)
    return {**response, "cached": False}


# ------------------------------------------------------------------ documentos

def list_documents(collection: str | None = None) -> list[dict]:
    with get_pool().connection() as conn:
        rows = conn.execute(
            """SELECT d.id, d.title, d.collection, d.status, d.metadata, d.summary, d.error, d.created_at,
                      (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS chunks
               FROM documents d WHERE (%(c)s::text IS NULL OR d.collection = %(c)s)
               ORDER BY d.created_at DESC""",
            {"c": collection},
        ).fetchall()
    return [dict(r) for r in rows]
