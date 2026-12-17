"""Ingestão: leitura → perfil do documento → chunking → Contextual Retrieval → embeddings → Postgres.

Contextual Retrieval: cada chunk recebe 1–2 frases que o situam no documento
("Este trecho trata dos requisitos de qualificação técnica do Pregão 42/2026...").
O contexto é indexado junto (vetor e full-text), o que reduz falhas de recuperação
de chunks ambíguos. O perfil do documento vai no system prompt — prefixo idêntico
em todas as chamadas, aproveitado por prompt caching.
"""

from __future__ import annotations

import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from editalops.config import get_settings
from editalops.db import get_pool
from editalops.llm import Trace, chat, embed, structured
from editalops.rag.chunking import chunk_text

log = logging.getLogger(__name__)


class DocumentProfile(BaseModel):
    resumo: str = Field(description="Resumo do documento em até 5 frases")
    orgao: str | None = Field(default=None, description="Órgão/entidade responsável")
    modalidade: str | None = Field(default=None, description="Ex.: pregão eletrônico, concorrência")
    numero: str | None = Field(default=None, description="Número do edital/processo")
    objeto: str | None = Field(default=None, description="Objeto da contratação, curto")
    valor_estimado: str | None = None
    data_abertura: str | None = Field(default=None, description="Data da sessão pública, AAAA-MM-DD")


def read_document(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    return path.read_text(encoding="utf-8")


def _profile(text: str, collection: str, title: str) -> DocumentProfile:
    if collection == "legislacao":
        return DocumentProfile(resumo=f"{title}: base de conhecimento legal de referência.")
    if collection == "empresa":
        return DocumentProfile(resumo=f"{title}: documento da própria empresa licitante (atestados, "
                                      "balanços, certidões), usado na gap analysis.")
    head = text[:8000]  # economia: metadados e resumo saem do início do edital
    return structured(
        Trace("ingest:profile"),
        get_settings().model_small,
        [
            {"role": "system", "content": "Você extrai metadados de editais de licitação brasileiros. Seja factual."},
            {"role": "user", "content": f"Edital (início):\n\n{head}"},
        ],
        DocumentProfile,
        max_tokens=600,
    )


def _contextualize(profile: DocumentProfile, title: str, section: str, content: str) -> str:
    system = (
        "Você escreve contexto curto para indexação de busca.\n"
        f"<documento titulo=\"{title}\">\n{profile.model_dump_json(exclude_none=True)}\n</documento>"
    )
    user = (
        f"<trecho secao=\"{section}\">\n{content}\n</trecho>\n"
        "Escreva 1 a 2 frases situando este trecho no documento (assunto, seção, para que serve). "
        "Responda apenas com o contexto."
    )
    result = chat(
        Trace("ingest:contextualize"),
        get_settings().model_small,
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=120,
    )
    return result.text.strip()


def register_document(text: str, title: str, collection: str, force: bool = False) -> tuple[int, bool]:
    """Cria o registro do documento. Retorna (id, precisa_processar).
    Ingestão idempotente: o mesmo conteúdo (hash) não é reprocessado."""
    content_hash = hashlib.sha256(f"{collection}:{text}".encode()).hexdigest()
    with get_pool().connection() as conn:
        existing = conn.execute(
            "SELECT id, status FROM documents WHERE content_hash = %s", (content_hash,)
        ).fetchone()
        if existing and not force and existing["status"] in ("ready", "processing"):
            return existing["id"], False
        if existing:
            conn.execute("DELETE FROM documents WHERE id = %s", (existing["id"],))
        doc_id = conn.execute(
            "INSERT INTO documents (title, collection, content_hash) VALUES (%s, %s, %s) RETURNING id",
            (title, collection, content_hash),
        ).fetchone()["id"]
    return doc_id, True


def process_document(
    doc_id: int, text: str, title: str, collection: str, extra_metadata: dict | None = None
) -> None:
    settings = get_settings()
    pool = get_pool()
    try:
        profile = _profile(text, collection, title)
        metadata = {k: v for k, v in profile.model_dump().items() if k != "resumo" and v}
        metadata.update(extra_metadata or {})

        chunks = chunk_text(text, settings.chunk_size, settings.chunk_overlap)
        log.info("doc %s: %d chunks", doc_id, len(chunks))

        if settings.contextual_retrieval:
            with ThreadPoolExecutor(max_workers=4) as executor:
                contexts = list(executor.map(
                    lambda c: _contextualize(profile, title, c.section, c.content), chunks
                ))
        else:
            contexts = [None] * len(chunks)

        vectors = embed([
            f"{ctx or ''}\n{c.section}\n{c.content}".strip()
            for c, ctx in zip(chunks, contexts, strict=True)
        ])

        # metadados filtráveis replicados no chunk (filtro + vetor na mesma query)
        chunk_meta = {k: metadata[k] for k in ("orgao", "modalidade", "esfera", "ano") if k in metadata}
        with pool.connection() as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO chunks (document_id, collection, ord, section, content, context, metadata, embedding)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    [
                        (doc_id, collection, c.ord, c.section, c.content, ctx, Jsonb(chunk_meta), vec)
                        for c, ctx, vec in zip(chunks, contexts, vectors, strict=True)
                    ],
                )
            conn.execute(
                "UPDATE documents SET status = 'ready', summary = %s, metadata = %s WHERE id = %s",
                (profile.resumo, Jsonb(metadata), doc_id),
            )
    except Exception as err:
        log.exception("falha na ingestão do documento %s", doc_id)
        with pool.connection() as conn:
            conn.execute("UPDATE documents SET status = 'error', error = %s WHERE id = %s", (str(err), doc_id))
        raise


def ingest_text(
    text: str,
    title: str,
    collection: str = "edital",
    extra_metadata: dict | None = None,
    force: bool = False,
) -> int:
    doc_id, needs_processing = register_document(text, title, collection, force)
    if needs_processing:
        process_document(doc_id, text, title, collection, extra_metadata)
    else:
        log.info("documento já ingerido (id=%s) — pulando", doc_id)
    return doc_id


def ingest_file(path: Path, collection: str = "edital", title: str | None = None, **kwargs) -> int:
    return ingest_text(read_document(path), title or path.stem, collection, **kwargs)
