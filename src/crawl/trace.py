"""Local tracing with OpenTelemetry. Off unless configure() is called.

Spans carry names, sizes, hashes and outcomes. Attribute names that could hold
a secret, a prompt or a response body are refused, so they cannot be added by
mistake. Output stays on the local disk; nothing is uploaded.
"""

import re
from contextlib import contextmanager
from pathlib import Path

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

SENSITIVE = {
    "token", "authorization", "secret", "password", "key", "apikey", "prompt", "body", "cookie",
    "header", "headers", "text", "content",
}  # fmt: skip
MAX_VALUE_CHARS = 200
_provider: TracerProvider | None = None


def configure(provider: TracerProvider | None) -> None:
    """Send spans to this provider, or turn tracing off with None."""
    global _provider
    _provider = provider


def local_provider(path: Path) -> TracerProvider:
    """A provider that appends one JSON object per finished span to a local file."""
    handle = Path(path).open("a", encoding="utf-8")  # noqa: SIM115 - lives as long as the provider
    exporter = ConsoleSpanExporter(out=handle, formatter=lambda s: s.to_json(indent=None) + "\n")
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider


def _clean(key: str, value):
    if SENSITIVE & set(re.split(r"[_.\-]", key.lower())) and not key.endswith("_sha256"):
        raise ValueError(f"span attribute {key!r} is not allowed: it could carry sensitive data")
    if isinstance(value, bool | int | float):
        return value
    return str(value)[:MAX_VALUE_CHARS]


class Span:
    def __init__(self, inner=None) -> None:
        self._inner = inner

    def set(self, key: str, value) -> None:
        value = _clean(key, value)
        if self._inner is not None and value is not None:
            self._inner.set_attribute(key, value)


@contextmanager
def span(name: str, **attributes):
    """Record one operation. Exceptions are noted by type only and re-raised."""
    cleaned = {k: _clean(k, v) for k, v in attributes.items() if v is not None}
    if _provider is None:
        yield Span()
        return
    tracer = _provider.get_tracer("crawl")
    with tracer.start_as_current_span(name, attributes=cleaned) as inner:
        try:
            yield Span(inner)
        except BaseException as exc:
            inner.set_attribute("error", type(exc).__name__)
            raise
