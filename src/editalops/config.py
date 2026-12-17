from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Toda a configuração vem de variáveis de ambiente (.env)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://editalops:editalops@localhost:5432/editalops"
    ollama_api_base: str = "http://localhost:11434"

    # Roteamento de modelos
    model_small: str = "ollama/qwen2.5:3b"
    model_large: str = "ollama/qwen2.5:7b"
    embedding_model: str = "ollama/bge-m3"
    embedding_dim: int = 1024

    # RAG
    contextual_retrieval: bool = True
    chunk_size: int = 1200
    chunk_overlap: int = 150
    retrieval_top_k: int = 8
    rrf_k: int = 60

    # Economia de tokens
    worker_context_budget: int = 2500
    worker_max_output_tokens: int = 1200
    semantic_cache_enabled: bool = True
    semantic_cache_threshold: float = 0.93
    prompt_caching: bool = True

    # Orquestração
    max_replan_iterations: int = 1
    max_followup_tasks: int = 3

    # Personalização
    triage_enabled: bool = True
    triage_min_score: int = 50          # aderência mínima (0–100) para seguir com a análise completa
    feedback_threshold: float = 0.85    # similaridade para aplicar uma decisão anterior a um risco

    # Observabilidade
    langfuse_enabled: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
