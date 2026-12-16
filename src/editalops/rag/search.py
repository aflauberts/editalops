"""Busca híbrida: pgvector (semântica) + full-text Postgres (lexical), fundidas por RRF.

Por que híbrida? Editais têm termos exatos ("atestado", "capital social", "item 5.2.1")
que a busca vetorial às vezes ignora, e paráfrases que a busca textual não pega.
Reciprocal Rank Fusion combina os dois rankings sem precisar calibrar scores.
"""

from __future__ import annotations

from typing import Any, Literal

from psycopg.types.json import Jsonb

from editalops.config import get_settings
from editalops.db import get_pool
from editalops.llm import embed_one

Mode = Literal["hybrid", "vector", "text"]


def _filters(collection: str | None, document_id: int | None, metadata: dict | None) -> tuple[str, dict]:
    clauses, params = [], {}
    if collection:
        clauses.append("c.collection = %(collection)s")
        params["collection"] = collection
    if document_id:
        clauses.append("c.document_id = %(document_id)s")
        params["document_id"] = document_id
    if metadata:
        clauses.append("c.metadata @> %(metadata)s")
        params["metadata"] = Jsonb(metadata)
    return (" AND ".join(clauses) or "TRUE"), params


def rrf_fuse(rankings: list[list[int]], k: int = 60) -> list[tuple[int, float]]:
    """Reciprocal Rank Fusion puro (também usado nos testes)."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


_COLUMNS = """c.id, c.document_id, c.section, c.content, c.context, c.metadata, d.title"""


def search(
    query: str,
    top_k: int | None = None,
    mode: Mode = "hybrid",
    collection: str | None = None,
    document_id: int | None = None,
    metadata: dict | None = None,
) -> list[dict[str, Any]]:
    settings = get_settings()
    top_k = top_k or settings.retrieval_top_k
    where, params = _filters(collection, document_id, metadata)
    candidates = max(top_k * 5, 30)
    params.update({"q": query, "n": candidates, "k": top_k, "rrf_k": settings.rrf_k})

    # Query textual em modo OR: plainto_tsquery usa AND, o que zera resultados com perguntas longas.
    tsq = "replace(plainto_tsquery('portuguese', %(q)s)::text, '&', '|')::tsquery"

    vector_cte = f"""
      v AS (
        SELECT c.id, row_number() OVER (ORDER BY c.embedding <=> %(emb)s) AS r
        FROM chunks c WHERE {where}
        ORDER BY c.embedding <=> %(emb)s LIMIT %(n)s)"""
    text_cte = f"""
      t AS (
        SELECT c.id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, {tsq}) DESC) AS r
        FROM chunks c WHERE {where} AND c.tsv @@ {tsq}
        ORDER BY ts_rank_cd(c.tsv, {tsq}) DESC LIMIT %(n)s)"""

    if mode in ("hybrid", "vector"):
        params["emb"] = embed_one(query)

    if mode == "vector":
        sql = f"""WITH {vector_cte}
          SELECT {_COLUMNS}, 1.0 / (%(rrf_k)s + v.r) AS score
          FROM v JOIN chunks c ON c.id = v.id JOIN documents d ON d.id = c.document_id
          ORDER BY v.r LIMIT %(k)s"""
    elif mode == "text":
        sql = f"""WITH {text_cte}
          SELECT {_COLUMNS}, 1.0 / (%(rrf_k)s + t.r) AS score
          FROM t JOIN chunks c ON c.id = t.id JOIN documents d ON d.id = c.document_id
          ORDER BY t.r LIMIT %(k)s"""
    else:
        sql = f"""WITH {vector_cte}, {text_cte},
          fused AS (
            SELECT coalesce(v.id, t.id) AS id,
                   coalesce(1.0 / (%(rrf_k)s + v.r), 0) + coalesce(1.0 / (%(rrf_k)s + t.r), 0) AS score
            FROM v FULL OUTER JOIN t ON v.id = t.id)
          SELECT {_COLUMNS}, f.score
          FROM fused f JOIN chunks c ON c.id = f.id JOIN documents d ON d.id = c.document_id
          ORDER BY f.score DESC LIMIT %(k)s"""

    with get_pool().connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def multi_query_search(queries: list[str], top_k: int, **filters) -> list[dict[str, Any]]:
    """Executa várias consultas (geradas pelo Planner) e funde com RRF."""
    by_id: dict[int, dict[str, Any]] = {}
    rankings: list[list[int]] = []
    for q in queries:
        rows = search(q, top_k=top_k, **filters)
        rankings.append([r["id"] for r in rows])
        for r in rows:
            by_id.setdefault(r["id"], r)
    fused = rrf_fuse(rankings, k=get_settings().rrf_k)
    return [{**by_id[i], "score": s} for i, s in fused[:top_k]]
