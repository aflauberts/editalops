"""Cache semântico em pgvector.

Antes de chamar o LLM, procura uma pergunta/tarefa "suficientemente parecida"
(cosseno >= limiar) no mesmo escopo. Hit = zero tokens gastos.
O escopo isola contextos: ex. "ask:doc:12" não responde por "ask:doc:13".
"""

from __future__ import annotations

from typing import Any

import numpy as np
from psycopg.types.json import Jsonb

from editalops.config import get_settings
from editalops.db import get_pool


def lookup(scope: str, embedding: np.ndarray) -> dict[str, Any] | None:
    settings = get_settings()
    if not settings.semantic_cache_enabled:
        return None
    with get_pool().connection() as conn:
        row = conn.execute(
            """SELECT id, query, response, 1 - (embedding <=> %(e)s) AS similarity
               FROM semantic_cache WHERE scope = %(s)s
               ORDER BY embedding <=> %(e)s LIMIT 1""",
            {"e": embedding, "s": scope},
        ).fetchone()
        if row and row["similarity"] >= settings.semantic_cache_threshold:
            conn.execute("UPDATE semantic_cache SET hits = hits + 1 WHERE id = %s", (row["id"],))
            return {"response": row["response"], "similarity": float(row["similarity"]), "query": row["query"]}
    return None


def store(scope: str, query: str, embedding: np.ndarray, response: dict[str, Any]) -> None:
    if not get_settings().semantic_cache_enabled:
        return
    with get_pool().connection() as conn:
        conn.execute(
            "INSERT INTO semantic_cache (scope, query, embedding, response) VALUES (%s, %s, %s, %s)",
            (scope, query, embedding, Jsonb(response)),
        )


def invalidate(scope_prefix: str) -> int:
    with get_pool().connection() as conn:
        cur = conn.execute("DELETE FROM semantic_cache WHERE scope LIKE %s", (f"{scope_prefix}%",))
        return cur.rowcount
