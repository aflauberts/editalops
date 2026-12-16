"""UI Streamlit — cliente fino da API."""

from __future__ import annotations

import os
import time

import pandas as pd
import requests
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8000")
SEV_ORDER = ["critica", "alta", "media", "baixa"]
PROB_ORDER = ["baixa", "media", "alta"]
SEV_ICON = {"critica": "🟥", "alta": "🟧", "media": "🟨", "baixa": "🟩"}

st.set_page_config(page_title="EditalOps", page_icon="📑", layout="wide")


def api(method: str, path: str, **kw):
    r = requests.request(method, f"{API}{path}", timeout=120, **kw)
    r.raise_for_status()
    return r.json() if "json" in r.headers.get("content-type", "") else r.text


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.title("📑 EditalOps")
    st.caption("Plan-and-Execute + Map-Reduce · RAG híbrido em pgvector")

    with st.expander("➕ Ingerir documento", expanded=False):
        up = st.file_uploader("Edital (PDF, MD ou TXT)", type=["pdf", "md", "txt"])
        coll = st.radio("Coleção", ["edital", "legislacao"], horizontal=True)
        if up and st.button("Enviar", use_container_width=True):
            res = api("POST", "/documents", files={"file": (up.name, up.getvalue())}, data={"collection": coll})
            st.success(f"Documento {res['document_id']}: {res['status']}")

    try:
        docs = api("GET", "/documents")
    except requests.RequestException as err:
        st.error(f"API indisponível em {API}: {err}")
        st.stop()

    editais = [d for d in docs if d["collection"] == "edital"]
    if not editais:
        st.info("Nenhum edital. Rode `make seed` ou envie um arquivo.")
        st.stop()
    labels = {f"#{d['id']} · {d['title']} ({d['status']}, {d['chunks']} chunks)": d for d in editais}
    doc = labels[st.selectbox("Edital", list(labels))]
    if st.button("🔄 Atualizar"):
        st.rerun()

meta = doc.get("metadata") or {}
st.header(doc["title"])
cols = st.columns(4)
cols[0].metric("Órgão", meta.get("orgao", "—"))
cols[1].metric("Modalidade", meta.get("modalidade", "—"))
cols[2].metric("Abertura", meta.get("data_abertura", "—"))
cols[3].metric("Valor estimado", meta.get("valor_estimado", "—"))
if doc.get("summary"):
    st.caption(doc["summary"])

tab_an, tab_ask, tab_search = st.tabs(["🧠 Análise", "💬 Perguntar", "🔎 Busca (comparar modos)"])

# ------------------------------------------------------------------ análise
with tab_an:
    c1, c2 = st.columns([1, 3])
    use_cache = c1.toggle("Usar cache semântico", value=True)
    if c1.button("▶ Analisar edital", type="primary", disabled=doc["status"] != "ready"):
        res = api("POST", "/analyses", json={"document_id": doc["id"], "use_cache": use_cache})
        st.session_state["analysis_id"] = res["analysis_id"]

    aid = st.session_state.get("analysis_id")
    if aid:
        box = c2.empty()
        while True:
            a = api("GET", f"/analyses/{aid}")
            box.info(f"**{a['status']}** — {a.get('progress') or ''}")
            if a["status"] in ("done", "error"):
                break
            time.sleep(2)
        if a["status"] == "error":
            st.error(a.get("error"))
            if st.button("↻ Retomar do último checkpoint"):
                api("POST", f"/analyses/{aid}/resume")
                st.rerun()
        else:
            rep = a["report"]
            st.subheader("Resumo executivo")
            st.write(rep["resumo_executivo"])

            st.subheader("Matriz de riscos")
            riscos = rep.get("riscos", [])
            if riscos:
                df = pd.DataFrame(riscos)
                matrix = (
                    pd.crosstab(pd.Categorical(df["severidade"], SEV_ORDER),
                                pd.Categorical(df["probabilidade"], PROB_ORDER), dropna=False)
                    .rename_axis(index="severidade", columns="probabilidade")
                )
                m1, m2 = st.columns([1, 2])
                m1.dataframe(matrix, use_container_width=True)
                df["sev"] = df["severidade"].map(lambda s: f"{SEV_ICON.get(s, '')} {s}")
                m2.dataframe(df[["sev", "probabilidade", "titulo", "fundamento_legal", "area"]],
                             use_container_width=True, hide_index=True)
                for r in riscos:
                    with st.expander(f"{SEV_ICON.get(r['severidade'], '')} {r['titulo']}"):
                        st.write(r["descricao"])
                        if r.get("trecho"):
                            st.markdown(f"> {r['trecho']}")
                        st.markdown(f"**Fundamento:** {r.get('fundamento_legal') or '—'}  \n"
                                    f"**Recomendação:** {r.get('recomendacao') or '—'}")

            col_left, col_right = st.columns(2)
            with col_left:
                st.subheader("Checklist de habilitação")
                for item in rep.get("checklist", []):
                    st.checkbox(f"{item['descricao']}" + (f" — *{item['documento']}*" if item.get("documento") else ""),
                                key=f"chk-{aid}-{item['descricao'][:40]}")
            with col_right:
                st.subheader("Prazos")
                st.dataframe(pd.DataFrame(rep.get("prazos", [])), use_container_width=True, hide_index=True)
                d1, d2 = st.columns(2)
                d1.download_button("📅 Calendário (.ics)", api("GET", f"/analyses/{aid}/prazos.ics"),
                                   file_name=f"prazos-{aid}.ics")
                d2.download_button("⬇ Relatório (.csv)", api("GET", f"/analyses/{aid}/relatorio.csv"),
                                   file_name=f"relatorio-{aid}.csv")

            st.subheader("Economia de tokens")
            uso = a.get("uso", {})
            tot = uso.get("total", {})
            k = st.columns(5)
            k[0].metric("Chamadas LLM", tot.get("chamadas", 0))
            k[1].metric("Cache hits", tot.get("cache_hits", 0))
            k[2].metric("Tokens entrada", f"{tot.get('prompt_tokens', 0):,}".replace(",", "."))
            k[3].metric("Tokens cacheados", f"{tot.get('cached_tokens', 0):,}".replace(",", "."))
            k[4].metric("Custo (USD)", f"{tot.get('custo_usd', 0):.4f}")
            if uso.get("por_agente"):
                ua = pd.DataFrame(uso["por_agente"]).set_index("agente")
                st.bar_chart(ua[["prompt_tokens", "completion_tokens"]])
                st.dataframe(ua, use_container_width=True)

            with st.expander("Plano executado (tarefas)"):
                st.dataframe(pd.DataFrame(rep.get("execucoes", [])), hide_index=True)
                st.json(rep.get("tarefas", []), expanded=False)
            if rep.get("lacunas_restantes"):
                with st.expander("Lacunas não resolvidas"):
                    st.dataframe(pd.DataFrame(rep["lacunas_restantes"]), hide_index=True)

# ------------------------------------------------------------------ perguntas
with tab_ask:
    q = st.text_input("Pergunte sobre o edital", placeholder="Qual o prazo para impugnação?")
    scope_doc = st.checkbox("Restringir a este edital", value=True)
    if q:
        res = api("POST", "/ask", json={"question": q, "document_id": doc["id"] if scope_doc else None})
        if res.get("cached"):
            st.success(f"⚡ Cache semântico (similaridade {res['similarity']:.3f} com: “{res['similar_to']}”) — 0 tokens")
        st.markdown(res["answer"])
        for s in res.get("sources", []):
            st.caption(f"[C{s['id']}] {s['title']} — {s.get('section') or ''}: {s['excerpt'][:160]}…")

# ------------------------------------------------------------------ busca
with tab_search:
    sq = st.text_input("Consulta", value="atestado de capacidade técnica quantitativo mínimo")
    if sq:
        cols = st.columns(3)
        for col, mode in zip(cols, ["vector", "text", "hybrid"], strict=True):
            col.markdown(f"**{mode}**")
            for i, row in enumerate(api("GET", "/search", params={"q": sq, "mode": mode,
                                                                  "document_id": doc["id"]}), 1):
                col.caption(f"{i}. [C{row['id']}] {row.get('section') or ''}")
                col.write(row["content"][:220] + "…")
