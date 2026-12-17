"""Composable HTTP boundary."""

import json
import re
from collections.abc import Callable, Iterator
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


class _ResponseTooLarge(TransportFailure):
    """A transport-owned byte limit was reached."""


class _UnsupportedEncoding(TransportFailure):
    """The bounded transport received a compressed response."""


class _BoundedStream(httpx.SyncByteStream):
    def __init__(self, stream: httpx.SyncByteStream, limit: int) -> None:
        self._stream = stream
        self._limit = limit

    def __iter__(self) -> Iterator[bytes]:
        received = 0
        for chunk in self._stream:
            received += len(chunk)
            if received > self._limit:
                raise _ResponseTooLarge
            yield chunk

    def close(self) -> None:
        self._stream.close()


class _BoundedTransport(httpx.BaseTransport):
    def __init__(self, transport: httpx.BaseTransport, limit: int) -> None:
        self._transport = transport
        self._limit = limit

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        # HTTPX may read intermediate authentication responses before returning to ApiClient.
        request.headers["Accept-Encoding"] = "identity"
        response = self._transport.handle_request(request)
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            response.close()
            raise _UnsupportedEncoding
        if response.is_stream_consumed:
            if len(response.content) > self._limit:
                response.close()
                raise _ResponseTooLarge
        elif isinstance(response.stream, httpx.SyncByteStream):
            response.stream = _BoundedStream(response.stream, self._limit)
        return response

    def close(self) -> None:
        self._transport.close()


class ApiClient:
    def __init__(
        self,
        settings: Settings,
        *,
        auth: httpx.Auth | None = None,
        transport: httpx.BaseTransport | None = None,
        recorder: Callable[[dict[str, Any]], None] | None = None,
        max_response_bytes: int | None = None,
    ) -> None:
        if max_response_bytes is not None and (
            type(max_response_bytes) is not int or max_response_bytes < 1
        ):
            raise ValueError("max_response_bytes must be a positive integer")
        if max_response_bytes is not None:
            underlying = (
                transport if transport is not None else httpx.HTTPTransport(trust_env=False)
            )
            transport = _BoundedTransport(underlying, max_response_bytes)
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
        except (httpx.RequestError, TransportFailure) as exc:
            if isinstance(exc, _ResponseTooLarge):
                diagnostic = "response body size limit"
            elif isinstance(exc, _UnsupportedEncoding):
                diagnostic = "unsupported response encoding"
            elif isinstance(exc, httpx.RequestError):
                diagnostic = type(exc).__name__
            else:
                diagnostic = "TransportFailure"
            self._record(request, started, error=diagnostic)
            raise TransportFailure(diagnostic) from None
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
            "path": REDACTED,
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
