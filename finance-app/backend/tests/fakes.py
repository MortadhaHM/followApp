"""A scripted stand-in for the OpenAI client, so tests never call a real model."""

import hashlib
import json
from types import SimpleNamespace as NS


def _fake_vector(text: str, dim: int = 3072) -> list[float]:
    """Deterministic pseudo-embedding: texts sharing words get similar vectors."""
    vec = [0.0] * dim
    for word in text.lower().replace(";", " ").replace(":", " ").split():
        h = int(hashlib.md5(word.encode()).hexdigest(), 16)
        vec[h % 768] += 1.0
    return vec


class FakeClient:
    def __init__(self, script: list[dict]):
        """script: list of turns, each {"tool_calls": [(name, args), ...]} or {"content": "..."}."""
        self.script = list(script)
        self.requests: list[dict] = []
        self.chat = NS(completions=NS(create=self._create))
        self.embeddings = NS(create=self._embed)

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        turn = self.script.pop(0)
        calls = [
            NS(id=f"call_{i}", function=NS(name=name, arguments=json.dumps(args)))
            for i, (name, args) in enumerate(turn.get("tool_calls", []))
        ]
        msg = NS(content=turn.get("content"), tool_calls=calls or None)
        return NS(choices=[NS(message=msg)])

    def _embed(self, model, input):
        return NS(data=[NS(index=i, embedding=_fake_vector(t)) for i, t in enumerate(input)])
