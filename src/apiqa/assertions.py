"""Focused assertions, independent of application models."""

from typing import Any

import httpx
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry
from referencing.exceptions import Unresolvable


def assert_status(response: httpx.Response, expected: int) -> None:
    if response.status_code != expected:
        raise AssertionError(f"Expected HTTP {expected}, received {response.status_code}")


def assert_empty(response: httpx.Response) -> None:
    if response.content:
        raise AssertionError("Expected an empty response body")


def assert_json_schema(payload: Any, schema: dict[str, Any]) -> None:
    validator = Draft202012Validator(schema, format_checker=FormatChecker(), registry=Registry())
    try:
        errors = list(validator.iter_errors(payload))
    except Unresolvable:
        raise AssertionError("JSON schema reference could not be resolved locally") from None
    if errors:
        raise AssertionError(
            "JSON schema validation failed: " + ", ".join(str(error.validator) for error in errors)
        ) from None
