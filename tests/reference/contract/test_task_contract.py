from pathlib import Path

import pytest

from apiqa.assertions import assert_status
from apiqa.contracts import OpenAPIContract

pytestmark = pytest.mark.contract


@pytest.fixture(scope="module")
def contract():
    return OpenAPIContract.load(Path("contracts/task-api.openapi.yaml"))


def test_live_document_matches_canonical(runtime, contract):
    with runtime.client() as client:
        response = client.request("GET", "/openapi.json")
    assert_status(response, 200)
    contract.assert_same_document(response.json())


def test_each_operation_is_exercised_over_tcp(scenario, contract):
    def checked(client, method, path, status, *, valid=True, **kwargs):
        response = client.request(method, path, **kwargs)
        assert_status(response, status)
        if valid:
            contract.validate_request(response.request)
        contract.validate_response(response.request, response)
        return response

    with scenario.client() as anonymous, scenario.client("owner") as owner:
        checked(anonymous, "GET", "/health/live", 200)
        checked(anonymous, "GET", "/health/ready", 200)
        checked(
            anonymous,
            "POST",
            "/v1/auth/login",
            200,
            json={"username": "owner", "password": scenario.password},
        )
        checked(owner, "GET", "/v1/me", 200)
        checked(owner, "GET", "/v1/projects", 200, params={"limit": 1})
        project = checked(owner, "POST", "/v1/projects", 201, json={"name": "Contract"})
        path = "/v1/projects/" + project.json()["id"]
        checked(owner, "GET", path, 200)
        checked(owner, "PATCH", path, 200, json={"name": "Updated"})
        member = path + f"/members/{scenario.actors['other']}"
        checked(owner, "PUT", member, 200, json={"role": "viewer"})
        with scenario.client("other") as viewer:
            checked(viewer, "POST", path + "/tasks", 403, json={"title": "Forbidden"})
        checked(
            owner,
            "POST",
            path + "/tasks",
            415,
            valid=False,
            content=b"plain",
            headers={"Content-Type": "text/plain"},
        )
        checked(owner, "DELETE", member, 204)
        checked(owner, "GET", path + "/tasks", 200, params={"status": "todo"})
        task = checked(owner, "POST", path + "/tasks", 201, json={"title": "valid"})
        task_path = "/v1/tasks/" + task.json()["id"]
        checked(owner, "GET", task_path, 200)
        checked(owner, "PATCH", task_path, 200, json={"description": None})
        checked(owner, "PATCH", task_path, 409, json={"status": "done"})
        checked(owner, "PATCH", task_path, 422, valid=False, json={})
        checked(
            owner,
            "POST",
            path + "/tasks",
            400,
            valid=False,
            content=b"{",
            headers={"Content-Type": "application/json"},
        )
        checked(anonymous, "GET", task_path, 401, valid=False)
        checked(owner, "DELETE", task_path, 204)
        checked(owner, "GET", task_path, 404)
        checked(owner, "DELETE", path, 204)
