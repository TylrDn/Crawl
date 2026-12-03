"""Fake model provider for tests. It never calls a real service and costs nothing real."""

from crawl.model import Completion, ModelError, Usage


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


def lexical_judge(prompt: str) -> dict:
    """Stand-in entailment judge: supported only if the claim's longer words occur
    in the evidence. It exercises the plumbing; it is not evidence about any real model.
    """
    claim_text = prompt.split("<claim>")[1].split("</claim>")[0].casefold()
    evidence = prompt.split("</claim>")[1].casefold()
    words = [w.strip(".,:") for w in claim_text.split() if len(w.strip(".,:")) > 3]
    ok = all(w in evidence for w in words)
    return {"verdict": "supported" if ok else "unsupported", "reason": "lexical stand-in"}


def describing_model(prompt: str) -> dict:
    """Stand-in strong model. For a fit prompt it quotes the start of the first
    evidence block and scores by a keyword; for an entailment prompt it defers to
    lexical_judge. Deterministic, free, and not a claim about real model quality.
    """
    if "<claim>" in prompt:
        return lexical_judge(prompt)
    block = prompt.split("<evidence id=")[1]
    evidence_id = int(block.split('"')[1])
    text = block.split(">", 1)[1].split("</evidence>")[0]
    first = text.split("\n")[0].replace("&lt;", "<").replace("&gt;", ">")
    quote = first[:60]
    claims = [{"text": quote, "quotes": [{"evidence_id": evidence_id, "quote": quote}]}]
    return {"fit": 0.9 if "agent" in text.casefold() else 0.2, "claims": claims}
