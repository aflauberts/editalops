from __future__ import annotations

import operator
from typing import Annotated, TypedDict


class AnalysisState(TypedDict, total=False):
    analysis_id: str
    document_id: int
    use_cache: bool
    force: bool                                      # analisa mesmo se a triagem reprovar
    profile: str                                     # perfil compacto do edital (vai no system prompt)
    metadata: dict
    company: str                                     # perfil compacto da empresa (system prompt)
    company_version: str                             # entra no escopo do cache semântico
    preferences: list[str]                           # memória de longo prazo (feedback do usuário)
    triage: dict
    plan: list[dict]
    results: Annotated[list[dict], operator.add]     # Map: cada worker anexa seu resultado
    consolidated: dict                               # Reduce
    iteration: int
    asked_gaps: list[str]
    followups: list[dict]
    report: dict


class WorkerState(TypedDict, total=False):
    """Estado privado enviado a cada worker via Send (fan-out)."""

    task: dict
    analysis_id: str
    document_id: int
    profile: str
    company: str
    company_version: str
    preferences: list[str]
    use_cache: bool
