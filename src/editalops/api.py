"""API HTTP (FastAPI). Documentação interativa em http://localhost:8000/docs"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from editalops import company, exporters, services
from editalops.db import init_schema
from editalops.rag import ingest
from editalops.rag.search import search

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_schema()
    services.get_graph()  # cria tabelas de checkpoint e compila o grafo
    yield


app = FastAPI(title="EditalOps", version="0.1.0", lifespan=lifespan,
              description="Análise agêntica de editais: Plan-and-Execute + Map-Reduce com RAG híbrido.")


@app.get("/health")
def health():
    return {"status": "ok"}


# ------------------------------------------------------------------ documentos

@app.post("/documents", status_code=202)
async def upload_document(
    background: BackgroundTasks,
    file: UploadFile,
    collection: Literal["edital", "legislacao", "empresa"] = Form("edital"),
    title: str | None = Form(None),
):
    raw = await file.read()
    suffix = Path(file.filename or "doc.txt").suffix.lower()
    if suffix == ".pdf":
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(raw)
        text = ingest.read_document(Path(tmp.name))
    else:
        text = raw.decode("utf-8", errors="ignore")
    if not text.strip():
        raise HTTPException(422, "documento sem texto extraível (PDF escaneado precisa de OCR)")
    doc_title = title or Path(file.filename or "documento").stem
    doc_id, needs = ingest.register_document(text, doc_title, collection)
    if needs:
        background.add_task(ingest.process_document, doc_id, text, doc_title, collection)
    return {"document_id": doc_id, "status": "processing" if needs else "already_ingested"}


@app.get("/documents")
def documents(collection: str | None = None):
    return services.list_documents(collection)


# ------------------------------------------------------------------ análises

class AnalysisRequest(BaseModel):
    document_id: int
    use_cache: bool = True
    force: bool = False  # analisa mesmo se a triagem reprovar o edital


@app.post("/analyses", status_code=202)
def start_analysis(req: AnalysisRequest, background: BackgroundTasks):
    try:
        analysis_id = services.create_analysis(req.document_id)
    except ValueError as err:
        raise HTTPException(409, str(err)) from err
    background.add_task(_safe_run, analysis_id, req.document_id, req.use_cache, False, req.force)
    return {"analysis_id": analysis_id, "status": "queued"}


@app.post("/analyses/{analysis_id}/resume", status_code=202)
def resume_analysis(analysis_id: str, background: BackgroundTasks):
    """Retoma uma análise interrompida a partir do último checkpoint (execução durável)."""
    if not services.get_analysis(analysis_id):
        raise HTTPException(404, "análise não encontrada")
    background.add_task(_safe_run, analysis_id, None, True, True, False)
    return {"analysis_id": analysis_id, "status": "resuming"}


def _safe_run(analysis_id: str, document_id: int | None, use_cache: bool, resume: bool = False,
              force: bool = False):
    try:
        services.run_analysis(analysis_id, document_id, use_cache, resume, force)
    except Exception:
        pass  # erro já registrado em analyses.error


@app.get("/analyses/{analysis_id}")
def analysis(analysis_id: str):
    row = services.get_analysis(analysis_id)
    if not row:
        raise HTTPException(404, "análise não encontrada")
    return row


def _report(analysis_id: str) -> dict:
    row = services.get_analysis(analysis_id)
    if not row or not row.get("report"):
        raise HTTPException(404, "relatório ainda não disponível")
    return row["report"]


@app.get("/analyses/{analysis_id}/prazos.ics", response_class=PlainTextResponse)
def export_ics(analysis_id: str):
    report = _report(analysis_id)
    name = report.get("edital", {}).get("numero") or "Edital"
    return PlainTextResponse(exporters.prazos_to_ics(report.get("prazos", []), f"Prazos {name}"),
                             media_type="text/calendar")


@app.get("/analyses/{analysis_id}/relatorio.csv", response_class=PlainTextResponse)
def export_csv(analysis_id: str):
    return PlainTextResponse(exporters.report_to_csv(_report(analysis_id)), media_type="text/csv")


# ------------------------------------------------------------------ empresa (personalização)

@app.get("/company/profile")
def get_company_profile():
    profile = company.get_profile()
    if profile is None:
        raise HTTPException(404, "perfil não cadastrado")
    return profile


@app.put("/company/profile")
def put_company_profile(profile: company.CompanyProfile):
    """Cria ou atualiza o perfil. Muda a 'versão da empresa' → o cache de análises antigas deixa de valer."""
    company.save_profile(profile)
    return profile


class FeedbackRequest(BaseModel):
    risk_title: str
    decision: Literal["relevante", "ignorar"]
    area: str | None = None
    comment: str | None = None
    analysis_id: str | None = None


@app.post("/feedback", status_code=201)
def add_feedback(req: FeedbackRequest):
    """Memória de longo prazo: a decisão vale para riscos parecidos nas próximas análises."""
    fid = company.add_feedback(req.risk_title, req.decision, req.area, req.comment, req.analysis_id)
    return {"id": fid}


@app.get("/feedback")
def list_feedback():
    return company.list_feedback()


@app.delete("/feedback/{feedback_id}", status_code=204)
def delete_feedback(feedback_id: int):
    company.delete_feedback(feedback_id)


# ------------------------------------------------------------------ busca e Q&A

class AskRequest(BaseModel):
    question: str
    document_id: int | None = None
    use_cache: bool = True


@app.post("/ask")
def ask(req: AskRequest):
    return services.ask(req.question, req.document_id, req.use_cache)


@app.get("/search")
def search_endpoint(q: str, mode: Literal["hybrid", "vector", "text"] = "hybrid",
                    document_id: int | None = None, collection: str | None = None, top_k: int = 5):
    """Compare os modos de recuperação lado a lado."""
    rows = search(q, top_k=top_k, mode=mode, document_id=document_id, collection=collection)
    return [{k: v for k, v in r.items() if k != "embedding"} for r in rows]
