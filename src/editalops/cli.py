"""CLI: editalops seed | ingest | analyze | ask"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

SEED_DIR = Path(__file__).resolve().parents[2] / "data" / "seed"


def _cmd_seed(_args) -> None:
    from editalops import company
    from editalops.rag.ingest import ingest_file

    perfil = SEED_DIR / "empresa" / "perfil.yaml"
    if perfil.exists():
        company.save_profile(company.load_yaml(perfil))
        print(f"✔ perfil da empresa carregado de {perfil.name}")
    for sub, collection in (("legislacao", "legislacao"), ("empresa/documentos", "empresa"), ("editais", "edital")):
        for path in sorted((SEED_DIR / sub).glob("*")):
            if path.suffix.lower() in (".md", ".txt", ".pdf"):
                doc_id = ingest_file(path, collection=collection)
                print(f"✔ {collection:<10} #{doc_id}  {path.name}")


def _cmd_perfil(args) -> None:
    from editalops import company

    if args.arquivo:
        company.save_profile(company.load_yaml(Path(args.arquivo)))
        print("✔ perfil atualizado")
    profile = company.get_profile()
    print(profile.model_dump_json(indent=2) if profile else "perfil não cadastrado")


def _cmd_ingest(args) -> None:
    from editalops.rag.ingest import ingest_file

    doc_id = ingest_file(Path(args.path), collection=args.collection, title=args.title, force=args.force)
    print(f"✔ documento #{doc_id}")


def _cmd_analyze(args) -> None:
    from editalops import services

    doc_id = args.document_id
    if args.latest or doc_id is None:
        editais = [d for d in services.list_documents("edital") if d["status"] == "ready"]
        if not editais:
            raise SystemExit("nenhum edital pronto — rode `editalops seed`")
        doc_id = editais[0]["id"]
    aid = services.create_analysis(doc_id)
    print(f"análise {aid} no documento #{doc_id}...")
    report = services.run_analysis(aid, doc_id, use_cache=not args.no_cache, force=args.force)
    ad = report.get("aderencia") or {}
    print(f"\n=== ADERÊNCIA ({ad.get('score', '—')}/100) ===")
    for m in ad.get("motivos", []):
        print(f"  - {m}")
    print("\n=== RESUMO EXECUTIVO ===\n" + report["resumo_executivo"])
    if report.get("descartado"):
        return
    print("\n=== GAP ANALYSIS (a empresa atende?) ===")
    icon = {"atende": "✔", "parcial": "~", "nao_atende": "✘", "sem_informacao": "?"}
    for g in report.get("gap_analysis", []):
        print(f"  {icon.get(g['status'], '?')} {g['requisito']}" + (f"  → {g['acao']}" if g.get("acao") else ""))
    print("\n=== RISCOS ===")
    for r in report["riscos"]:
        print(f"[{r['severidade'].upper():7}] {r['titulo']}  ({r.get('fundamento_legal') or '-'})")
    print("\n=== PRAZOS ===")
    for p in report["prazos"]:
        print(f"{p.get('data') or '—':10} {p.get('hora') or '':5} {p['evento']}")
    t = report["uso"]["total"]
    print(f"\nTokens: {t['prompt_tokens']} in / {t['completion_tokens']} out · "
          f"{t['chamadas']} chamadas · {t['cache_hits']} cache hits · US$ {t['custo_usd']:.4f}")
    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def _cmd_ask(args) -> None:
    from editalops import services

    res = services.ask(args.question, args.document_id, use_cache=not args.no_cache)
    if res.get("cached"):
        print(f"⚡ cache semântico (sim={res['similarity']:.3f})")
    print(res["answer"])


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    from editalops.db import init_schema

    p = argparse.ArgumentParser(prog="editalops")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("seed", help="ingere dados de exemplo (lei, empresa, edital)").set_defaults(fn=_cmd_seed)

    pf = sub.add_parser("perfil", help="mostra ou carrega o perfil da empresa (YAML)")
    pf.add_argument("arquivo", nargs="?")
    pf.set_defaults(fn=_cmd_perfil)

    i = sub.add_parser("ingest", help="ingere um arquivo")
    i.add_argument("path")
    i.add_argument("--collection", default="edital", choices=["edital", "legislacao"])
    i.add_argument("--title")
    i.add_argument("--force", action="store_true")
    i.set_defaults(fn=_cmd_ingest)

    a = sub.add_parser("analyze", help="analisa um edital")
    a.add_argument("document_id", nargs="?", type=int)
    a.add_argument("--latest", action="store_true")
    a.add_argument("--no-cache", action="store_true")
    a.add_argument("--force", action="store_true", help="analisa mesmo se a triagem reprovar")
    a.add_argument("--json", help="salva o relatório em arquivo")
    a.set_defaults(fn=_cmd_analyze)

    q = sub.add_parser("ask", help="pergunta livre")
    q.add_argument("question")
    q.add_argument("--document-id", type=int)
    q.add_argument("--no-cache", action="store_true")
    q.set_defaults(fn=_cmd_ask)

    args = p.parse_args()
    init_schema()
    args.fn(args)


if __name__ == "__main__":
    main()
