"""Bounded diagnostic collection with no pytest or application dependency."""

import json
from collections import deque
from contextvars import ContextVar
from urllib.parse import quote

from apiqa.redaction import REDACTED, scrub

MAX_ATTACHMENT_BYTES = 64 * 1024


def sanitize_text(text: str, secrets: set[str]) -> str:
    variants = set()
    for secret in filter(None, secrets):
        variants.update(
            {secret, quote(secret, safe="", errors="surrogatepass"), json.dumps(secret)[1:-1]}
        )
    for secret in sorted(variants, key=lambda value: (-len(value), value)):
        text = text.replace(secret, REDACTED)
    return text


class Evidence:
    def __init__(self) -> None:
        self.secrets: set[str] = set()
        self._events: deque[dict[str, object]] = deque(maxlen=32)

    def record(self, event: dict[str, object]) -> None:
        self._events.append(event)

    def drain(self) -> bytes:
        serialized: deque[bytes] = deque()
        remaining = MAX_ATTACHMENT_BYTES - 2
        for event in reversed(self._events):
            payload = json.dumps(scrub(event, self.secrets), ensure_ascii=True).encode("ascii")
            if len(payload) + 1 > remaining:
                continue
            serialized.appendleft(payload)
            remaining -= len(payload) + 1
        self._events.clear()
        return b"[" + b",".join(serialized) + b"]"


current_evidence: ContextVar[Evidence | None] = ContextVar("apiqa_evidence", default=None)
