import pytest

from editalops.graph import nodes
from editalops.graph.build import build_graph
from editalops.graph.schemas import AREAS, Plan, Risco, Task, TaskResult, normalize_area
from editalops.llm import parse_json_model


def test_graph_compiles_with_expected_topology():
    graph = build_graph().get_graph()
    names = set(graph.nodes)
    assert {"triage", "discard", "planner", "worker", "reducer", "replanner", "finalizer"} <= names
    edges = {(e.source, e.target) for e in graph.edges}
    assert ("__start__", "triage") in edges
    assert ("worker", "reducer") in edges
    assert ("reducer", "replanner") in edges


def test_mermaid_export():
    mermaid = build_graph().get_graph().draw_mermaid()
    assert "planner" in mermaid and "worker" in mermaid


@pytest.mark.parametrize(
    "raw,expected",
    [("Qualificação Técnica", "qualificacao_tecnica"), ("prazos", "prazos_e_cronograma"),
     ("algo desconhecido", "objeto_e_especificacoes")],
)
def test_normalize_area(raw, expected):
    assert normalize_area(raw) == expected


def test_risk_normalizes_severity_and_probability():
    r = Risco(titulo="x", descricao="y", severidade="Crítica", probabilidade="ALTA")
    assert (r.severidade, r.probabilidade) == ("critica", "alta")
    assert Risco(titulo="x", descricao="y", severidade="gravíssima").severidade == "media"


def test_parse_json_model_tolerates_fences():
    text = 'Claro! ```json\n{"tasks": [{"id": "T1", "area": "técnica", "objetivo": "o"}]}\n```'
    plan = parse_json_model(text, Plan)
    assert plan.tasks[0].area == "qualificacao_tecnica"


def test_default_plan_covers_all_areas():
    plan = nodes.default_plan()
    assert {t["area"] for t in plan} == set(AREAS)


def test_complete_plan_dedups_and_adds_critical_areas():
    tasks = [Task(id="a", area="pagamento", objetivo="x"), Task(id="b", area="pagamento_e_reajuste", objetivo="y")]
    plan = nodes._complete_plan(tasks)
    areas = [t["area"] for t in plan]
    assert areas.count("pagamento_e_reajuste") == 1
    assert {"qualificacao_tecnica", "qualificacao_economica", "prazos_e_cronograma",
            "garantias_e_penalidades"} <= set(areas)
    assert [t["id"] for t in plan] == [f"T{i}" for i in range(1, len(plan) + 1)]
    assert all(1 <= len(t["consultas"]) <= 3 for t in plan)


def _result(area, **kw):
    return TaskResult(area=area, resumo="r", **kw).model_dump()


def test_consolidate_dedups_and_sorts_by_severity():
    results = [
        _result("qualificacao_tecnica", riscos=[Risco(titulo="Atestado 100%", descricao="d", severidade="alta")],
                requisitos=[{"descricao": "Registro no CREA"}]),
        _result("garantias_e_penalidades", riscos=[
            Risco(titulo="Multa de 40%", descricao="d", severidade="critica"),
            Risco(titulo="atestado 100 %", descricao="dup", severidade="critica"),
        ], requisitos=[{"descricao": "registro no crea"}],
            prazos=[{"evento": "Sessão", "data": "2027-01-28"}, {"evento": "Impugnação", "data": "2027-01-21"}],
            lacunas=["Anexo I não fornecido"]),
    ]
    c = nodes.consolidate(results)
    assert [r["severidade"] for r in c["riscos"]][:2] == ["critica", "critica"]
    assert len(c["riscos"]) == 2                       # "Atestado 100%" deduplicado, maior severidade
    assert len(c["checklist"]) == 1
    assert [p["evento"] for p in c["prazos"]] == ["Impugnação", "Sessão"]
    assert c["lacunas"] == [{"area": "garantias_e_penalidades", "lacuna": "Anexo I não fornecido"}]


def test_replanner_creates_followups_once(monkeypatch):
    monkeypatch.setattr(nodes, "set_progress", lambda *a, **k: None)
    state = {
        "analysis_id": "t", "iteration": 0, "asked_gaps": [],
        "consolidated": {"lacunas": [{"area": "qualificacao_tecnica", "lacuna": "Área total no Anexo I"}] * 2},
    }
    out = nodes.replanner(state)
    assert len(out["followups"]) == 1 and out["followups"][0]["followup"] is True
    # segunda rodada: limite de iterações atingido → sem follow-ups
    out2 = nodes.replanner({**state, **out})
    assert out2["followups"] == []


def test_route_after_replan():
    state = {"analysis_id": "a", "document_id": 1, "profile": "{}", "followups": []}
    assert nodes.route_after_replan(state) == "finalizer"
    sends = nodes.route_after_replan({**state, "followups": [{"id": "F1", "area": "x", "objetivo": "o"}]})
    assert sends[0].node == "worker" and sends[0].arg["task"]["id"] == "F1"
