"""Composable HTTP boundary."""

import json
import re
from collections.abc import Callable
from time import perf_counter
from typing import Any

import httpx

from apiqa.config import Settings
from apiqa.redaction import REDACTED, credentials, is_secret_field, sanitize, scrub
from apiqa.reporting import current_evidence


def _json_body(content: bytes) -> Any:
    if len(content) > 65536:
        return "[body omitted: size limit]"
    try:
        return json.loads(content)
    except (ValueError, RecursionError):
        return REDACTED


def _headers(headers: httpx.Headers) -> dict[str, str]:
    result = {}
    media_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if re.fullmatch(r"[a-z0-9.+-]{1,48}/[a-z0-9.+-]{1,64}", media_type):
        result["content-type"] = media_type
    request_id = headers.get("x-request-id", "")
    if re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", request_id):
        result["x-request-id"] = request_id
    delay = headers.get("retry-after", "")
    if re.fullmatch(r"[0-9]{1,8}", delay):
        result["retry-after"] = delay
    return result


def _header_secrets(headers: httpx.Headers) -> set[str]:
    result: set[str] = set()
    for key, value in headers.multi_items():
        if value and is_secret_field(key):
            result.add(value)
            if key == "authorization" and " " in value:
                result.add(value.split(" ", 1)[1])
            if key in {"cookie", "set-cookie"}:
                result.update(
                    part.split("=", 1)[1].strip()
                    for part in value.split(";")
                    if "=" in part and part.split("=", 1)[1].strip()
                )
    return result


class TransportFailure(RuntimeError):
    """Safe transport diagnostic without an unsanitized request repr."""


class ApiClient:
    def __init__(
        self,
        settings: Settings,
        *,
        auth: httpx.Auth | None = None,
        transport: httpx.BaseTransport | None = None,
        recorder: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._evidence = current_evidence.get()
        self._recorder = recorder
        self._http = httpx.Client(
            base_url=settings.base_url,
            auth=auth,
            transport=transport,
            timeout=httpx.Timeout(
                connect=settings.connect,
                read=settings.read,
                write=settings.write,
                pool=settings.pool,
            ),
            trust_env=False,
            follow_redirects=False,
        )

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("path must be an absolute path on the configured origin")
        started = perf_counter()
        request = self._http.build_request(method, path, **kwargs)
        try:
            response = self._http.send(request)
        except httpx.RequestError as exc:
            self._record(request, started, error=type(exc).__name__)
            raise TransportFailure(type(exc).__name__) from None
        self._record(response.request, started, response=response)
        return response

    def _record(
        self,
        request: httpx.Request,
        started: float,
        *,
        response: httpx.Response | None = None,
        error: str | None = None,
    ) -> None:
        if self._recorder is None and self._evidence is None:
            return
        try:
            body = _json_body(request.content)
        except httpx.RequestNotRead:
            body = REDACTED
        secrets = _header_secrets(request.headers) | set(credentials(body))
        secrets.update(
            value
            for key, value in request.url.params.multi_items()
            if value and is_secret_field(key)
        )
        event: dict[str, Any] = {
            "method": request.method,
            "path": request.url.path[:256],
            "query": {key: REDACTED for key in request.url.params},
            "request": {"headers": _headers(request.headers), "body": sanitize(body)},
            "duration_ms": round((perf_counter() - started) * 1000, 3),
        }
        if response is not None:
            body = _json_body(response.content)
            secrets.update(credentials(body))
            secrets.update(_header_secrets(response.headers))
            event["status"] = response.status_code
            event["response"] = {"headers": _headers(response.headers), "body": sanitize(body)}
        if error is not None:
            event["error"] = error
        sanitized = scrub(event, secrets)
        if self._evidence is not None:
            self._evidence.secrets.update(secrets)
            self._evidence.record(sanitized)
        if self._recorder is not None:
            self._recorder(sanitized)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "ApiClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
