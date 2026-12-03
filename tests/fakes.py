"""Fake model provider for tests. It never calls a real service and costs nothing real."""

from crawl.model import Completion, ModelError, Usage
from crawl.offline import describing_model, lexical_judge

__all__ = ["FakeModel", "describing_model", "lexical_judge"]


class FakeModel:
    """Answers from a script or a function; prices every call at fixed rates."""

    def __init__(self, respond, *, name="fake-small", usd_per_token=0.001, fail_first=0):
        self.respond, self.name, self.rate = respond, name, usd_per_token
        self.fail_first, self.prompts = fail_first, []

    def estimate(self, prompt: str, max_output_tokens: int) -> float:
        return (len(prompt.split()) + max_output_tokens) * self.rate

    def complete(self, prompt: str, *, max_output_tokens: int, schema=None) -> Completion:
        self.prompts.append(prompt)
        if self.fail_first > 0:
            self.fail_first -= 1
            raise ModelError("fake transient failure")
        data = self.respond(prompt) if callable(self.respond) else self.respond.pop(0)
        used = Usage(len(prompt.split()), min(max_output_tokens, 5), 0.0)
        cost = (used.input_tokens + used.output_tokens) * self.rate
        usage = Usage(used.input_tokens, used.output_tokens, cost)
        return Completion(text=str(data), data=data, usage=usage, model=self.name)
