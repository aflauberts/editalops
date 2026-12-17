"""Personalização: perfil estruturado da empresa e memória de preferências.

Três tipos de conhecimento sobre a empresa, cada um no lugar certo:
- Perfil estruturado (este módulo)      → tabela + system prompt (pequeno, sempre relevante)
- Documentos (atestados, balanços...)   → RAG, coleção "empresa"
- Preferências aprendidas (feedback)    → memória vetorial (feedback_memory)
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from editalops.config import get_settings
from editalops.db import get_pool


class Indices(BaseModel):
    liquidez_geral: float | None = None
    solvencia_geral: float | None = None
    liquidez_corrente: float | None = None
    rentabilidade_pl: float | None = Field(default=None, description="Lucro líquido / PL, ex.: 0.09 = 9%")


class CompanyProfile(BaseModel):
    razao_social: str
    porte: str = Field(default="demais", description="ME | EPP | demais")
    areas_atuacao: list[str] = Field(default_factory=list)
    cnaes: list[str] = Field(default_factory=list)
    regioes_atendidas: list[str] = Field(default_factory=list)
    modalidades_interesse: list[str] = Field(default_factory=list)
    valor_min: float | None = Field(default=None, description="Menor valor estimado de interesse (R$)")
    valor_max: float | None = Field(default=None, description="Maior valor estimado que a empresa suporta (R$)")
    capital_social: float | None = None
    patrimonio_liquido: float | None = None
    indices: Indices = Field(default_factory=Indices)
    equipe: dict[str, int] = Field(default_factory=dict)
    preferencias: list[str] = Field(default_factory=list, description="Regras de negócio em texto livre")


# ------------------------------------------------------------------ perfil

def load_yaml(path: Path) -> CompanyProfile:
    return CompanyProfile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def save_profile(profile: CompanyProfile) -> None:
    with get_pool().connection() as conn:
        conn.execute(
            """INSERT INTO company_profile (id, data) VALUES (1, %s)
               ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()""",
            (Jsonb(profile.model_dump()),),
        )


def get_profile() -> CompanyProfile | None:
    with get_pool().connection() as conn:
        row = conn.execute("SELECT data FROM company_profile WHERE id = 1").fetchone()
    return CompanyProfile.model_validate(row["data"]) if row else None


def profile_prompt(profile: CompanyProfile | None) -> str:
    """Versão compacta para o system prompt (só campos preenchidos)."""
    if profile is None:
        return "(perfil da empresa não cadastrado: analise sob a ótica de um licitante genérico)"
    data = profile.model_dump(exclude_none=True, exclude_defaults=True)
    return json.dumps(data, ensure_ascii=False)


def company_version(profile: CompanyProfile | None) -> str:
    """Muda quando o perfil ou os documentos da empresa mudam — entra no escopo do
    cache semântico, para não reaproveitar análises feitas com dados antigos."""
    with get_pool().connection() as conn:
        row = conn.execute(
            "SELECT coalesce(max(id), 0) AS last, count(*) AS n FROM documents WHERE collection = 'empresa'"
        ).fetchone()
    raw = f"{profile.model_dump_json() if profile else ''}|{row['last']}|{row['n']}"
    return hashlib.sha256(raw.encode()).hexdigest()[:10]


_BRL = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?")


def parse_brl(text: str | None) -> float | None:
    """'R$ 4.800.000,00' → 4800000.0 ; '4,8 milhões' → 4800000.0"""
    if not text:
        return None
    t = text.lower()
    mult = 1_000_000 if "milh" in t else 1_000 if re.search(r"\bmil\b", t) else 1
    m = _BRL.search(t)
    if not m:
        return None
    inteiro, dec = m.group(1).replace(".", ""), m.group(2) or "0"
    return float(f"{inteiro}.{dec}") * mult


def brl(valor: float) -> str:
    """4800000.0 → 'R$ 4.800.000'"""
    return "R$ " + f"{valor:,.0f}".replace(",", ".")


def hard_checks(profile: CompanyProfile | None, edital_meta: dict[str, Any]) -> list[str]:
    """Regras determinísticas de triagem (sem LLM): bloqueios objetivos."""
    if profile is None:
        return []
    problems = []
    valor = parse_brl(edital_meta.get("valor_estimado"))
    if valor is not None:
        if profile.valor_max and valor > profile.valor_max:
            problems.append(f"Valor estimado {brl(valor)} acima do máximo de interesse ({brl(profile.valor_max)})")
        if profile.valor_min and valor < profile.valor_min:
            problems.append(f"Valor estimado {brl(valor)} abaixo do mínimo de interesse ({brl(profile.valor_min)})")
    return problems


# ------------------------------------------------------------------ memória de preferências

def add_feedback(risk_title: str, decision: str, area: str | None = None, comment: str | None = None,
                 analysis_id: str | None = None) -> int:
    from editalops.llm import embed_one

    # Indexa só o título: é com títulos de risco que a busca compara (match_feedback).
    # O comentário é metadado — misturá-lo ao vetor reduziria a similaridade.
    vec = embed_one(risk_title)
    with get_pool().connection() as conn:
        return conn.execute(
            """INSERT INTO feedback_memory (analysis_id, area, risk_title, decision, comment, embedding)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
            (analysis_id, area, risk_title, decision, comment, vec),
        ).fetchone()["id"]


def list_feedback() -> list[dict]:
    with get_pool().connection() as conn:
        rows = conn.execute(
            "SELECT id, area, risk_title, decision, comment, created_at FROM feedback_memory ORDER BY id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def delete_feedback(feedback_id: int) -> None:
    with get_pool().connection() as conn:
        conn.execute("DELETE FROM feedback_memory WHERE id = %s", (feedback_id,))


def match_feedback(risk_title: str) -> dict | None:
    """Decisão anterior mais parecida com este risco, se acima do limiar."""
    from editalops.llm import embed_one

    with get_pool().connection() as conn:
        if not conn.execute("SELECT 1 FROM feedback_memory LIMIT 1").fetchone():
            return None  # memória vazia: nem gasta embedding
        row = conn.execute(
            """SELECT risk_title, decision, comment, 1 - (embedding <=> %(e)s) AS similarity
               FROM feedback_memory ORDER BY embedding <=> %(e)s LIMIT 1""",
            {"e": embed_one(risk_title)},
        ).fetchone()
    if row and row["similarity"] >= get_settings().feedback_threshold:
        return {**row, "similarity": float(row["similarity"])}
    return None


def learned_preferences(limit: int = 8) -> list[str]:
    """Últimas decisões 'ignorar' com comentário, em texto para o prompt."""
    with get_pool().connection() as conn:
        rows = conn.execute(
            """SELECT risk_title, comment FROM feedback_memory
               WHERE decision = 'ignorar' ORDER BY id DESC LIMIT %s""",
            (limit,),
        ).fetchall()
    return [f"Desconsiderar: {r['risk_title']}" + (f" ({r['comment']})" if r["comment"] else "") for r in rows]
