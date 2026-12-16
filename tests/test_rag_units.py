from pathlib import Path

from editalops.rag.budget import estimate_tokens, fit_to_budget, format_context
from editalops.rag.chunking import chunk_text, split_sections
from editalops.rag.search import rrf_fuse

SEED = Path(__file__).resolve().parents[1] / "data" / "seed"


def test_split_sections_detects_markdown_and_numbered_headings():
    text = "Preâmbulo do edital.\n## 1. DO OBJETO\nTexto objeto.\n5. DA HABILITAÇÃO\nTexto hab."
    titles = [t for t, _ in split_sections(text)]
    assert titles == ["Preâmbulo", "1. DO OBJETO", "5. DA HABILITAÇÃO"]


def test_chunks_respect_size_and_keep_section():
    text = (SEED / "editais" / "pregao_eletronico_042_2026_vila_esperanca.md").read_text(encoding="utf-8")
    chunks = chunk_text(text, size=600, overlap=80)
    assert len(chunks) > 10
    assert all(len(c.content) <= 600 for c in chunks)
    assert any("Qualificação técnica" in c.section for c in chunks)
    assert [c.ord for c in chunks] == list(range(len(chunks)))
    # a cláusula plantada precisa estar inteira em algum chunk
    assert any("100% (cem por cento)" in c.content for c in chunks)


def test_long_section_is_split_with_overlap():
    body = " ".join(f"Frase número {i} do texto." for i in range(200))
    chunks = chunk_text(f"## Seção\n{body}", size=300, overlap=50)
    assert len(chunks) > 5
    assert all(c.section == "Seção" for c in chunks)


def test_rrf_rewards_agreement_between_rankings():
    fused = rrf_fuse([[1, 2, 3], [3, 1, 4]], k=60)
    ids = [i for i, _ in fused]
    assert ids[0] == 1          # 1º e 2º lugar
    assert ids[1] == 3          # aparece nos dois
    assert set(ids) == {1, 2, 3, 4}


def test_fit_to_budget_stops_before_overflow():
    items = [{"id": i, "content": "x" * 400} for i in range(10)]  # ~100 tokens cada
    kept = fit_to_budget(items, budget=350)
    assert len(kept) == 3
    assert estimate_tokens("abcd" * 10) == 10


def test_format_context_produces_citable_blocks():
    out = format_context([{"id": 7, "title": "edital", "section": "5.3", "content": "texto"}])
    assert out.startswith("[C7] (edital — 5.3)")
