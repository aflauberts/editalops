"""Chunking consciente de estrutura para editais e leis.

1. Divide o texto em seções por cabeçalhos (markdown, "CLÁUSULA", "Art.", itens numerados "5.").
2. Seções grandes são quebradas por parágrafo/frase respeitando chunk_size, com overlap.
Cada chunk carrega o título da seção — o que melhora tanto a busca vetorial quanto a textual.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

HEADING = re.compile(
    r"^(?:"
    r"#{1,6}\s+.+"                                   # markdown
    r"|(?:CL[ÁA]USULA|CAP[ÍI]TULO|SE[ÇC][ÃA]O|ANEXO|T[ÍI]TULO)\b.*"  # editais/leis
    r"|Art\.\s*\d+.*"                                # artigos de lei
    r"|\d{1,2}\.\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-ZÁÉÍÓÚÂÊÔÃÕÇ\s,/-]{3,}"  # "5. DA HABILITAÇÃO"
    r")\s*$",
    re.MULTILINE,
)


@dataclass
class Chunk:
    ord: int
    section: str
    content: str


def split_sections(text: str) -> list[tuple[str, str]]:
    matches = list(HEADING.finditer(text))
    if not matches:
        return [("", text.strip())]
    sections: list[tuple[str, str]] = []
    preamble = text[: matches[0].start()].strip()
    if preamble:
        sections.append(("Preâmbulo", preamble))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        title = m.group(0).strip().lstrip("#").strip()
        body = text[m.end() : end].strip()
        if body or title:
            sections.append((title, body or title))
    return sections


def _split_long(text: str, size: int, overlap: int) -> list[str]:
    if len(text) <= size:
        return [text]
    units = re.split(r"(?<=\n\n)|(?<=[.;:])\s+", text)
    pieces: list[str] = []
    current = ""
    for unit in units:
        if not unit:
            continue
        if len(current) + len(unit) + 1 > size and current:
            pieces.append(current.strip())
            current = current[-overlap:] if overlap else ""
        if len(unit) > size:  # unidade gigante: corta na marra
            for j in range(0, len(unit), size - overlap):
                pieces.append(unit[j : j + size].strip())
            current = ""
            continue
        current = f"{current} {unit}" if current else unit
    if current.strip():
        pieces.append(current.strip())
    return [p for p in pieces if p]


def chunk_text(text: str, size: int = 1200, overlap: int = 150, min_size: int = 200) -> list[Chunk]:
    text = text.replace("\r\n", "\n")
    chunks: list[Chunk] = []
    buffer_title, buffer = "", ""
    for title, body in split_sections(text):
        # agrupa seções muito pequenas com a seguinte para evitar chunks "órfãos"
        if len(buffer) + len(body) < min_size:
            buffer_title = buffer_title or title
            buffer = f"{buffer}\n{title}\n{body}".strip() if buffer else body
            continue
        if buffer:
            for piece in _split_long(buffer, size, overlap):
                chunks.append(Chunk(len(chunks), buffer_title, piece))
            buffer_title, buffer = "", ""
        for piece in _split_long(body, size, overlap):
            chunks.append(Chunk(len(chunks), title, piece))
    if buffer:
        for piece in _split_long(buffer, size, overlap):
            chunks.append(Chunk(len(chunks), buffer_title, piece))
    return chunks
