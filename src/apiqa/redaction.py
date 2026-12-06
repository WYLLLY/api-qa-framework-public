"""Evidence must be sanitized before publication."""

import re
from collections.abc import Iterator
from typing import Any

SAFE_FIELDS = frozenset(
    {
        "id",
        "project_id",
        "user_id",
        "owner_id",
        "name",
        "title",
        "status",
        "priority",
        "total",
        "limit",
        "offset",
        "message",
        "items",
        "created_at",
        "role",
    }
)
REDACTED = "[redacted]"
_SECRET_FIELD = re.compile(r"password|passwd|secret|token|credential|authorization|apikey|cookie")


def is_secret_field(name: str) -> bool:
    return bool(_SECRET_FIELD.search(re.sub(r"[^a-z]", "", name.lower())))


def credentials(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            if is_secret_field(str(key)) and isinstance(item, str) and item:
                yield item
            yield from credentials(item)
    elif isinstance(value, list):
        for item in value:
            yield from credentials(item)


def scrub(value: Any, secrets: set[str]) -> Any:
    if isinstance(value, str):
        return REDACTED if any(secret in value for secret in secrets) else value
    if isinstance(value, dict):
        return {scrub(key, secrets): scrub(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [scrub(item, secrets) for item in value]
    return value


def sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): sanitize(item)
            if key in SAFE_FIELDS and isinstance(item, (dict, list))
            else item
            if key in SAFE_FIELDS and isinstance(item, (str, int, float, bool, type(None)))
            else REDACTED
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    return REDACTED
