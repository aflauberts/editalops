"""Gateway de LLM (via LiteLLM) com:

- roteamento de modelos (small/large);
- saídas estruturadas validadas por Pydantic, com 1 retry de autocorreção;
- prompt caching (cache_control) quando o provider suporta;
- telemetria de tokens/custo por agente na tabela llm_calls.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass

import litellm
import numpy as np
from pydantic import BaseModel, ValidationError

from editalops.config import get_settings

log = logging.getLogger(__name__)
litellm.drop_params = True  # ignora parâmetros não suportados por um provider
litellm.suppress_debug_info = True

_CACHE_CONTROL_PROVIDERS = ("anthropic/", "bedrock/anthropic", "vertex_ai/claude")


def _setup_observability() -> None:
    if get_settings().langfuse_enabled:
        litellm.success_callback = ["langfuse"]
        litellm.failure_callback = ["langfuse"]


_setup_observability()


@dataclass
class Trace:
    """Identifica quem está chamando o LLM (para telemetria)."""

    agent: str
    analysis_id: str | None = None


@dataclass
class LLMResult:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0


def _model_kwargs(model: str) -> dict:
    if model.startswith("ollama"):
        return {"api_base": get_settings().ollama_api_base}
    return {}


def _with_prompt_cache(model: str, messages: list[dict]) -> list[dict]:
    """Marca a mensagem de sistema (prefixo estável e compartilhado) como cacheável.

    Em Ollama/llama.cpp o reaproveitamento de prefixo (KV cache) é automático
    quando o prefixo é idêntico — por isso o system prompt é mantido estável.
    """
    settings = get_settings()
    if not settings.prompt_caching or not model.startswith(_CACHE_CONTROL_PROVIDERS):
        return messages
    out = []
    for m in messages:
        if m["role"] == "system" and isinstance(m["content"], str):
            m = {
                "role": "system",
                "content": [{"type": "text", "text": m["content"], "cache_control": {"type": "ephemeral"}}],
            }
        out.append(m)
    return out


def _cached_tokens(usage) -> int:
    if usage is None:
        return 0
    details = getattr(usage, "prompt_tokens_details", None)
    cached = getattr(details, "cached_tokens", None) if details else None
    if cached:
        return int(cached)
    return int(getattr(usage, "cache_read_input_tokens", 0) or 0)


def record_call(
    trace: Trace,
    model: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cached_tokens: int = 0,
    cost: float = 0.0,
    latency_ms: int = 0,
    cache_hit: bool = False,
) -> None:
    from editalops.db import get_pool

    try:
        with get_pool().connection() as conn:
            conn.execute(
                """INSERT INTO llm_calls (analysis_id, agent, model, prompt_tokens, completion_tokens,
                                          cached_tokens, cost_usd, latency_ms, cache_hit)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (trace.analysis_id, trace.agent, model, prompt_tokens, completion_tokens,
                 cached_tokens, cost, latency_ms, cache_hit),
            )
    except Exception:  # telemetria nunca derruba o fluxo
        log.exception("falha ao registrar telemetria")


def chat(
    trace: Trace,
    model: str,
    messages: list[dict],
    max_tokens: int = 800,
    temperature: float = 0.1,
    response_format: type[BaseModel] | None = None,
) -> LLMResult:
    start = time.perf_counter()
    kwargs = {
        "model": model,
        "messages": _with_prompt_cache(model, messages),
        "max_tokens": max_tokens,
        "temperature": temperature,
        "metadata": {"generation_name": trace.agent, "trace_id": trace.analysis_id},
        **_model_kwargs(model),
    }
    if response_format is not None:
        kwargs["response_format"] = response_format
    resp = litellm.completion(**kwargs)
    latency = int((time.perf_counter() - start) * 1000)

    usage = getattr(resp, "usage", None)
    try:
        cost = float(litellm.completion_cost(completion_response=resp) or 0.0)
    except Exception:
        cost = 0.0  # modelos locais / desconhecidos no mapa de preços
    result = LLMResult(
        text=resp.choices[0].message.content or "",
        prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
        completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
        cached_tokens=_cached_tokens(usage),
    )
    record_call(trace, model, result.prompt_tokens, result.completion_tokens,
                result.cached_tokens, cost, latency)
    return result


_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


def parse_json_model[T: BaseModel](text: str, schema: type[T]) -> T:
    """Valida o JSON retornado; tolera cercas ```json e texto ao redor."""
    try:
        return schema.model_validate_json(text)
    except ValidationError:
        match = _JSON_BLOCK.search(text)
        if not match:
            raise
        return schema.model_validate(json.loads(match.group(0)))


def structured[T: BaseModel](
    trace: Trace,
    model: str,
    messages: list[dict],
    schema: type[T],
    max_tokens: int = 1000,
) -> T:
    """Chamada com saída estruturada. Em caso de JSON inválido, devolve o erro ao
    modelo uma única vez para autocorreção (self-repair)."""
    schema_hint = json.dumps(schema.model_json_schema(), ensure_ascii=False)
    msgs = list(messages)
    msgs[-1] = {
        **msgs[-1],
        "content": f"{msgs[-1]['content']}\n\nResponda SOMENTE com JSON válido neste schema:\n{schema_hint}",
    }
    result = chat(trace, model, msgs, max_tokens=max_tokens, response_format=schema)
    try:
        return parse_json_model(result.text, schema)
    except (ValidationError, json.JSONDecodeError) as err:
        log.warning("JSON inválido de %s, tentando autocorreção: %s", trace.agent, err)
        msgs += [
            {"role": "assistant", "content": result.text},
            {"role": "user", "content": f"O JSON acima é inválido: {err}. Corrija e devolva apenas o JSON."},
        ]
        result = chat(Trace(f"{trace.agent}:repair", trace.analysis_id), model, msgs,
                      max_tokens=max_tokens, response_format=schema)
        return parse_json_model(result.text, schema)


def embed(texts: list[str]) -> list[np.ndarray]:
    """Embeddings como np.ndarray float32 (adaptado para o tipo `vector` pelo pgvector)."""
    settings = get_settings()
    out: list[np.ndarray] = []
    batch = 16
    for i in range(0, len(texts), batch):
        resp = litellm.embedding(
            model=settings.embedding_model,
            input=texts[i : i + batch],
            **_model_kwargs(settings.embedding_model),
        )
        out.extend(np.asarray(d["embedding"], dtype=np.float32) for d in resp.data)
    return out


def embed_one(text: str) -> np.ndarray:
    return embed([text])[0]
