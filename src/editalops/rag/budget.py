"""Orçamento de tokens para o contexto recuperado."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any


def estimate_tokens(text: str) -> int:
    """Estimativa barata (~4 caracteres/token para português). Evita depender de
    tokenizer específico de cada provider; erra para o lado conservador."""
    return max(1, len(text) // 4)


def fit_to_budget(items: Iterable[dict[str, Any]], budget: int, key: str = "content") -> list[dict[str, Any]]:
    """Mantém os itens (já ordenados por relevância) até estourar o orçamento."""
    kept: list[dict[str, Any]] = []
    used = 0
    for item in items:
        cost = estimate_tokens(item[key]) + 15  # + overhead do cabeçalho da citação
        if used + cost > budget:
            break
        kept.append(item)
        used += cost
    return kept


def format_context(items: list[dict[str, Any]]) -> str:
    """Formata trechos como blocos citáveis [C<id>]."""
    blocks = []
    for it in items:
        section = f" — {it['section']}" if it.get("section") else ""
        blocks.append(f"[C{it['id']}] ({it.get('title', '')}{section})\n{it['content']}")
    return "\n\n".join(blocks)
