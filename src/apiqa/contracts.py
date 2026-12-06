"""Validate wire exchanges against explicit, self-contained OpenAPI documents."""

import json
import re
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx
import yaml
from jsonschema_path import SchemaPath
from jsonschema_path.accessors import SchemaAccessor
from openapi_core import Config, OpenAPI
from openapi_core.datatypes import RequestParameters
from openapi_core.exceptions import OpenAPIError
from openapi_spec_validator import OpenAPIV31SpecValidator
from openapi_spec_validator.validation.exceptions import (
    OpenAPIValidationError,
    ValidatorDetectError,
)
from referencing import Registry
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012
from werkzeug.datastructures import Headers, ImmutableMultiDict


class ContractError(AssertionError):
    """The document or a wire exchange violates the contract."""


def _nodes(value: Any) -> Iterator[dict[str, Any]]:
    pending = [value]
    visited: set[int] = set()
    while pending:
        node = pending.pop()
        if not isinstance(node, (dict, list)) or id(node) in visited:
            continue
        visited.add(id(node))
        if isinstance(node, dict):
            yield node
            pending.extend(node.values())
        else:
            pending.extend(node)


def _check_references(document: dict[str, Any]) -> None:
    for node in _nodes(document):
        if "$id" in node:
            raise ContractError("OpenAPI schema reference base changes are unsupported")
        references = [node[key] for key in ("$ref", "$dynamicRef", "$recursiveRef") if key in node]
        discriminator = node.get("discriminator")
        if isinstance(discriminator, dict) and isinstance(
            mapping := discriminator.get("mapping"), dict
        ):
            references.extend(mapping.values())
        for reference in references:
            if not isinstance(reference, str) or not reference.startswith("#/"):
                raise ContractError("OpenAPI references must be in-document JSON pointers")
            target: Any = document
            try:
                for part in unquote(reference[2:]).split("/"):
                    name = part.replace("~1", "/").replace("~0", "~")
                    target = target[int(name)] if isinstance(target, list) else target[name]
            except (ValueError, KeyError, TypeError, IndexError):
                raise ContractError("OpenAPI document contains an unresolved reference") from None


@dataclass
class _Request:
    host_url: str
    path: str
    method: str
    content_type: str
    body: bytes | None
    parameters: RequestParameters

    @classmethod
    def from_httpx(cls, request: httpx.Request) -> "_Request":
        url = request.url
        origin = str(url.copy_with(path="/", query=None, fragment=None)).rstrip("/")
        return cls(
            origin,
            url.path,
            request.method.lower(),
            request.headers.get("content-type", "").lower(),
            request.content or None,
            RequestParameters(
                query=ImmutableMultiDict(url.params.multi_items()),
                header=Headers(request.headers.multi_items()),
                cookie=ImmutableMultiDict(_cookies(request)),
            ),
        )


def _cookies(request: httpx.Request) -> list[tuple[str, str]]:
    from http.cookies import SimpleCookie

    cookies = SimpleCookie()
    cookies.load(request.headers.get("cookie", ""))
    return [(name, cookie.value) for name, cookie in cookies.items()]


@dataclass
class _Response:
    status_code: int
    content_type: str
    headers: Headers
    data: bytes | None

    @classmethod
    def from_httpx(cls, response: httpx.Response) -> "_Response":
        return cls(
            response.status_code,
            response.headers.get("content-type", "").lower(),
            Headers(response.headers.multi_items()),
            response.content or None,
        )


def _for_comparison(document: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(document)
    for server in result.setdefault("servers", [{"url": "/"}]):
        url = urlsplit(server["url"])
        if url.scheme in {"http", "https"} and url.hostname:
            server["url"] = url._replace(scheme="", netloc="", path=url.path or "/").geturl()
    return result


class OpenAPIContract:
    def __init__(self, document: dict[str, Any]) -> None:
        if not isinstance(document, dict) or not str(document.get("openapi")).startswith("3.1."):
            raise ContractError("Invalid OpenAPI document")
        self._document = deepcopy(document)
        _check_references(self._document)
        try:
            registry = Registry().with_resource("", DRAFT202012.create_resource(self._document))
            spec = SchemaPath(SchemaAccessor(self._document, registry.resolver()), separator="#")
            OpenAPIV31SpecValidator(spec).validate()
            json_media: dict[str, Callable[[bytes], Any]] = {
                name: json.loads
                for node in _nodes(self._document)
                if isinstance(content := node.get("content"), dict)
                for name in content
                if isinstance(name, str)
                and name.startswith("application/")
                and name.endswith("+json")
            }
            self._openapi = OpenAPI(
                spec,
                # Runtime supports None to skip the second, default-resolver spec check.
                config=Config(
                    spec_validator_cls=None,  # type: ignore[arg-type]
                    extra_media_type_deserializers=json_media,
                ),
            )
        except (
            OpenAPIError,
            OpenAPIValidationError,
            ValidatorDetectError,
            Unresolvable,
            RecursionError,
            re.PatternError,
            ValueError,
        ):
            raise ContractError("Invalid OpenAPI document") from None

    @property
    def document(self) -> dict[str, Any]:
        return deepcopy(self._document)

    @classmethod
    def load(cls, path: Path) -> "OpenAPIContract":
        try:
            document = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError, RecursionError):
            raise ContractError("Unable to read OpenAPI document") from None
        return cls(document)

    def validate_request(self, request: httpx.Request) -> None:
        try:
            self._openapi.validate_request(_Request.from_httpx(request))
        except (
            OpenAPIError,
            httpx.RequestNotRead,
            Unresolvable,
            re.PatternError,
            ValueError,
            RecursionError,
        ):
            raise ContractError("OpenAPI request validation failed") from None

    def validate_response(self, request: httpx.Request, response: httpx.Response) -> None:
        try:
            adapted = _Response.from_httpx(response)
            if adapted.status_code in {204, 304} and adapted.data:
                raise ContractError("OpenAPI response must not contain a body")
            self._openapi.validate_response(_Request.from_httpx(request), adapted)
        except (
            OpenAPIError,
            httpx.RequestNotRead,
            httpx.ResponseNotRead,
            Unresolvable,
            re.PatternError,
            ValueError,
            RecursionError,
        ):
            raise ContractError(
                f"OpenAPI response validation failed (HTTP {response.status_code})"
            ) from None

    def assert_same_document(self, document: dict[str, Any]) -> None:
        try:
            canonical = _for_comparison(self._document)
            live = _for_comparison(document)
        except (AttributeError, TypeError, KeyError, ValueError):
            raise ContractError("OpenAPI document drift: invalid server metadata") from None
        changes = sorted(
            key
            for key in canonical.keys() | live.keys()
            if key not in canonical or key not in live or canonical[key] != live[key]
        )
        if changes:
            safe_sections = {
                "openapi",
                "info",
                "paths",
                "components",
                "servers",
                "security",
                "tags",
            }
            sections = ", ".join(sorted(set(changes) & safe_sections)) or "other sections"
            raise ContractError(f"OpenAPI document drift: {sections}")
