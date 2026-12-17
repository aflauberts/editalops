"""Contratos (saídas estruturadas) entre os agentes.

Workers devolvem JSON compacto e validado — nunca texto livre. Isso mantém o
contexto do Reducer pequeno (economia de tokens) e torna o relatório determinístico.
"""

from __future__ import annotations

import unicodedata

from pydantic import BaseModel, Field, field_validator

# Catálogo de áreas de análise. O Planner escolhe entre elas; as consultas padrão
# servem de fallback caso o Planner falhe (degradação graciosa).
AREAS: dict[str, dict[str, object]] = {
    "habilitacao_juridica": {
        "descricao": "Documentos de habilitação jurídica (ato constitutivo, registro).",
        "consultas": ["habilitação jurídica documentos ato constitutivo contrato social"],
    },
    "habilitacao_fiscal_trabalhista": {
        "descricao": "Regularidade fiscal, social e trabalhista (CNDs, FGTS, CNDT).",
        "consultas": ["regularidade fiscal trabalhista certidão FGTS CNDT"],
    },
    "qualificacao_tecnica": {
        "descricao": "Atestados de capacidade técnica, quantitativos mínimos, visita técnica.",
        "consultas": ["qualificação técnica atestado capacidade quantitativo", "visita técnica obrigatória vistoria"],
    },
    "qualificacao_economica": {
        "descricao": "Balanço, índices contábeis, capital social / patrimônio líquido mínimo.",
        "consultas": ["qualificação econômico-financeira balanço índices capital social patrimônio líquido"],
    },
    "prazos_e_cronograma": {
        "descricao": "Datas da sessão, impugnação, esclarecimentos, recursos, entrega e vigência.",
        "consultas": ["data sessão pública abertura propostas", "prazo impugnação esclarecimento recurso"],
    },
    "garantias_e_penalidades": {
        "descricao": "Garantia de proposta/contratual, multas, sanções.",
        "consultas": ["garantia contratual percentual", "multa sanções penalidades impedimento"],
    },
    "pagamento_e_reajuste": {
        "descricao": "Prazo e condições de pagamento, reajuste, medição.",
        "consultas": ["pagamento prazo nota fiscal", "reajuste índice periodicidade"],
    },
    "objeto_e_especificacoes": {
        "descricao": "Objeto, especificações técnicas, exigência de marca, risco de direcionamento.",
        "consultas": ["especificação técnica marca modelo exclusivo", "objeto da licitação quantidade"],
    },
    "participacao_me_epp": {
        "descricao": "Tratamento diferenciado a ME/EPP, consórcios, vedações à participação.",
        "consultas": ["microempresa empresa de pequeno porte participação consórcio vedação"],
    },
}

SEVERIDADES = ["baixa", "media", "alta", "critica"]
PROBABILIDADES = ["baixa", "media", "alta"]


def _norm(value: str | None, allowed: list[str], default: str) -> str:
    if not value:
        return default
    v = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower().strip()
    return v if v in allowed else default


def normalize_area(area: str | None) -> str:
    if not area:
        return "objeto_e_especificacoes"
    a = unicodedata.normalize("NFKD", area).encode("ascii", "ignore").decode().lower().strip().replace(" ", "_")
    if a in AREAS:
        return a
    for key in AREAS:  # tolera "qualificacao tecnica", "tecnica", etc.
        if a in key or key in a:
            return key
    return "objeto_e_especificacoes"


# ------------------------------ Planner ------------------------------

class Task(BaseModel):
    id: str = Field(description="Identificador curto, ex.: T1")
    area: str = Field(description=f"Uma de: {', '.join(AREAS)}")
    objetivo: str = Field(description="O que o worker deve verificar, em 1 frase")
    consultas: list[str] = Field(default_factory=list, description="1 a 3 consultas de busca")
    followup: bool = False

    @field_validator("area")
    @classmethod
    def _area(cls, v: str) -> str:
        return normalize_area(v)


class Plan(BaseModel):
    tasks: list[Task] = Field(description="Entre 4 e 9 tarefas, sem sobreposição")


# ------------------------------ Triagem ------------------------------

class Triage(BaseModel):
    score: int = Field(description="Aderência do edital ao perfil da empresa, 0 a 100")
    aderente: bool = Field(description="Vale a análise completa?")
    motivos: list[str] = Field(default_factory=list, description="Até 4 motivos curtos")


# ------------------------------ Worker ------------------------------

class Requisito(BaseModel):
    descricao: str
    documento: str | None = Field(default=None, description="Documento a apresentar, se houver")
    citacao: str | None = Field(default=None, description="Referência ao trecho, ex.: C12")


class Risco(BaseModel):
    titulo: str
    descricao: str
    trecho: str | None = Field(default=None, description="Citação curta do edital")
    fundamento_legal: str | None = Field(default=None, description="Ex.: Lei 14.133, art. 67")
    severidade: str = Field(default="media", description="baixa | media | alta | critica")
    probabilidade: str = Field(default="media", description="baixa | media | alta")
    recomendacao: str | None = None

    @field_validator("severidade")
    @classmethod
    def _sev(cls, v: str) -> str:
        return _norm(v, SEVERIDADES, "media")

    @field_validator("probabilidade")
    @classmethod
    def _prob(cls, v: str) -> str:
        return _norm(v, PROBABILIDADES, "media")


class Prazo(BaseModel):
    evento: str
    data: str | None = Field(default=None, description="AAAA-MM-DD, se explícita no edital")
    hora: str | None = Field(default=None, description="HH:MM, se houver")
    descricao: str | None = Field(default=None, description="Regra do prazo, ex.: 3 dias úteis antes da sessão")


STATUS_ATENDIMENTO = ["atende", "parcial", "nao_atende", "sem_informacao"]


class Atendimento(BaseModel):
    """Gap analysis: a empresa atende a esta exigência do edital?
    O LLM extrai os números; quando ambos existem, o código decide (ver nodes.apply_gap_rules)."""

    requisito: str
    status: str = Field(default="sem_informacao", description="atende | parcial | nao_atende | sem_informacao")
    valor_exigido: float | None = Field(default=None, description="Número exigido pelo edital, se houver")
    valor_empresa: float | None = Field(default=None, description="Número que a empresa possui, se houver")
    unidade: str | None = Field(default=None, description="Ex.: m², R$, índice, meses")
    evidencia: str | None = Field(default=None, description="Documento da empresa que comprova, ex.: C52")
    acao: str | None = Field(default=None, description="O que fazer: providenciar, renovar, impugnar...")

    @field_validator("status")
    @classmethod
    def _status(cls, v: str) -> str:
        return _norm(v.replace(" ", "_") if v else v, STATUS_ATENDIMENTO, "sem_informacao")


class TaskResult(BaseModel):
    task_id: str = ""
    area: str = ""
    resumo: str = Field(description="Conclusão em até 2 frases")
    requisitos: list[Requisito] = Field(default_factory=list)
    riscos: list[Risco] = Field(default_factory=list)
    prazos: list[Prazo] = Field(default_factory=list)
    atendimento: list[Atendimento] = Field(
        default_factory=list, description="A empresa atende às exigências desta área? (no máximo 6)"
    )
    lacunas: list[str] = Field(
        default_factory=list,
        description="Informações necessárias que NÃO estavam no contexto (no máximo 2)",
    )
    fontes: list[int] = Field(default_factory=list)
    from_cache: bool = False
