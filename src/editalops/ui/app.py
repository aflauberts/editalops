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
GAP_ICON = {"atende": "✅", "parcial": "🟡", "nao_atende": "❌", "sem_informacao": "❔"}

st.set_page_config(page_title="EditalOps", page_icon="📑", layout="wide")


def api(method: str, path: str, **kw):
    r = requests.request(method, f"{API}{path}", timeout=120, **kw)
    r.raise_for_status()
    if r.status_code == 204:
        return None
    return r.json() if "json" in r.headers.get("content-type", "") else r.text


def _lines(text: str) -> list[str]:
    return [x.strip() for x in text.replace(",", "\n").splitlines() if x.strip()]


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.title("📑 EditalOps")
    st.caption("Plan-and-Execute + Map-Reduce · RAG híbrido em pgvector")

    with st.expander("➕ Ingerir documento", expanded=False):
        up = st.file_uploader("Arquivo (PDF, MD ou TXT)", type=["pdf", "md", "txt"])
        coll = st.radio("Coleção", ["edital", "legislacao", "empresa"], horizontal=True,
                        help="empresa = atestados, balanços, certidões da sua empresa (usados na gap analysis)")
        if up and st.button("Enviar", use_container_width=True):
            res = api("POST", "/documents", files={"file": (up.name, up.getvalue())}, data={"collection": coll})
            st.success(f"Documento {res['document_id']}: {res['status']}")

    try:
        docs = api("GET", "/documents")
    except requests.RequestException as err:
        st.error(f"API indisponível em {API}: {err}")
        st.stop()

    editais = [d for d in docs if d["collection"] == "edital"]
    doc = None
    if editais:
        labels = {f"#{d['id']} · {d['title']} ({d['status']}, {d['chunks']} chunks)": d for d in editais}
        doc = labels[st.selectbox("Edital", list(labels))]
    else:
        st.info("Nenhum edital. Rode `editalops seed` ou envie um arquivo.")
    if st.button("🔄 Atualizar"):
        st.rerun()


# ------------------------------------------------------------------ aba: análise
def render_analysis(doc: dict) -> None:
    c1, c2 = st.columns([1, 3])
    use_cache = c1.toggle("Usar cache semântico", value=True)
    force = c1.toggle("Ignorar triagem", value=False, help="Analisa mesmo se o edital estiver fora do perfil")
    if c1.button("▶ Analisar edital", type="primary", disabled=doc["status"] != "ready"):
        res = api("POST", "/analyses", json={"document_id": doc["id"], "use_cache": use_cache, "force": force})
        st.session_state["analysis_id"] = res["analysis_id"]

    aid = st.session_state.get("analysis_id")
    if not aid:
        return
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
        return

    rep = a["report"]
    ad = rep.get("aderencia") or {}
    score = ad.get("score")
    msg = f"**Aderência ao perfil: {score if score is not None else '—'}/100** — " + "; ".join(ad.get("motivos", []))
    (st.success if ad.get("aderente", True) else st.warning)(msg)

    st.subheader("Resumo executivo")
    st.write(rep["resumo_executivo"])
    if rep.get("descartado"):
        return

    st.subheader("Gap analysis — a empresa atende?")
    gaps = rep.get("gap_analysis", [])
    if gaps:
        gdf = pd.DataFrame(gaps)
        gdf["status"] = gdf["status"].map(lambda s: f"{GAP_ICON.get(s, '')} {s}")
        cols = [c for c in ["status", "requisito", "valor_exigido", "valor_empresa", "unidade", "acao",
                            "decidido_por", "area"] if c in gdf]
        st.dataframe(gdf[cols], use_container_width=True, hide_index=True)
        st.caption("decidido_por = **regra** quando os dois números existem (o código compara); **llm** nos demais casos.")
    else:
        st.caption("Sem itens. Cadastre o perfil e os documentos da empresa na aba 🏢 Minha empresa.")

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
        for i, r in enumerate(riscos):
            confirmed = " 👍" if r.get("confirmado_pelo_usuario") else ""
            with st.expander(f"{SEV_ICON.get(r['severidade'], '')} {r['titulo']}{confirmed}"):
                st.write(r["descricao"])
                if r.get("trecho"):
                    st.markdown(f"> {r['trecho']}")
                st.markdown(f"**Fundamento:** {r.get('fundamento_legal') or '—'}  \n"
                            f"**Recomendação:** {r.get('recomendacao') or '—'}")
                comment = st.text_input("Comentário (opcional)", key=f"fbc-{aid}-{i}",
                                        placeholder="ex.: sempre fazemos visita técnica")
                b1, b2 = st.columns(2)
                for col, label, decision in ((b1, "👍 Relevante", "relevante"), (b2, "🙈 Ignorar para nós", "ignorar")):
                    if col.button(label, key=f"fb-{decision}-{aid}-{i}"):
                        api("POST", "/feedback", json={"risk_title": r["titulo"], "decision": decision,
                                                       "area": r.get("area"), "comment": comment or None,
                                                       "analysis_id": aid})
                        st.toast("Preferência salva: vale para as próximas análises.")
    if rep.get("riscos_ignorados"):
        with st.expander(f"🙈 {len(rep['riscos_ignorados'])} riscos ocultados pelas suas preferências"):
            st.dataframe(pd.DataFrame(rep["riscos_ignorados"])[["titulo", "severidade", "motivo_ignorado"]],
                         hide_index=True)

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


# ------------------------------------------------------------------ aba: empresa
def render_company() -> None:
    st.subheader("Perfil da empresa")
    st.caption("Fica no system prompt de todos os agentes (pequeno, sempre relevante) e alimenta a triagem.")
    try:
        p = api("GET", "/company/profile")
    except requests.HTTPError:
        p = {}
    ind = p.get("indices") or {}
    with st.form("perfil"):
        a, b = st.columns(2)
        razao = a.text_input("Razão social", p.get("razao_social", ""))
        porte = b.selectbox("Porte", ["ME", "EPP", "demais"],
                            index=["ME", "EPP", "demais"].index(p.get("porte", "demais")))
        areas = a.text_area("Áreas de atuação (uma por linha)", "\n".join(p.get("areas_atuacao", [])))
        regioes = b.text_area("Regiões atendidas (uma por linha)", "\n".join(p.get("regioes_atendidas", [])))
        cnaes = a.text_input("CNAEs (separados por vírgula)", ", ".join(p.get("cnaes", [])))
        modal = b.text_input("Modalidades de interesse", ", ".join(p.get("modalidades_interesse", [])))
        n = st.columns(4)
        vmin = n[0].number_input("Valor mínimo (R$)", value=float(p.get("valor_min") or 0), step=50_000.0)
        vmax = n[1].number_input("Valor máximo (R$)", value=float(p.get("valor_max") or 0), step=50_000.0)
        cap = n[2].number_input("Capital social (R$)", value=float(p.get("capital_social") or 0), step=10_000.0)
        pl = n[3].number_input("Patrimônio líquido (R$)", value=float(p.get("patrimonio_liquido") or 0),
                               step=10_000.0)
        i = st.columns(4)
        lg = i[0].number_input("Liquidez geral", value=float(ind.get("liquidez_geral") or 0), step=0.1)
        sg = i[1].number_input("Solvência geral", value=float(ind.get("solvencia_geral") or 0), step=0.1)
        lc = i[2].number_input("Liquidez corrente", value=float(ind.get("liquidez_corrente") or 0), step=0.1)
        rpl = i[3].number_input("Rentabilidade s/ PL (ex.: 0.09)", value=float(ind.get("rentabilidade_pl") or 0),
                                step=0.01)
        prefs = st.text_area("Preferências / regras de negócio (uma por linha)", "\n".join(p.get("preferencias", [])))
        if st.form_submit_button("💾 Salvar perfil", type="primary"):
            body = {
                "razao_social": razao, "porte": porte, "areas_atuacao": _lines(areas),
                "regioes_atendidas": [x.strip() for x in regioes.splitlines() if x.strip()],
                "cnaes": _lines(cnaes), "modalidades_interesse": _lines(modal),
                "valor_min": vmin or None, "valor_max": vmax or None,
                "capital_social": cap or None, "patrimonio_liquido": pl or None,
                "indices": {"liquidez_geral": lg or None, "solvencia_geral": sg or None,
                            "liquidez_corrente": lc or None, "rentabilidade_pl": rpl or None},
                "equipe": p.get("equipe", {}),
                "preferencias": [x.strip() for x in prefs.splitlines() if x.strip()],
            }
            api("PUT", "/company/profile", json=body)
            st.success("Perfil salvo. Análises novas usarão os dados atualizados (o cache antigo deixa de valer).")

    st.subheader("Documentos da empresa (RAG)")
    st.caption("Atestados, balanços e certidões. Os workers buscam aqui para dizer se você atende cada exigência. "
               "Envie pela barra lateral com a coleção **empresa**.")
    emp = [d for d in docs if d["collection"] == "empresa"]
    if emp:
        st.dataframe(pd.DataFrame(emp)[["id", "title", "status", "chunks"]], hide_index=True)

    st.subheader("Preferências aprendidas (memória)")
    st.caption("Criadas pelos botões 👍/🙈 nos riscos. Riscos parecidos com um 🙈 saem da matriz nas próximas análises.")
    for fb in api("GET", "/feedback"):
        c1, c2 = st.columns([6, 1])
        icon = "🙈" if fb["decision"] == "ignorar" else "👍"
        c1.write(f"{icon} **{fb['risk_title']}**" + (f" — {fb['comment']}" if fb.get("comment") else ""))
        if c2.button("Remover", key=f"del-fb-{fb['id']}"):
            api("DELETE", f"/feedback/{fb['id']}")
            st.rerun()


# ------------------------------------------------------------------ layout
if doc is None:
    render_company()
    st.stop()

meta = doc.get("metadata") or {}
st.header(doc["title"])
cols = st.columns(4)
cols[0].metric("Órgão", meta.get("orgao", "—"))
cols[1].metric("Modalidade", meta.get("modalidade", "—"))
cols[2].metric("Abertura", meta.get("data_abertura", "—"))
cols[3].metric("Valor estimado", meta.get("valor_estimado", "—"))
if doc.get("summary"):
    st.caption(doc["summary"])

tab_an, tab_ask, tab_search, tab_company = st.tabs(
    ["🧠 Análise", "💬 Perguntar", "🔎 Busca (comparar modos)", "🏢 Minha empresa"]
)

with tab_an:
    render_analysis(doc)

with tab_ask:
    q = st.text_input("Pergunte sobre o edital", placeholder="Minha empresa atende à qualificação técnica?")
    scope_doc = st.checkbox("Restringir a este edital", value=True)
    if q:
        res = api("POST", "/ask", json={"question": q, "document_id": doc["id"] if scope_doc else None})
        if res.get("cached"):
            st.success(f"⚡ Cache semântico (similaridade {res['similarity']:.3f} com: “{res['similar_to']}”) — 0 tokens")
        st.markdown(res["answer"])
        for s in res.get("sources", []):
            st.caption(f"[C{s['id']}] {s['title']} — {s.get('section') or ''}: {s['excerpt'][:160]}…")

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

with tab_company:
    render_company()
