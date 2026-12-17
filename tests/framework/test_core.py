import json
from dataclasses import FrozenInstanceError
from secrets import token_urlsafe

import httpx
import pytest

from apiqa.assertions import assert_empty, assert_json_schema, assert_status
from apiqa.auth import BearerAuth
from apiqa.client import ApiClient, TransportFailure
from apiqa.config import Settings
from apiqa.redaction import sanitize

pytestmark = pytest.mark.unit


def test_config_precedence_and_immutable():
    settings = Settings.resolve(
        {"base_url": "https://cli.test", "read": 9},
        {"APIQA_BASE_URL": "https://env.test", "APIQA_CONNECT": "3"},
    )
    assert settings.base_url == "https://cli.test"
    assert settings.connect == 3
    assert settings.read == 9
    with pytest.raises(FrozenInstanceError):
        settings.read = 7


@pytest.mark.parametrize(
    "url",
    [
        "",
        "file:///etc/passwd",
        "http://",
        "http://u:p@x",
        "http://x?q=s",
        "http://x/#s",
        "http://x/v1",
    ],
)
def test_invalid_base_url_rejected(url):
    with pytest.raises(ValueError, match="base_url"):
        Settings(base_url=url)


@pytest.mark.parametrize("url", ["http://example.test", "http://192.0.2.1", "http://[2001:db8::1]"])
def test_non_loopback_requires_https(url):
    with pytest.raises(ValueError, match="HTTPS outside loopback"):
        Settings(base_url=url)


@pytest.mark.parametrize(
    "url", ["http://localhost:8000", "http://127.0.0.1", "http://[::1]", "https://example.test"]
)
def test_local_http_and_remote_https_are_supported(url):
    assert Settings(base_url=url).base_url == url


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf"), True])
def test_invalid_timeout_rejected(value):
    with pytest.raises(ValueError, match="timeout"):
        Settings(read=value)


def test_config_environment_defaults():
    assert Settings.resolve({}, {}).read == 5
    assert (
        Settings.resolve({}, {"APIQA_BASE_URL": "https://env.test"}).base_url == "https://env.test"
    )
    with pytest.raises(ValueError, match="timeout"):
        Settings.resolve({}, {"APIQA_READ": "invalid"})


@pytest.mark.parametrize("code", [200, 201, 204, 400, 401, 403, 404, 409, 422, 500])
def test_request_preserves_input_response_and_auth(code):
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(code, content=b"not-json")

    with ApiClient(
        Settings(base_url="https://service.test"),
        auth=BearerAuth("synthetic-token"),
        transport=httpx.MockTransport(handler),
    ) as client:
        response = client.request("POST", "/v1/items", json={"unknown": None}, params={"x": "a b"})
    assert response.status_code == code
    assert response.content == b"not-json"
    assert json.loads(observed[0].content) == {"unknown": None}
    assert observed[0].headers["authorization"] == "Bearer synthetic-token"
    assert observed[0].url.params["x"] == "a b"
    assert observed[0].extensions["timeout"] == {"connect": 2, "read": 5, "write": 5, "pool": 2}


def test_raw_negative_request_and_no_automatic_refresh():
    calls = []

    def handler(request):
        calls.append(request.content)
        return httpx.Response(401)

    with ApiClient(Settings(), transport=httpx.MockTransport(handler)) as client:
        assert client.request("POST", "/", content=b"{invalid").status_code == 401
    assert calls == [b"{invalid"]


def test_close_releases_transport_even_on_error():
    class Transport(httpx.BaseTransport):
        closed = False

        def handle_request(self, request):
            raise RuntimeError("test")

        def close(self):
            self.closed = True

    transport = Transport()
    with pytest.raises(RuntimeError):
        with ApiClient(Settings(), transport=transport) as client:
            client.request("GET", "/")
    assert transport.closed


@pytest.mark.parametrize(
    "error", [httpx.ConnectError, httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout]
)
def test_transport_diagnostics_do_not_repeat_unsafe_error(error):
    def handler(request):
        raise error("password=CANARY", request=request)

    events = []
    with ApiClient(
        Settings(), transport=httpx.MockTransport(handler), recorder=events.append
    ) as client:
        with pytest.raises(TransportFailure) as exc:
            client.request("GET", "/", params={"token": "CANARY"})
    assert "CANARY" not in str(exc.value)
    assert events[0]["error"] == error.__name__
    assert "CANARY" not in json.dumps(events)


def test_safe_evidence_is_created_before_recorder():
    events = []
    with ApiClient(
        Settings(),
        recorder=events.append,
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"access_token": "CANARY", "message": "ok"},
                headers={"set-cookie": "CANARY"},
            )
        ),
    ) as client:
        client.request(
            "POST",
            "/login",
            json={"password": "CANARY", "username": "CANARY"},
            headers={"authorization": "Bearer CANARY"},
            params={"api_key": "CANARY"},
        )
    text = json.dumps(events)
    assert "CANARY" not in text
    assert events[0]["response"]["body"]["message"] == "ok"


def test_sanitize_unknown_nested_and_non_json_values():
    assert sanitize({"password": "CANARY", "unknown": "CANARY"}) == {
        "password": "[redacted]",
        "unknown": "[redacted]",
    }
    assert sanitize({"items": [{"id": "123", "secret": "CANARY"}]})["items"][0]["id"] == "123"
    assert sanitize("CANARY") == "[redacted]"
    assert sanitize(["CANARY"]) == ["[redacted]"]


def test_assertions_fail_without_dumping_response_secret():
    response = httpx.Response(500, text="CANARY")
    with pytest.raises(AssertionError) as exc:
        assert_status(response, 200)
    assert "CANARY" not in str(exc.value)
    with pytest.raises(AssertionError):
        assert_empty(response)
    assert_empty(httpx.Response(204))
    assert_status(httpx.Response(200), 200)


def test_json_schema_validates_formats_without_leaking_values():
    schema = {
        "type": "object",
        "required": ["id"],
        "properties": {"id": {"type": "string", "format": "uuid"}},
    }
    assert_json_schema({"id": "d84db27d-4497-4ab1-b9ef-dcb44971c515"}, schema)
    for data in [{}, {"id": "CANARY"}]:
        with pytest.raises(AssertionError) as exc:
            assert_json_schema(data, schema)
        assert "CANARY" not in str(exc.value)


def test_reflected_credentials_never_reach_recorder():
    # Generate a synthetic canary; no reusable token is stored in the repository.
    secret = token_urlsafe(24)
    events = []

    def handler(request):
        assert request.headers["authorization"] == "Bearer " + secret
        return httpx.Response(
            200,
            json={"message": "reflected: " + secret},
            headers={"x-request-id": secret, "retry-after": secret},
        )

    with ApiClient(
        Settings(),
        auth=BearerAuth(secret),
        transport=httpx.MockTransport(handler),
        recorder=events.append,
    ) as client:
        client.request("POST", "/auth", json={"password": secret})
    assert secret not in json.dumps(events)


def test_reflected_bearer_only_and_invalid_metadata_never_reach_recorder():
    secret = "m1-bearer-only-canary"
    events = []

    def handler(request):
        return httpx.Response(
            200,
            json={"message": secret},
            headers={"x-request-id": "arbitrary-correlation", "retry-after": "not-a-delay"},
        )

    with ApiClient(
        Settings(),
        auth=BearerAuth(secret),
        transport=httpx.MockTransport(handler),
        recorder=events.append,
    ) as client:
        client.request("GET", "/")
    assert secret not in json.dumps(events)
    assert "arbitrary-correlation" not in json.dumps(events)
    assert "not-a-delay" not in json.dumps(events)


@pytest.mark.parametrize(
    "url",
    [
        "http://x\n.evil",
        "http://x\t.evil",
        "http://x:65536",
        "http://x:abc",
        "http://a b",
        "http://@x",
    ],
)
def test_origin_rejects_stripped_or_malformed_components(url):
    with pytest.raises(ValueError, match="base_url"):
        Settings(base_url=url)


def test_json_schema_resolves_only_in_document_references(monkeypatch):
    attempted = []

    def fetch(uri):
        attempted.append(uri)
        return None

    monkeypatch.setattr("urllib.request.urlopen", fetch)
    with pytest.raises(AssertionError, match="reference"):
        assert_json_schema("value", {"$ref": "https://example.invalid/schema"})
    assert attempted == []
    schema = {"$ref": "#/$defs/name", "$defs": {"name": {"type": "string"}}}
    assert_json_schema("value", schema)
    with pytest.raises(AssertionError, match="type"):
        assert_json_schema(42, schema)


def test_records_only_safe_headers_and_omits_large_bodies():
    events = []
    secret = "synthetic-cookie-value"
    request_id = "d84db27d-4497-4ab1-b9ef-dcb44971c515"

    def handler(request):
        return httpx.Response(
            429,
            content=b"x" * 65537,
            headers={
                "Content-Type": "application/octet-stream",
                "Retry-After": "123",
                "X-Request-ID": request_id,
                "Set-Cookie": f"session={secret}; HttpOnly",
            },
        )

    with ApiClient(
        Settings(), transport=httpx.MockTransport(handler), recorder=events.append
    ) as client:
        for path in ("//other", "https://other.invalid"):
            with pytest.raises(ValueError, match="configured origin"):
                client.request("GET", path)
        assert (
            client.request("GET", "/", headers={"Cookie": f"session={secret}"}).status_code == 429
        )
    assert len(events) == 1
    assert secret not in json.dumps(events)
    assert events[0]["response"]["headers"] == {
        "content-type": "application/octet-stream",
        "retry-after": "123",
        "x-request-id": request_id,
    }
    assert len(json.dumps(events)) < 2048


def test_transport_diagnostics_handle_unread_stream():
    class Transport(httpx.BaseTransport):
        def handle_request(self, request):
            raise httpx.ConnectError("unread", request=request)

    events = []
    with ApiClient(Settings(), transport=Transport(), recorder=events.append) as client:
        with pytest.raises(TransportFailure, match="ConnectError"):
            client.request("POST", "/", content=iter([b"body"]))
    assert events[0]["request"]["body"] == "[redacted]"


def test_rejects_boolean_in_cli_timeout_override():
    with pytest.raises(ValueError, match="timeout"):
        Settings.resolve({"read": True}, {})


def test_unclassified_request_path_is_omitted_from_evidence():
    from apiqa.reporting import Evidence, current_evidence

    events = []
    evidence = Evidence()
    token = current_evidence.set(evidence)
    try:
        with ApiClient(
            Settings(),
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"id": "safe"})),
            recorder=events.append,
        ) as client:
            client.request("GET", "/documents/opaque-test-value")
    finally:
        current_evidence.reset(token)
    assert events[0]["path"] == "[redacted]"
    assert b"opaque-test-value" not in evidence.drain()
    assert events[0]["response"]["body"]["id"] == "safe"


@pytest.mark.parametrize("chunks", [[b"12", b"34"], [b"123", b"45", b"6"]])
def test_opt_in_response_limit_closes_chunked_stream(chunks):
    class Body(httpx.SyncByteStream):
        closed = False
        reads = 0

        def __iter__(self):
            for chunk in chunks:
                self.reads += 1
                yield chunk

        def close(self):
            self.closed = True

    body = Body()
    with ApiClient(
        Settings(),
        max_response_bytes=4,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=body)),
    ) as client:
        if sum(map(len, chunks)) > 4:
            with pytest.raises(TransportFailure, match="response body size limit"):
                client.request("GET", "/")
            assert body.reads == 2
        else:
            assert client.request("GET", "/").content == b"1234"
    assert body.closed


def test_bounded_response_preserves_auth_history_and_elapsed():
    class Challenge(httpx.Auth):
        def auth_flow(self, request):
            yield request
            yield request

    replies = iter(
        [
            httpx.Response(401, stream=httpx.ByteStream(b"retry")),
            httpx.Response(200, stream=httpx.ByteStream(b"ok")),
        ]
    )
    with ApiClient(
        Settings(),
        auth=Challenge(),
        max_response_bytes=8,
        transport=httpx.MockTransport(lambda request: next(replies)),
    ) as client:
        response = client.request("GET", "/")
    assert response.content == b"ok"
    assert response.elapsed.total_seconds() >= 0
    assert [reply.status_code for reply in response.history] == [401]


def test_bounded_response_limits_earlier_auth_rounds():
    class Challenge(httpx.Auth):
        requires_response_body = True

        def auth_flow(self, request):
            yield request
            yield request

    replies = iter([httpx.Response(401, content=b"too long"), httpx.Response(200, content=b"ok")])
    with ApiClient(
        Settings(),
        auth=Challenge(),
        max_response_bytes=4,
        transport=httpx.MockTransport(lambda request: next(replies)),
    ) as client:
        with pytest.raises(TransportFailure, match="response body size limit"):
            client.request("GET", "/")
    assert next(replies).status_code == 200


def test_transport_failure_from_injected_transport_has_fixed_diagnostic():
    def failed(request):
        raise TransportFailure("INTERNAL_TEST_FIXTURE")

    events = []
    with ApiClient(
        Settings(), transport=httpx.MockTransport(failed), recorder=events.append
    ) as client:
        with pytest.raises(TransportFailure, match="^TransportFailure$"):
            client.request("GET", "/")
    assert events[0]["error"] == "TransportFailure"
