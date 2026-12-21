"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (ADR 0005).

A aplicação decide o que capturar; o Collector redige CPF e salário antes de exportar para o
Jaeger. Conteúdo (pergunta, mensagens enviadas ao modelo, resposta) só entra no trace pelas
funções `capture*` deste módulo, que respeitam config.CAPTURE_CONTENT.
"""

import json

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


def capture(span: trace.Span, key: str, value: str) -> None:
    """Grava conteúdo no span só quando o ambiente permite (development)."""
    if config.CAPTURE_CONTENT:
        span.set_attribute(key, value)


def capture_messages(span: trace.Span, key: str, messages: list[dict]) -> None:
    """Mensagens no formato das GenAI semantic conventions (gen_ai.input/output.messages)."""
    if config.CAPTURE_CONTENT:
        payload = [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages]
        span.set_attribute(key, json.dumps(payload, ensure_ascii=False))
