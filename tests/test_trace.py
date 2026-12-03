import json

import httpx
import pytest
from fakes import FakeModel
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from crawl import trace
from crawl.fetch import Fetcher
from crawl.github import GitHubClient
from crawl.model import Budget, Router

SECRET_TOKEN = "ghp_SuperSecretTokenValue123"
PROMPT_MARKER = "PRIVATE-PROMPT-TEXT-7731"


class Quota:
    def acquire(self, key, **limits):
        return 0.0

    def block(self, key, seconds):
        pass


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.configure(provider)
    yield exporter
    trace.configure(None)


def router():
    model = FakeModel(lambda p: {"ok": "yes"})
    return Router(small=model, strong=model, budget=Budget(10.0), sleep=lambda s: None)


def search_page(request):
    body = {"total_count": 1, "incomplete_results": False, "items": [{"full_name": "o/a"}]}
    return httpx.Response(200, json=body)


def by_name(exporter):
    return {s.name: s for s in exporter.get_finished_spans()}


def test_model_calls_are_spans_nested_under_the_run(spans):
    with trace.span("run", run_id="r1"):
        router().call("small", f"judge this {PROMPT_MARKER}", max_output_tokens=5)
    found = by_name(spans)
    call, run = found["model.call"], found["run"]
    assert call.parent.span_id == run.context.span_id
    assert call.attributes["tier"] == "small" and call.attributes["model"] == "fake-small"
    assert call.attributes["cost_usd"] > 0 and call.attributes["input_tokens"] == 3
    assert len(call.attributes["prompt_sha256"]) == 64


def test_tool_calls_are_spans_too(spans):
    gh = GitHubClient(transport=httpx.MockTransport(search_page), quota=Quota(), token=SECRET_TOKEN)
    fetcher = Fetcher(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text="hi")),
        quota=Quota(),
        user_agent="CrawlBot/0.1 (+https://example.org/bot)",
        resolve=lambda host: ["93.184.216.34"],
    )
    with trace.span("run"):
        gh.search_repositories("crawler")
        fetcher.fetch("https://example.com/a")
    found = by_name(spans)
    search, fetch = found["tool.github.search"], found["tool.http.fetch"]
    assert search.attributes["status"] == 200 and search.attributes["page"] == 1
    assert fetch.attributes["outcome"] == "ok" and fetch.attributes["host"] == "example.com"
    assert {search.parent.span_id, fetch.parent.span_id} == {found["run"].context.span_id}


def test_failed_calls_still_close_their_span_with_the_error_type(spans):
    from crawl.model import ModelError

    dead = FakeModel(lambda p: {}, fail_first=9)
    r = Router(small=dead, strong=dead, budget=Budget(10.0), sleep=lambda s: None, max_attempts=2)
    with pytest.raises(ModelError):
        r.call("small", "x", max_output_tokens=1)
    assert by_name(spans)["model.call"].attributes["error"] == "ModelError"


def test_secrets_and_prompt_text_never_reach_the_trace(spans, tmp_path):
    path = tmp_path / "trace.jsonl"
    trace.configure(trace.local_provider(path))
    gh = GitHubClient(transport=httpx.MockTransport(search_page), quota=Quota(), token=SECRET_TOKEN)
    with trace.span("run"):
        gh.search_repositories("crawler")
        router().call("strong", f"judge {PROMPT_MARKER}", max_output_tokens=5)
    text = path.read_text()
    names = [json.loads(line)["name"] for line in text.splitlines()]
    assert sorted(names) == ["model.call", "run", "tool.github.search"]
    assert SECRET_TOKEN not in text and PROMPT_MARKER not in text
    assert "authorization" not in text.casefold()


@pytest.mark.parametrize("key", ["token", "authorization", "api_key", "prompt", "password", "body"])
def test_sensitive_attribute_names_are_refused(spans, key):
    with pytest.raises(ValueError, match="not allowed"):
        with trace.span("x", **{key: "value"}):
            pass


def test_long_values_are_truncated(spans):
    with trace.span("x", query="q" * 1000):
        pass
    assert len(by_name(spans)["x"].attributes["query"]) == 200


def test_tracing_is_optional():
    trace.configure(None)
    with trace.span("x", anything=1) as current:
        current.set("more", 2)  # no provider: nothing is recorded and nothing breaks
    assert router().call("small", "x", max_output_tokens=1).data == {"ok": "yes"}
