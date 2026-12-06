from copy import deepcopy
from pathlib import Path

import httpx
import pytest

from apiqa.contracts import ContractError, OpenAPIContract

ECHO = Path("contracts/echo-api.openapi.yaml")


def test_checks_wire_request_and_response_without_leaking_body():
    contract = OpenAPIContract.load(ECHO)
    request = httpx.Request("POST", "http://localhost/echo", json={"message": "hello"})
    contract.validate_request(request)
    contract.validate_response(request, httpx.Response(200, json={"message": "hello"}))
    for response in (
        httpx.Response(209, json={}),
        httpx.Response(200, text="synthetic-canary"),
        httpx.Response(200, json=["synthetic-canary"]),
    ):
        with pytest.raises(ContractError, match="response") as caught:
            contract.validate_response(request, response)
        assert "synthetic-canary" not in str(caught.value)
    with pytest.raises(ContractError, match="request"):
        contract.validate_request(httpx.Request("POST", "http://localhost/echo", json=[]))


def test_rejects_references_that_leave_the_document(monkeypatch):
    attempted = []

    def fetch(uri):
        attempted.append(uri)
        pytest.fail("The document triggered retrieval")

    monkeypatch.setattr("urllib.request.urlopen", fetch)
    document = deepcopy(OpenAPIContract.load(ECHO).document)
    schema = document["paths"]["/echo"]["post"]["requestBody"]["content"]["application/json"]
    for ref in ("other.yaml#/User", "https://example.invalid/schema", "file:///tmp/schema"):
        schema["schema"] = {"$ref": ref}
        with pytest.raises(ContractError, match="reference"):
            OpenAPIContract(document)
    assert attempted == []


def test_rejects_invalid_document_bad_local_reference_and_bad_yaml(tmp_path):
    with pytest.raises(ContractError, match="document"):
        OpenAPIContract({})
    doc = deepcopy(OpenAPIContract.load(ECHO).document)
    schema = doc["paths"]["/echo"]["post"]["requestBody"]["content"]["application/json"]
    schema["schema"] = {"$ref": "#/components/schemas/Absent"}
    with pytest.raises(ContractError):
        OpenAPIContract(doc)
    invalid = tmp_path / "invalid.yaml"
    invalid.write_text("not: [valid")
    with pytest.raises(ContractError, match="document"):
        OpenAPIContract.load(invalid)


def test_drift_keeps_semantic_changes_and_ignores_only_server_origin():
    contract = OpenAPIContract.load(ECHO)
    doc = deepcopy(contract.document)
    doc["servers"] = [{"url": "http://127.0.0.1:8123"}]
    contract.assert_same_document(doc)
    doc["servers"] = [{"url": "http://127.0.0.1:8123/changed"}]
    with pytest.raises(ContractError, match="drift"):
        contract.assert_same_document(doc)
    doc.pop("servers")
    doc["paths"]["/ping"]["get"]["summary"] = "Changed summary"
    with pytest.raises(ContractError, match="drift"):
        contract.assert_same_document(doc)


def test_rejects_body_on_204_even_when_schema_omits_content():
    doc = deepcopy(OpenAPIContract.load(ECHO).document)
    doc["paths"]["/ping"]["get"]["responses"] = {"204": {"description": "Empty"}}
    contract = OpenAPIContract(doc)
    request = httpx.Request("GET", "http://localhost/ping")
    contract.validate_response(request, httpx.Response(204))
    with pytest.raises(ContractError, match="response"):
        contract.validate_response(request, httpx.Response(204, content=b"unexpected"))


def test_rejects_nonlocal_discriminator_mapping_before_any_retrieval(monkeypatch):
    attempted = []

    def fetch(uri):
        attempted.append(uri)
        pytest.fail("A runtime validator attempted external retrieval")

    monkeypatch.setattr("jsonschema_path.handlers.urllib.urlopen", fetch)
    document = OpenAPIContract.load(ECHO).document
    schema = document["paths"]["/echo"]["post"]["requestBody"]["content"]["application/json"]
    schema["schema"] = {
        "type": "object",
        "oneOf": [{"type": "object"}],
        "discriminator": {
            "propertyName": "kind",
            "mapping": {"external": "https://example.invalid/schema"},
        },
    }
    with pytest.raises(ContractError, match="reference"):
        OpenAPIContract(document)
    assert attempted == []


@pytest.mark.parametrize(
    "extra",
    [{"$schema": "https://example.invalid/synthetic-canary"}, {"pattern": "[synthetic-canary"}],
)
@pytest.mark.parametrize("direction", ["request", "response"])
def test_invalid_schema_diagnostics_do_not_repeat_untrusted_text(extra, direction):
    document = OpenAPIContract.load(ECHO).document
    operation = document["paths"]["/echo"]["post"]
    node = operation["requestBody"] if direction == "request" else operation["responses"]["200"]
    node["content"]["application/json"]["schema"] = {"type": "string", **extra}
    request = httpx.Request("POST", "http://localhost/echo", json="value")
    with pytest.raises(ContractError) as err:
        contract = OpenAPIContract(document)
        if direction == "request":
            contract.validate_request(request)
        else:
            contract.validate_response(request, httpx.Response(200, json="value"))
    assert "synthetic-canary" not in str(err.value)


def test_runtime_registry_has_no_external_loader_even_without_preflight(monkeypatch):
    attempted = []

    def fetch(uri):
        attempted.append(uri)
        pytest.fail("A resolver attempted external retrieval")

    monkeypatch.setattr("jsonschema_path.retrievers.urlopen", fetch)
    monkeypatch.setattr("jsonschema_path.handlers.urllib.urlopen", fetch)
    monkeypatch.setattr("apiqa.contracts._check_references", lambda doc: None)
    doc = OpenAPIContract.load(ECHO).document
    media = doc["paths"]["/echo"]["post"]["requestBody"]["content"]["application/json"]
    media["schema"] = {
        "type": "object",
        "oneOf": [{"type": "object"}],
        "discriminator": {
            "propertyName": "kind",
            "mapping": {"external": "https://example.invalid/schema"},
        },
    }
    with pytest.raises(ContractError):
        contract = OpenAPIContract(doc)
        contract.validate_request(
            httpx.Request("POST", "http://localhost/echo", json={"kind": "external"})
        )
    assert attempted == []


def test_reference_does_not_allow_schema_to_change_its_base():
    doc = OpenAPIContract.load(ECHO).document
    schema = doc["paths"]["/echo"]["post"]["requestBody"]["content"]["application/json"]
    schema["schema"]["$id"] = "https://example.invalid/another-base"
    with pytest.raises(ContractError, match="base"):
        OpenAPIContract(doc)


def test_drift_reports_invalid_server_metadata_safely():
    contract = OpenAPIContract.load(ECHO)
    changed = contract.document
    changed["servers"] = [{"url": "http://[invalid"}]
    with pytest.raises(ContractError, match="invalid server metadata"):
        contract.assert_same_document(changed)
