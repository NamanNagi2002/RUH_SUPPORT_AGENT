"""OpenTelemetry setup. Exports OTLP HTTP to SigNoz or any OTLP collector."""
from __future__ import annotations

import logging
from urllib.parse import parse_qsl

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.core.config import get_settings

log = logging.getLogger(__name__)


def _parse_otlp_headers(raw: str) -> dict[str, str]:
    """OTEL_EXPORTER_OTLP_HEADERS is comma-separated 'k=v' pairs."""
    if not raw:
        return {}
    return dict(parse_qsl(raw.replace(",", "&"), keep_blank_values=False))


_PLACEHOLDER_OTLP_ENDPOINTS = {"http://localhost:4318", "http://127.0.0.1:4318"}


def install_tracing() -> None:
    settings = get_settings()
    resource = Resource.create(
        {
            SERVICE_NAME: "ruh-support-agent",
            "deployment.environment": settings.ENVIRONMENT,
        }
    )
    provider = TracerProvider(resource=resource)
    # Skip the OTLP exporter when pointed at the local placeholder — otherwise
    # the BatchSpanProcessor floods the logs every 5 seconds.
    if settings.OTEL_EXPORTER_OTLP_ENDPOINT not in _PLACEHOLDER_OTLP_ENDPOINTS:
        exporter = OTLPSpanExporter(
            endpoint=settings.OTEL_EXPORTER_OTLP_ENDPOINT,
            headers=_parse_otlp_headers(settings.OTEL_EXPORTER_OTLP_HEADERS),
        )
        provider.add_span_processor(BatchSpanProcessor(exporter))
        log.info("OTEL tracing installed; endpoint=%s", settings.OTEL_EXPORTER_OTLP_ENDPOINT)
    else:
        log.info("OTEL exporter disabled (placeholder endpoint %s)", settings.OTEL_EXPORTER_OTLP_ENDPOINT)
    trace.set_tracer_provider(provider)


def tracer():
    return trace.get_tracer("ruh-support-agent")
