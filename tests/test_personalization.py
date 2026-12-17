from pathlib import Path

from editalops import company
from editalops.graph import nodes
from editalops.graph.schemas import Atendimento, Risco, TaskResult, Triage

SEED = Path(__file__).resolve().parents[1] / "data" / "seed"


def test_seed_profile_loads():
    p = company.load_yaml(SEED / "empresa" / "perfil.yaml")
    assert p.porte == "EPP"
    assert p.capital_social == 600000
    assert p.indices.rentabilidade_pl == 0.09
    assert '"porte": "EPP"' in company.profile_prompt(p)


def test_profile_prompt_without_profile():
    assert "não cadastrado" in company.profile_prompt(None)


def test_parse_brl():
    assert company.parse_brl("R$ 4.800.000,00") == 4_800_000.0
    assert company.parse_brl("R$ 380.000,50") == 380_000.5
    assert company.parse_brl("4,8 milhões") == 4_800_000.0
    assert company.parse_brl("cerca de 950 mil") == 950_000.0
    assert company.parse_brl(None) is None
    assert company.parse_brl("a definir") is None


def test_hard_checks_value_range():
    p = company.CompanyProfile(razao_social="x", valor_min=300_000, valor_max=6_000_000)
    assert company.hard_checks(p, {"valor_estimado": "R$ 4.800.000,00"}) == []
    msg = company.hard_checks(p, {"valor_estimado": "R$ 9.000.000,00"})[0]
    assert "acima do máximo" in msg and "R$ 9.000.000" in msg
    assert "abaixo do mínimo" in company.hard_checks(p, {"valor_estimado": "R$ 100.000,00"})[0]
    assert company.hard_checks(None, {"valor_estimado": "R$ 1,00"}) == []


def test_triage_code_overrides_llm():
    ok = Triage(score=80, aderente=True, motivos=["área compatível"])
    assert nodes.decide_triage(ok, [], 50)["aderente"] is True
    assert nodes.decide_triage(ok, ["valor acima do máximo"], 50)["aderente"] is False      # regra objetiva vence
    assert nodes.decide_triage(Triage(score=30, aderente=True), [], 50)["aderente"] is False  # score mínimo
    assert nodes.decide_triage(None, [], 50)["aderente"] is True                              # LLM falhou: segue


def test_route_after_triage():
    assert nodes.route_after_triage({"triage": {"aderente": True}}) == "planner"
    assert nodes.route_after_triage({"triage": {"aderente": False}}) == "discard"
    assert nodes.route_after_triage({"triage": {"aderente": False}, "force": True}) == "planner"


def test_gap_rules_numbers_decided_by_code():
    # LLM disse "atende", mas os números dizem o contrário: o código decide.
    g = nodes.apply_gap_rules({"requisito": "atestado", "status": "atende",
                               "valor_exigido": 152000, "valor_empresa": 85000})
    assert (g["status"], g["decidido_por"]) == ("nao_atende", "regra")
    g = nodes.apply_gap_rules({"requisito": "LG", "status": "sem_informacao",
                               "valor_exigido": 1.0, "valor_empresa": 1.4})
    assert g["status"] == "atende"
    g = nodes.apply_gap_rules({"requisito": "CNDT", "status": "parcial"})
    assert (g["status"], g["decidido_por"]) == ("parcial", "llm")


def test_atendimento_status_normalization():
    assert Atendimento(requisito="x", status="Não atende").status == "nao_atende"
    assert Atendimento(requisito="x", status="talvez").status == "sem_informacao"


def test_consolidate_orders_gaps_not_met_first():
    r = TaskResult(area="qualificacao_tecnica", resumo="r", atendimento=[
        Atendimento(requisito="CREA", status="atende"),
        Atendimento(requisito="Atestado 100%", valor_exigido=152000, valor_empresa=85000),
        Atendimento(requisito="Visita técnica", status="parcial"),
    ]).model_dump()
    gaps = nodes.consolidate([r])["gap_analysis"]
    assert [g["status"] for g in gaps] == ["nao_atende", "parcial", "atende"]


def test_apply_preferences_moves_ignored_risks():
    riscos = [Risco(titulo="Visita técnica obrigatória", descricao="d").model_dump() | {"area": "a"},
              Risco(titulo="Multa de 40%", descricao="d").model_dump() | {"area": "b"},
              Risco(titulo="Pagamento em 60 dias", descricao="d").model_dump() | {"area": "c"}]
    memory = {
        "Visita técnica obrigatória": {"decision": "ignorar", "comment": "sempre fazemos", "risk_title": "Visita"},
        "Multa de 40%": {"decision": "relevante", "comment": None, "risk_title": "Multa"},
    }
    kept, ignored = nodes.apply_preferences(riscos, memory.get)
    assert [r["titulo"] for r in kept] == ["Multa de 40%", "Pagamento em 60 dias"]
    assert kept[0]["confirmado_pelo_usuario"] is True
    assert ignored[0]["motivo_ignorado"] == "sempre fazemos"
