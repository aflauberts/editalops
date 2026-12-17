# Arquitetura do EditalOps

Este documento detalha os fluxos. Para uma visão geral, veja o [README](../README.md).

## 1. Containers

```mermaid
flowchart LR
    user([Usuário]) --> ui["UI Streamlit :8501"]
    user --> api
    mcpc(["Cliente MCP<br/>Claude Desktop / Claude Code"]) -->|stdio| mcp["MCP server<br/>editalops.mcp_server"]
    ui -->|HTTP| api["API FastAPI :8000"]
    mcp --> core
    api --> core["Núcleo: LangGraph + RAG"]
    core -->|LiteLLM| ollama["Ollama :11434<br/>qwen2.5 3b/7b + bge-m3"]
    core -.->|opcional| cloud["Claude / OpenAI"]
    core --> db[("Postgres 16 + pgvector<br/>chunks · cache · checkpoints · telemetria")]
    core -.->|opcional| lf["Langfuse :3000"]
```

## 2. Pipeline de ingestão (Contextual Retrieval)

```mermaid
flowchart TD
    A["Arquivo PDF/MD/TXT"] --> B["Extração de texto"]
    B --> H{"Hash já existe?"}
    H -->|sim| SKIP["Reaproveita documento<br/>ingestão idempotente"]
    H -->|não| P["Perfil do documento<br/>modelo small + saída estruturada"]
    P --> C["Chunking por estrutura<br/>títulos, cláusulas, artigos"]
    C --> X["Contextualização de cada chunk<br/>modelo small, system prompt estável = prompt cache"]
    X --> E["Embeddings bge-m3<br/>contexto + seção + conteúdo"]
    E --> DB[("chunks<br/>vector HNSW + tsvector GIN + metadados JSONB")]
```

## 3. Grafo de orquestração (Plan-and-Execute + Map-Reduce)

```mermaid
flowchart TD
    S((START)) --> TR{"Triage<br/>regras objetivas + modelo small"}
    TR -->|"fora do perfil (e sem force)"| DS["Discard<br/>relatório curto"] --> E
    TR -->|aderente| PL["Planner<br/>modelo small"]
    PL -.->|lookup| SC[("Cache semântico")]
    PL -->|"Send × N (fan-out)"| W["Worker<br/>uma instância por tarefa, em paralelo"]
    W --> RD["Reducer<br/>determinístico, 0 tokens"]
    RD --> RP{"Replanner<br/>há lacunas e iteração < máx?"}
    FB[("feedback_memory")] -.->|apply_preferences| RD
    RP -->|"sim: Send × M follow-ups"| W
    RP -->|não| FN["Finalizer<br/>modelo large, contexto compacto"]
    FN --> E((END))
    CK[("Checkpointer Postgres")] -.- TR & PL & W & RD & RP & FN
```

Cada transição é salva como checkpoint (`thread_id = analysis_id`). Se o processo cair,
`POST /analyses/{id}/resume` continua do último superstep concluído.

## 4. Dentro de um Worker

```mermaid
sequenceDiagram
    autonumber
    participant G as Grafo
    participant W as Worker
    participant C as Cache semântico
    participant R as Busca híbrida
    participant L as LLM large
    G->>W: Send(task, profile)
    W->>C: lookup(scope=worker:doc:area:versão_empresa, emb(objetivo))
    alt similaridade >= 0.93
        C-->>W: TaskResult em cache (0 tokens)
    else miss
        W->>R: multi-query (consultas do plano) no edital
        W->>R: objetivo na legislação (top 3)
        W->>R: consultas nos documentos da empresa (top 4)
        R-->>W: chunks fundidos por RRF
        W->>W: fit_to_budget (60% edital / 20% lei / 20% empresa)
        W->>L: system estável (guia + perfil edital + perfil empresa + preferências) + user (tarefa + trechos)
        L-->>W: JSON TaskResult com riscos + atendimento (gap analysis), validado por Pydantic
        W->>C: store(resultado)
    end
    W-->>G: results += [TaskResult]
```

## 5. Busca híbrida com RRF

```mermaid
flowchart LR
    Q["Consulta"] --> V["pgvector<br/>cosseno, top 40"]
    Q --> T["Full-text português<br/>ts_rank_cd, OR, top 40"]
    V --> F["RRF<br/>score = Σ 1/(60 + rank)"]
    T --> F
    M["Filtros: coleção, documento,<br/>metadados JSONB"] -.-> V & T
    F --> K["top-k"]
```

## 6. Personalização: três memórias, três lugares

```mermaid
flowchart LR
    subgraph Fixa["Sempre no prompt"]
        P[("company_profile<br/>perfil estruturado")]
    end
    subgraph RAG["Recuperada por tarefa"]
        D[("chunks · coleção empresa<br/>atestados, balanço, certidões")]
    end
    subgraph Aprendida["Aprendida com o uso"]
        F[("feedback_memory<br/>👍 / 🙈 nos riscos")]
    end
    P -->|system prompt| W[Workers]
    P -->|hard_checks + LLM| T[Triage]
    D -->|busca híbrida| W
    F -->|similaridade ≥ 0,85| R[Reducer]
    W -->|"atendimento: valor_exigido / valor_empresa"| R
    R -->|"código compara números"| G["Gap analysis ✅ ❌"]
```

## 7. Modelo de dados

```mermaid
erDiagram
    documents ||--o{ chunks : contem
    documents ||--o{ analyses : analisado_em
    analyses ||--o{ llm_calls : registra
    analyses ||--o{ feedback_memory : origina
    documents {
        bigint id PK
        text title
        text collection
        text content_hash UK
        jsonb metadata
        text summary
        text status
    }
    chunks {
        bigint id PK
        bigint document_id FK
        text section
        text content
        text context
        jsonb metadata
        vector embedding
        tsvector tsv
    }
    semantic_cache {
        bigint id PK
        text scope
        text query
        vector embedding
        jsonb response
        int hits
    }
    analyses {
        text id PK
        bigint document_id FK
        text status
        text progress
        jsonb report
    }
    company_profile {
        int id PK
        jsonb data
        timestamptz updated_at
    }
    feedback_memory {
        bigint id PK
        text analysis_id
        text area
        text risk_title
        text decision
        text comment
        vector embedding
    }
    llm_calls {
        bigint id PK
        text analysis_id
        text agent
        text model
        int prompt_tokens
        int completion_tokens
        int cached_tokens
        numeric cost_usd
        bool cache_hit
    }
```
