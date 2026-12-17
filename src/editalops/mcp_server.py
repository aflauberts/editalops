"""Servidor MCP (stdio): expõe o EditalOps como ferramentas para qualquer cliente MCP
(Claude Desktop, Claude Code, IDEs...).

Uso:  docker compose exec -T api python -m editalops.mcp_server
"""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from editalops import company, exporters, services
from editalops.rag.search import search

mcp = FastMCP("editalops")


@mcp.tool()
def listar_editais() -> str:
    """Lista os editais ingeridos (id, título, status, metadados)."""
    docs = services.list_documents("edital")
    return json.dumps(
        [{"id": d["id"], "titulo": d["title"], "status": d["status"], "metadata": d["metadata"]} for d in docs],
        ensure_ascii=False, default=str,
    )


@mcp.tool()
def buscar_trechos(consulta: str, document_id: int | None = None, top_k: int = 5) -> str:
    """Busca híbrida (vetorial + textual) em editais e legislação. Retorna trechos citáveis."""
    rows = search(consulta, top_k=top_k, document_id=document_id)
    return json.dumps(
        [{"id": r["id"], "titulo": r["title"], "secao": r["section"], "texto": r["content"]} for r in rows],
        ensure_ascii=False,
    )


@mcp.tool()
def perguntar(pergunta: str, document_id: int | None = None) -> str:
    """Responde uma pergunta sobre um edital com RAG + cache semântico, citando as fontes."""
    return json.dumps(services.ask(pergunta, document_id), ensure_ascii=False, default=str)


@mcp.tool()
def analisar_edital(document_id: int) -> str:
    """Executa a análise completa (Plan-and-Execute + Map-Reduce). Pode levar alguns minutos com modelos locais."""
    analysis_id = services.create_analysis(document_id)
    report = services.run_analysis(analysis_id, document_id)
    return json.dumps({"analysis_id": analysis_id, **report}, ensure_ascii=False, default=str)


@mcp.tool()
def exportar_prazos_ics(analysis_id: str) -> str:
    """Gera o conteúdo .ics (calendário) com os prazos de uma análise concluída."""
    a = services.get_analysis(analysis_id)
    if not a or not a.get("report"):
        return "Análise não encontrada ou não concluída."
    return exporters.prazos_to_ics(a["report"].get("prazos", []))


@mcp.tool()
def exportar_relatorio_csv(analysis_id: str) -> str:
    """Gera CSV (separador ;) com riscos, checklist e prazos de uma análise concluída."""
    a = services.get_analysis(analysis_id)
    if not a or not a.get("report"):
        return "Análise não encontrada ou não concluída."
    return exporters.report_to_csv(a["report"])


@mcp.tool()
def ver_perfil_empresa() -> str:
    """Mostra o perfil cadastrado da empresa licitante (área, regiões, porte, capital, índices, preferências)."""
    profile = company.get_profile()
    return profile.model_dump_json() if profile else "Perfil não cadastrado."


@mcp.tool()
def registrar_feedback(titulo_risco: str, decisao: str, comentario: str | None = None) -> str:
    """Ensina uma preferência: decisao='ignorar' tira riscos parecidos das próximas análises;
    decisao='relevante' os marca como confirmados."""
    if decisao not in ("ignorar", "relevante"):
        return "decisao deve ser 'ignorar' ou 'relevante'"
    return f"feedback #{company.add_feedback(titulo_risco, decisao, comment=comentario)} registrado"


if __name__ == "__main__":
    mcp.run()
