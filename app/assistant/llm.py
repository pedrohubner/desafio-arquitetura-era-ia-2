"""O único componente que fala com o provider. Cada chamada vira um span com os atributos das
GenAI semantic conventions (modelo, tokens de entrada e saída, tokens lidos do cache)."""

import httpx
from opentelemetry.trace import SpanKind

from . import config
from .telemetry import capture_messages, tracer

PROVIDER_NAME = "openai"  # o provider-fake segue a API da OpenAI


class ProviderResponseError(RuntimeError):
    """O provider respondeu 2xx, mas o corpo não tem o formato esperado."""

_client = httpx.Client(
    base_url=config.PROVIDER_BASE_URL,
    headers={"Authorization": f"Bearer {config.PROVIDER_API_KEY}"},
    timeout=httpx.Timeout(config.CHAT_TIMEOUT_S, connect=2.0),
)


def chat(messages: list[dict]) -> tuple[str, dict]:
    """Devolve o texto gerado e o objeto usage do provider."""
    with tracer.start_as_current_span(f"chat {config.CHAT_MODEL}", kind=SpanKind.CLIENT) as span:
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.provider.name", PROVIDER_NAME)
        span.set_attribute("gen_ai.request.model", config.CHAT_MODEL)
        capture_messages(span, "gen_ai.input.messages", messages)
        response = _client.post("/chat/completions", json={"model": config.CHAT_MODEL, "messages": messages},
                                timeout=httpx.Timeout(config.CHAT_TIMEOUT_S, connect=2.0))
        response.raise_for_status()
        try:
            body = response.json()
            text = body["choices"][0]["message"]["content"]
            usage = body.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderResponseError(f"resposta de chat fora do formato: {type(exc).__name__}") from exc
        span.set_attribute("gen_ai.response.model", body.get("model", config.CHAT_MODEL))
        span.set_attribute("gen_ai.usage.input_tokens", usage.get("prompt_tokens", 0))
        span.set_attribute("gen_ai.usage.output_tokens", usage.get("completion_tokens", 0))
        span.set_attribute("gen_ai.usage.cache_read.input_tokens",
                           (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
        capture_messages(span, "gen_ai.output.messages", [{"role": "assistant", "content": text}])
        return text, usage


def embed(texts: list[str]) -> list[list[float]]:
    with tracer.start_as_current_span(f"embeddings {config.EMBEDDING_MODEL}", kind=SpanKind.CLIENT) as span:
        span.set_attribute("gen_ai.operation.name", "embeddings")
        span.set_attribute("gen_ai.provider.name", PROVIDER_NAME)
        span.set_attribute("gen_ai.request.model", config.EMBEDDING_MODEL)
        span.set_attribute("app.embeddings.inputs", len(texts))
        response = _client.post("/embeddings", json={"model": config.EMBEDDING_MODEL, "input": texts},
                                timeout=httpx.Timeout(config.EMBEDDING_TIMEOUT_S, connect=2.0))
        response.raise_for_status()
        try:
            body = response.json()
            data = sorted(body["data"], key=lambda item: item["index"])
            vectors = [item["embedding"] for item in data]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ProviderResponseError(f"resposta de embeddings fora do formato: {type(exc).__name__}") from exc
        if len(vectors) != len(texts):
            raise ProviderResponseError(f"{len(vectors)} embeddings para {len(texts)} textos")
        span.set_attribute("gen_ai.usage.input_tokens", (body.get("usage") or {}).get("prompt_tokens", 0))
        return vectors
