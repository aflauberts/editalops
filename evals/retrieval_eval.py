"""Avaliação de recuperação: compara vector x text x hybrid no edital de exemplo.

Métricas: Hit@k (o trecho esperado aparece no top-k) e MRR (posição média recíproca).
Uso: python evals/retrieval_eval.py [--k 5]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from editalops.db import get_pool
from editalops.rag.search import search

DATASET = Path(__file__).parent / "datasets" / "retrieval.jsonl"


def _normalize(text: str) -> str:
    return " ".join(text.replace("*", "").lower().split())


def evaluate(k: int = 5) -> dict:
    with get_pool().connection() as conn:
        row = conn.execute(
            "SELECT id FROM documents WHERE collection='edital' AND status='ready' AND title LIKE 'pregao_eletronico_042%%' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if not row:
        raise SystemExit("Edital de exemplo não encontrado. Rode `make seed`.")
    doc_id = row["id"]
    cases = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]

    report = {}
    for mode in ("vector", "text", "hybrid"):
        hits, rr = 0, 0.0
        for case in cases:
            expected = _normalize(case["expected"])
            # edital + legislação (alguns casos esperam o trecho da lei)
            results = search(case["question"], top_k=k, mode=mode, document_id=None)
            results = [r for r in results if r["document_id"] == doc_id or r["title"].startswith("guia_lei")]
            for rank, r in enumerate(results, start=1):
                if expected in _normalize(r["content"]):
                    hits += 1
                    rr += 1 / rank
                    break
        report[mode] = {"hit@k": round(hits / len(cases), 3), "mrr": round(rr / len(cases), 3)}
    return {"k": k, "n": len(cases), "results": report}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--k", type=int, default=5)
    out = evaluate(p.parse_args().k)
    print(f"\nRecuperação (n={out['n']}, k={out['k']})")
    print(f"{'modo':<8} {'hit@k':>7} {'MRR':>7}")
    for mode, m in out["results"].items():
        print(f"{mode:<8} {m['hit@k']:>7.3f} {m['mrr']:>7.3f}")
