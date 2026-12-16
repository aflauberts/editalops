"""Nós do grafo Plan-and-Execute + Map-Reduce.

planner ──Send×N──▶ worker ──▶ reducer ──▶ replanner ──┬─Send×M──▶ worker (follow-ups)
                                                       └────────▶ finalizer ──▶ END
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata

from editalops.config import get_settings
from editalops.db import get_pool
from editalops.graph import prompts
from editalops.graph.schemas import AREAS, SEVERIDADES, Plan, Task, TaskResult
from editalops.graph.state import AnalysisState, WorkerState
from editalops.llm import Trace, chat, embed_one, record_call, structured
from editalops.rag import cache
from editalops.rag.budget import fit_to_budget, format_context
from editalops.rag.search import multi_query_search, search

log = logging.getLogger(__name__)


def set_progress(analysis_id: str, message: str) -> None:
    log.info("[%s] %s", analysis_id, message)
    with get_pool().connection() as conn:
        conn.execute(
            "UPDATE analyses SET progress = %s, status = 'running' WHERE id = %s", (message, analysis_id)
        )


def _load_profile(document_id: int) -> tuple[str, dict]:
    with get_pool().connection() as conn:
        row = conn.execute(
            "SELECT title, summary, metadata FROM documents WHERE id = %s", (document_id,)
        ).fetchone()
    if not row:
        raise ValueError(f"documento {document_id} não encontrado")
    meta = row["metadata"] or {}
    profile = {"titulo": row["title"], **meta, "resumo": row["summary"]}
    return json.dumps(profile, ensure_ascii=False), {"titulo": row["title"], **meta}


def default_plan() -> list[dict]:
    """Fallback determinístico: uma tarefa por área do catálogo."""
    return [
        Task(id=f"T{i}", area=area, objetivo=str(spec["descricao"]), consultas=list(spec["consultas"])).model_dump()
        for i, (area, spec) in enumerate(AREAS.items(), start=1)
    ]


# ------------------------------------------------------------------ planner

def planner(state: AnalysisState) -> dict:
    aid, doc_id = state["analysis_id"], state["document_id"]
    set_progress(aid, "Planner: montando plano de análise")
    profile, metadata = _load_profile(doc_id)
    settings = get_settings()
    scope = f"plan:doc:{doc_id}"
    use_cache = state.get("use_cache", True)

    query_vec = embed_one(profile) if use_cache else None
    hit = cache.lookup(scope, query_vec) if use_cache else None
    if hit:
        record_call(Trace("planner", aid), "semantic-cache", cache_hit=True)
        tasks = hit["response"]["tasks"]
    else:
        try:
            plan = structured(
                Trace("planner", aid),
                settings.model_small,  # planejar é barato: modelo pequeno
                [
                    {"role": "system", "content": prompts.PLANNER_SYSTEM},
                    {"role": "user", "content": prompts.planner_user(profile)},
                ],
                Plan,
                max_tokens=900,
            )
            tasks = _complete_plan(plan.tasks)
        except Exception:
            log.exception("planner falhou — usando plano padrão")
            tasks = default_plan()
        if use_cache:
            cache.store(scope, profile, query_vec, {"tasks": tasks})

    return {"profile": profile, "metadata": metadata, "plan": tasks, "iteration": 0, "asked_gaps": []}


def _complete_plan(tasks: list[Task]) -> list[dict]:
    """Garante cobertura mínima: deduplica por área e acrescenta consultas padrão."""
    by_area: dict[str, dict] = {}
    for t in tasks:
        if t.area in by_area:
            continue
        defaults = list(AREAS[t.area]["consultas"])
        t.consultas = list(dict.fromkeys([*t.consultas[:2], *defaults]))[:3]
        by_area[t.area] = t.model_dump()
    # áreas críticas que não podem faltar numa análise de edital
    for must in ("qualificacao_tecnica", "qualificacao_economica", "prazos_e_cronograma", "garantias_e_penalidades"):
        if must not in by_area:
            spec = AREAS[must]
            by_area[must] = Task(id=f"T{len(by_area) + 1}", area=must, objetivo=str(spec["descricao"]),
                                 consultas=list(spec["consultas"])).model_dump()
    for i, t in enumerate(by_area.values(), start=1):
        t["id"] = f"T{i}"
    return list(by_area.values())


# ------------------------------------------------------------------ worker (map)

def worker(state: WorkerState) -> dict:
    task, aid, doc_id = state["task"], state["analysis_id"], state["document_id"]
    settings = get_settings()
    trace = Trace(f"worker:{task['area']}", aid)
    scope = f"worker:doc:{doc_id}:{task['area']}"
    use_cache = state.get("use_cache", True) and not task.get("followup")

    query_vec = embed_one(task["objetivo"]) if use_cache else None
    if use_cache and (hit := cache.lookup(scope, query_vec)):
        record_call(trace, "semantic-cache", cache_hit=True)
        result = TaskResult.model_validate(hit["response"])
        result.task_id, result.from_cache = task["id"], True
        return {"results": [result.model_dump()]}

    # Follow-ups (lacunas) fazem busca expandida: mais candidatos.
    top_k = settings.retrieval_top_k * (2 if task.get("followup") else 1)
    queries = task.get("consultas") or [task["objetivo"]]
    edital_hits = multi_query_search(queries, top_k=top_k, collection="edital", document_id=doc_id)
    lei_hits = search(task["objetivo"], top_k=3, collection="legislacao")

    # Orçamento de tokens: 75% edital, 25% legislação.
    budget = settings.worker_context_budget
    edital_ctx = fit_to_budget(edital_hits, int(budget * 0.75))
    lei_ctx = fit_to_budget(lei_hits, int(budget * 0.25))

    messages = [
        {"role": "system", "content": prompts.worker_system(state["profile"])},
        {"role": "user", "content": prompts.worker_user(task, format_context(edital_ctx), format_context(lei_ctx))},
    ]
    try:
        result = structured(trace, settings.model_large, messages, TaskResult,
                            max_tokens=settings.worker_max_output_tokens)
    except Exception as err:  # um worker com falha não derruba a análise inteira
        log.exception("worker %s falhou", task["id"])
        result = TaskResult(resumo=f"Falha ao analisar esta área: {err}", lacunas=[task["objetivo"]])

    result.task_id, result.area = task["id"], task["area"]
    result.fontes = [h["id"] for h in edital_ctx]  # citações vêm da recuperação, não do LLM
    result.lacunas = result.lacunas[:2]
    if use_cache:
        cache.store(scope, task["objetivo"], query_vec, result.model_dump())
    return {"results": [result.model_dump()]}


# ------------------------------------------------------------------ reducer

def _key(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()[:80]


def consolidate(results: list[dict]) -> dict:
    """Reduce determinístico (zero tokens): deduplica, ordena e agrega."""
    checklist: dict[str, dict] = {}
    riscos: dict[str, dict] = {}
    prazos: dict[str, dict] = {}
    lacunas: list[dict] = []
    resumos: dict[str, str] = {}

    for r in results:
        area = r.get("area", "")
        if r.get("resumo"):
            resumos[area] = r["resumo"]
        for req in r.get("requisitos", []):
            checklist.setdefault(_key(req["descricao"]), {**req, "area": area})
        for risk in r.get("riscos", []):
            k = _key(risk["titulo"])
            current = riscos.get(k)
            if current is None or SEVERIDADES.index(risk["severidade"]) > SEVERIDADES.index(current["severidade"]):
                riscos[k] = {**risk, "area": area}
        for p in r.get("prazos", []):
            prazos.setdefault(_key(f"{p['evento']} {p.get('data') or ''}"), p)
        for gap in r.get("lacunas", []):
            lacunas.append({"area": area, "lacuna": gap})

    ordered_risks = sorted(
        riscos.values(),
        key=lambda x: (SEVERIDADES.index(x["severidade"]), ["baixa", "media", "alta"].index(x["probabilidade"])),
        reverse=True,
    )
    ordered_prazos = sorted(prazos.values(), key=lambda p: p.get("data") or "9999")
    return {
        "resumos_por_area": resumos,
        "checklist": list(checklist.values()),
        "riscos": ordered_risks,
        "prazos": ordered_prazos,
        "lacunas": lacunas,
    }


def reducer(state: AnalysisState) -> dict:
    set_progress(state["analysis_id"], f"Reducer: consolidando {len(state.get('results', []))} resultados")
    return {"consolidated": consolidate(state.get("results", []))}


# ------------------------------------------------------------------ replanner

def replanner(state: AnalysisState) -> dict:
    """Decide se há lacunas que justificam uma nova rodada.
    Decisão determinística (sem LLM): economia de tokens onde não há ganho em "raciocinar"."""
    settings = get_settings()
    iteration = state.get("iteration", 0)
    asked = set(state.get("asked_gaps", []))
    followups: list[dict] = []

    if iteration < settings.max_replan_iterations:
        for gap in state["consolidated"]["lacunas"]:
            k = _key(gap["lacuna"])
            if k in asked or len(followups) >= settings.max_followup_tasks:
                continue
            asked.add(k)
            followups.append(Task(
                id=f"F{iteration + 1}.{len(followups) + 1}", area=gap["area"], objetivo=gap["lacuna"],
                consultas=[gap["lacuna"]], followup=True,
            ).model_dump())

    if followups:
        set_progress(state["analysis_id"], f"Replanner: {len(followups)} tarefas de follow-up para lacunas")
    return {"followups": followups, "iteration": iteration + 1, "asked_gaps": sorted(asked)}


# ------------------------------------------------------------------ finalizer

def finalizer(state: AnalysisState) -> dict:
    aid = state["analysis_id"]
    set_progress(aid, "Finalizer: escrevendo resumo executivo")
    c = state["consolidated"]
    # Contexto compacto: só o essencial vai para o modelo grande.
    compact = {
        "edital": state.get("metadata", {}),
        "riscos_top": [
            {"titulo": r["titulo"], "severidade": r["severidade"], "fundamento": r.get("fundamento_legal")}
            for r in c["riscos"][:6]
        ],
        "total_requisitos": len(c["checklist"]),
        "prazos": [{"evento": p["evento"], "data": p.get("data")} for p in c["prazos"][:6]],
    }
    try:
        summary = chat(
            Trace("finalizer", aid),
            get_settings().model_large,
            [
                {"role": "system", "content": prompts.FINALIZER_SYSTEM},
                {"role": "user", "content": json.dumps(compact, ensure_ascii=False)},
            ],
            max_tokens=500,
            temperature=0.3,
        ).text.strip()
    except Exception:
        log.exception("finalizer falhou")
        summary = "Resumo executivo indisponível (falha no modelo). Veja riscos e checklist abaixo."

    report = {
        "edital": state.get("metadata", {}),
        "resumo_executivo": summary,
        "resumos_por_area": c["resumos_por_area"],
        "checklist": c["checklist"],
        "riscos": c["riscos"],
        "prazos": c["prazos"],
        "lacunas_restantes": c["lacunas"],
        "tarefas": state.get("plan", []),
        "execucoes": [
            {"task_id": r["task_id"], "area": r["area"], "from_cache": r.get("from_cache", False)}
            for r in state.get("results", [])
        ],
    }
    return {"report": report}


# ------------------------------------------------------------------ roteamento

def fan_out_plan(state: AnalysisState):
    from langgraph.types import Send

    return [Send("worker", _worker_input(state, t)) for t in state["plan"]]


def route_after_replan(state: AnalysisState):
    from langgraph.types import Send

    if state.get("followups"):
        return [Send("worker", _worker_input(state, t)) for t in state["followups"]]
    return "finalizer"


def _worker_input(state: AnalysisState, task: dict) -> WorkerState:
    return {
        "task": task,
        "analysis_id": state["analysis_id"],
        "document_id": state["document_id"],
        "profile": state["profile"],
        "use_cache": state.get("use_cache", True),
    }
