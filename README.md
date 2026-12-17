# 📑 EditalOps

**Análise agêntica de editais de licitação**: Plan-and-Execute + Map-Reduce com RAG híbrido em Postgres/pgvector.

![Python](https://img.shields.io/badge/python-3.12-blue) ![LangGraph](https://img.shields.io/badge/orquestração-LangGraph-1C3C3C) ![pgvector](https://img.shields.io/badge/RAG-Postgres%20%2B%20pgvector-336791) ![Ollama](https://img.shields.io/badge/LLM-local%20via%20Ollama-black) ![License](https://img.shields.io/badge/license-MIT-green)

> Projeto de portfólio, parte de uma série de três sistemas agênticos, cada um com um padrão de orquestração diferente.
> Este é o de **Administração**, com o padrão **Plan-and-Execute + Map-Reduce**.

---

## 🎯 Objetivo

Empresas que vendem para o governo leem dezenas de editais por mês. Cada um tem de 30 a 200 páginas, e o que decide a participação costuma estar escondido em poucas cláusulas: exigências de habilitação, prazos e armadilhas como atestados desproporcionais, marca exclusiva ou multas acima do limite legal.

O **EditalOps** recebe um edital (PDF/MD/TXT) e devolve, em minutos:

| Entrega | Descrição |
|---|---|
| **Resumo executivo** | Vale a pena participar? Quais cuidados tomar? |
| **Matriz de riscos** | Severidade × probabilidade, com trecho citado, fundamento na Lei 14.133/2021 e recomendação |
| **Checklist de habilitação** | Documentos a reunir, por área |
| **Prazos** | Sessão, impugnação, visita técnica e recurso, exportáveis para o calendário (`.ics`) |
| **Telemetria** | Tokens, custo e cache hits por agente |

O repositório traz um **edital fictício** com 10 cláusulas irregulares plantadas de propósito (atestado de 100%, capital social de 20%, multa de 40%, marca exclusiva etc.) e uma avaliação automática que mede quantas o sistema detecta.

> ⚠️ Ferramenta de apoio, **não é parecer jurídico**. O guia da Lei 14.133 incluído é um resumo didático.

---

## 🧭 Padrão de orquestração: Plan-and-Execute + Map-Reduce

```mermaid
flowchart TD
    S((START)) --> PL["🗺️ Planner<br/>modelo small · saída estruturada"]
    PL -->|"Send × N (fan-out paralelo)"| W1["👷 Worker<br/>Qualificação técnica"]
    PL --> W2["👷 Worker<br/>Qualificação econômica"]
    PL --> W3["👷 Worker<br/>Prazos"]
    PL --> W4["👷 Worker<br/>Garantias e penalidades"]
    PL --> WN["👷 ... demais áreas"]
    W1 & W2 & W3 & W4 & WN --> RD["🧮 Reducer<br/>determinístico · 0 tokens"]
    RD --> RP{"🔁 Replanner<br/>lacunas pendentes?"}
    RP -->|"sim (máx. 1 rodada)"| FU["👷 Workers de follow-up<br/>busca expandida"]
    FU --> RD
    RP -->|não| FN["✍️ Finalizer<br/>modelo large · contexto compacto"]
    FN --> E((END))
    DB[("Postgres + pgvector")] -.- W1 & W2 & W3 & W4 & WN & FU
```

**Por que esse padrão serve para editais?**

- **Plan:** um edital tem áreas independentes (habilitação, prazos, garantias...). O **Planner** decide quais áreas importam *para este edital* e gera consultas de busca específicas para cada uma.
- **Map:** cada tarefa vira um **Worker** isolado, executado **em paralelo** (`Send` do LangGraph). Cada worker vê só os trechos da sua área, com contexto pequeno e focado, menos alucinação e menos tokens.
- **Reduce:** os workers devolvem **JSON validado** (Pydantic), nunca texto livre. Por isso o Reducer é **código puro**: deduplica, ordena por severidade e monta a matriz sem gastar nenhum token.
- **Replan:** se algum worker reporta "faltou informação", o **Replanner** cria tarefas de follow-up com busca expandida. Há limite de iterações e de tarefas, então o laço sempre termina.
- **Execução durável:** cada passo é salvo como checkpoint no Postgres. Se a API cair no meio, `POST /analyses/{id}/resume` continua de onde parou.

Diagramas detalhados (ingestão, sequência do worker, busca híbrida, modelo de dados) estão em [`docs/architecture.md`](docs/architecture.md).

---

## 🧩 Técnicas de sistemas agênticos demonstradas

### Economia de tokens
| Técnica | Como | Onde |
|---|---|---|
| **Roteamento de modelos** | Modelo *small* para planejar, extrair metadados e contextualizar chunks; *large* só para análise e síntese | [`config.py`](src/editalops/config.py), [`nodes.py`](src/editalops/graph/nodes.py) |
| **Cache semântico** | Embeddings de perguntas e tarefas em pgvector; similaridade ≥ 0,93 devolve a resposta salva (0 tokens) | [`rag/cache.py`](src/editalops/rag/cache.py) |
| **Prompt caching** | Prefixo estável (instruções + guia legal + perfil do edital) no *system*; `cache_control` para Anthropic e reuso de KV-cache no Ollama | [`llm.py`](src/editalops/llm.py), [`prompts.py`](src/editalops/graph/prompts.py) |
| **Orçamento de contexto** | Cada worker recebe no máximo `WORKER_CONTEXT_BUDGET` tokens (75% edital / 25% lei) | [`rag/budget.py`](src/editalops/rag/budget.py) |
| **Saídas estruturadas** | Workers respondem JSON curto; o Reducer não precisa de LLM | [`graph/schemas.py`](src/editalops/graph/schemas.py) |
| **Decisão determinística** | Replanner e Reducer são código: não se usa LLM onde não há ganho em "raciocinar" | [`nodes.py`](src/editalops/graph/nodes.py) |
| **Telemetria** | Tokens, tokens cacheados, custo e latência por agente na tabela `llm_calls` (e no Langfuse, opcional) | [`llm.py`](src/editalops/llm.py) |

### Recuperação (RAG)
| Técnica | Como |
|---|---|
| **Busca híbrida + RRF** | pgvector (semântica) + full-text em português (lexical), fundidos por Reciprocal Rank Fusion em **uma única query SQL** |
| **Contextual Retrieval** | Na ingestão, cada chunk recebe 1–2 frases de contexto geradas por LLM, indexadas junto (vetor e texto) |
| **Chunking estrutural** | Quebra por cláusulas, artigos e títulos; cada chunk carrega o título da seção |
| **Multi-query** | O Planner gera várias consultas por tarefa, fundidas por RRF |
| **Filtros por metadados** | Coleção, documento e JSONB (`órgão`, `modalidade`) combinados com a busca vetorial |
| **Citações rastreáveis** | Fontes `[C<id>]` vêm da recuperação, não do LLM |

### Confiabilidade
- **Self-repair de JSON:** se o modelo devolve JSON inválido, o erro é reenviado uma vez para correção.
- **Degradação graciosa:** se o Planner falha, entra um plano padrão; se um worker falha, os outros seguem e a falha vira uma lacuna.
- **Cobertura mínima garantida:** áreas críticas são adicionadas ao plano mesmo que o Planner as esqueça.
- **Ingestão idempotente:** o hash do conteúdo evita reprocessar o mesmo documento.
- **Checkpoints no Postgres** para retomar uma análise interrompida.

### Integração
- **Servidor MCP** expõe o EditalOps como ferramentas para Claude Desktop, Claude Code ou qualquer cliente MCP.
- **API REST** documentada em `/docs`, **UI** em Streamlit e **CLI**.

---

## 🚀 Como rodar

### Pré-requisitos
- Docker Desktop (ou Docker Engine + Compose v2.24+)
- **Modo local (padrão):** ~13 GB livres e 8 GB+ de RAM; GPU NVIDIA opcional.
- **Modo nuvem:** ~2 GB livres; o LLM e os embeddings vêm de uma API (há opção gratuita). Veja a [Opção 3](#opção-3-pouco-disco-llm-na-nuvem-sem-ollama).

### Opção 1: Docker Compose (recomendado)

```bash
git clone https://github.com/aflauberts/editalops.git
cd editalops
cp .env.example .env          # Windows PowerShell: Copy-Item .env.example .env

docker compose up -d --build  # modo local: 1ª vez baixa ~7 GB de modelos (serviço ollama-pull)
docker compose logs -f ollama-pull   # acompanhe o download (só no modo local)

docker compose exec api editalops seed            # ingere edital de exemplo + guia da lei
docker compose exec api editalops analyze --latest
```

Depois acesse:
- **UI:** http://localhost:8501
- **API (Swagger):** http://localhost:8000/docs

Com `make` disponível: `make up`, `make seed`, `make analyze`, `make eval` (veja `make help`).
Com GPU NVIDIA: `make up-gpu`.

### Opção 2: Dev Container (VS Code / GitHub Codespaces)

1. Abra a pasta no VS Code com a extensão **Dev Containers** e escolha **"Reopen in Container"**. No GitHub, use **Code → Codespaces → Create codespace**.
2. O devcontainer sobe o Postgres (e o Ollama, se `COMPOSE_PROFILES=local-llm` estiver no `.env`), instala o projeto em modo editável e já vem com extensões de Python, Ruff, Mermaid e Postgres.
3. No terminal do container:
   ```bash
   editalops seed
   make dev-api    # API com hot-reload
   make dev-ui     # em outro terminal
   ```

### Opção 3: pouco disco, LLM na nuvem (sem Ollama)

O Ollama fica no perfil `local-llm` do compose, ativado pela linha `COMPOSE_PROFILES=local-llm` do `.env`. Sem esse perfil, a imagem do Ollama e os modelos **não são baixados** (~11 GB a menos) e a stack ocupa ~2 GB.

No `.env`, comente o bloco **A** e descomente um dos outros. Exemplo com o **Gemini gratuito** (chave em [aistudio.google.com](https://aistudio.google.com)):
```env
COMPOSE_PROFILES=
MODEL_SMALL=gemini/gemini-2.5-flash-lite
MODEL_LARGE=gemini/gemini-2.5-flash
EMBEDDING_MODEL=gemini/text-embedding-004
EMBEDDING_DIM=768
GEMINI_API_KEY=...
```
Também há blocos prontos para **Claude** (com embeddings da OpenAI, já que a Anthropic não oferece embeddings) e **OpenAI**. Com Anthropic, o prompt caching é ativado automaticamente, e a coluna `cached_tokens` mostra a economia. Confira os nomes dos modelos na documentação do provider, porque eles mudam com frequência.

> Trocou o modelo de embeddings depois de ingerir? A dimensão do vetor muda: recrie o banco com `docker compose down -v` e rode o `seed` de novo.

> ⏱️ **Desempenho em CPU:** com modelos locais sem GPU, a ingestão com Contextual Retrieval leva alguns minutos e a análise de 5 a 15 min. Para acelerar, use `CONTEXTUAL_RETRIEVAL=false`, a GPU ou um provider em nuvem.

---

## 🛠️ Uso

### UI
A UI tem três abas:
- **Análise:** dispara o grafo e mostra progresso, matriz de riscos, checklist, prazos (com download `.ics`/`.csv`) e o painel de tokens por agente.
- **Perguntar:** Q&A com citações. Repita uma pergunta parecida para ver o ⚡ cache semântico.
- **Busca:** compara `vector`, `text` e `hybrid` lado a lado para a mesma consulta.

### API
```bash
# enviar um edital
curl -F "file=@meu_edital.pdf" -F "collection=edital" http://localhost:8000/documents

# iniciar análise e consultar
curl -X POST localhost:8000/analyses -H "content-type: application/json" -d '{"document_id": 2}'
curl localhost:8000/analyses/<analysis_id>
curl localhost:8000/analyses/<analysis_id>/prazos.ics -o prazos.ics

# pergunta livre
curl -X POST localhost:8000/ask -H "content-type: application/json" \
     -d '{"question": "Qual o prazo de impugnação?", "document_id": 2}'
```

### CLI
```bash
editalops ingest caminho/edital.pdf --collection edital
editalops analyze 2 --json relatorio.json
editalops ask "A visita técnica é obrigatória?" --document-id 2
```

### MCP (Claude Desktop / Claude Code)
Com a stack rodando:
```bash
claude mcp add editalops -- docker compose -f /caminho/editalops/docker-compose.yml exec -T api python -m editalops.mcp_server
```
Ferramentas expostas: `listar_editais`, `buscar_trechos`, `perguntar`, `analisar_edital`, `exportar_prazos_ics`, `exportar_relatorio_csv`.

### Observabilidade (opcional)
```bash
docker compose --profile observability up -d   # Langfuse em http://localhost:3000
# no .env: LANGFUSE_ENABLED=true   (login: admin@editalops.local / editalops123)
```

---

## 📊 Avaliação

```bash
docker compose exec api python evals/retrieval_eval.py   # Hit@5 e MRR: vector x text x hybrid
docker compose exec api python evals/e2e_eval.py         # recall das 10 cláusulas plantadas + tokens (2 execuções)
docker compose exec api pytest -q                         # testes unitários (sem LLM/banco)
```

- **Recuperação:** 12 perguntas parafraseadas (ex.: *"Empresas podem se juntar para participar?"* deve encontrar a cláusula de **consórcio**). Mostra o ganho da busca híbrida sobre cada modo isolado.
- **Ponta a ponta:** mede quantas das 10 irregularidades plantadas aparecem na matriz de riscos. Na 2ª execução, os *cache hits* mostram a economia de tokens.

> Rode as avaliações no seu ambiente e registre os números aqui. Eles variam com o modelo escolhido.

---

## 📁 Estrutura

```
editalops/
├── .devcontainer/            # Dev Container (VS Code / Codespaces)
├── .github/workflows/ci.yml  # lint + testes + build da imagem
├── data/seed/
│   ├── editais/              # edital fictício com cláusulas plantadas
│   └── legislacao/           # guia didático da Lei 14.133/2021
├── docker/postgres/init.sql
├── docs/architecture.md      # diagramas mermaid detalhados
├── evals/                    # datasets + avaliação de recuperação e ponta a ponta
├── src/editalops/
│   ├── api.py                # FastAPI
│   ├── cli.py                # CLI
│   ├── config.py             # configuração via .env
│   ├── db.py                 # pool + schema (pgvector, tsvector, cache, telemetria)
│   ├── exporters.py          # .ics e .csv
│   ├── llm.py                # gateway LiteLLM: roteamento, structured output, prompt cache, telemetria
│   ├── mcp_server.py         # servidor MCP
│   ├── services.py           # casos de uso
│   ├── graph/                # schemas, prompts, estado, nós e montagem do grafo
│   ├── rag/                  # chunking, ingestão, busca híbrida, cache semântico, orçamento
│   └── ui/app.py             # Streamlit
├── tests/
├── docker-compose.yml        # db, api, ui · perfis: local-llm (ollama), observability (langfuse)
├── Dockerfile
└── Makefile
```

---

## ⚖️ Decisões técnicas e trade-offs

| Decisão | Alternativa | Por quê |
|---|---|---|
| **Um único Postgres** para vetores, texto, cache, checkpoints e telemetria | Banco vetorial dedicado + Redis | Menos peças, transações e joins entre vetor e metadados; pgvector com HNSW atende bem a casa dos milhões de chunks |
| **LangGraph** | CrewAI, AutoGen, código próprio | Grafo explícito, `Send` nativo para map-reduce, checkpointer em Postgres |
| **LiteLLM** como SDK | SDK de cada provider | Troca de modelo pelo `.env`, custo calculado e callbacks de observabilidade |
| **Reducer e Replanner sem LLM** | Agente "consolidador" | Mais barato, determinístico e testável |
| **Ollama por padrão** | APIs pagas | Qualquer pessoa roda o portfólio sem cartão de crédito |
| **RRF** | Combinação linear de scores | Dispensa calibrar escalas diferentes (cosseno × ts_rank) |
| **Reranker não incluído** | Cross-encoder | Mantém a imagem leve; o reranking é o destaque de outro projeto da série |

## 🗺️ Roadmap
- [ ] OCR para PDFs escaneados
- [ ] Comparação entre editais (diff de exigências)
- [ ] Ingestão automática do PNCP (Portal Nacional de Contratações Públicas)
- [ ] Human-in-the-loop para validar riscos críticos antes do relatório

## 📄 Licença
MIT. O edital incluído é **fictício** e o guia legal é um resumo didático. Confira sempre o texto oficial da [Lei nº 14.133/2021](https://www.planalto.gov.br/ccivil_03/_ato2019-2022/2021/lei/l14133.htm).
