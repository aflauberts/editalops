"""Avaliação ponta-a-ponta: roda a análise no edital de exemplo e mede quantas cláusulas
plantadas foram detectadas, além de tokens gastos — com e sem cache semântico.

Uso: python evals/e2e_eval.py [--runs 2]
  A 1ª execução popula o cache; a 2ª mostra a economia (cache hits).
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path

from editalops import services
from editalops.db import get_pool

ISSUES = json.loads((Path(__file__).parent / "datasets" / "planted_issues.json").read_text(encoding="utf-8"))["issues"]


def norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", t)


def detected(report: dict) -> dict[str, bool]:
    blobs = [
        norm(" ".join(str(r.get(f) or "") for f in ("titulo", "descricao", "trecho", "fundamento_legal")))
        for r in report.get("riscos", [])
    ]
    out = {}
    for issue in ISSUES:
        groups = [[norm(w) for w in g] for g in issue["any_of"]]
        out[issue["id"]] = any(all(w in blob for w in g) for blob in blobs for g in groups)
    return out


def main(runs: int) -> None:
    with get_pool().connection() as conn:
        row = conn.execute(
            "SELECT id FROM documents WHERE collection='edital' AND status='ready' "
            "AND title LIKE 'pregao_eletronico_042%%' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if not row:
        raise SystemExit("Edital de exemplo não encontrado. Rode `make seed`.")

    summary = []
    for i in range(1, runs + 1):
        aid = services.create_analysis(row["id"])
        report = services.run_analysis(aid, row["id"], use_cache=True)
        det = detected(report)
        total = report["uso"]["total"]
        recall = sum(det.values()) / len(det)
        summary.append({"run": i, "analysis_id": aid, "recall": round(recall, 2), **total})
        print(f"\n=== execução {i} ({aid}) — recall de cláusulas plantadas: {recall:.0%}")
        for issue in ISSUES:
            print(f"  {'✔' if det[issue['id']] else '✘'} {issue['descricao']}")
        print(f"  tokens in/out: {total['prompt_tokens']}/{total['completion_tokens']} · "
              f"chamadas: {total['chamadas']} · cache hits: {total['cache_hits']}")

    out = Path(__file__).parent / "results"
    out.mkdir(exist_ok=True)
    (out / "e2e.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(f"\nResultados salvos em {out / 'e2e.json'}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--runs", type=int, default=2)
    main(p.parse_args().runs)
