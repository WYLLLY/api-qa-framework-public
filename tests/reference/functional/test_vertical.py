from uuid import uuid4

import pytest

from apiqa.assertions import assert_empty, assert_status

pytestmark = pytest.mark.functional


def test_public_health_and_protected_routes(runtime):
    with runtime.client() as client:
        for path in ("/health/live", "/health/ready"):
            response = client.request("GET", path)
            assert_status(response, 200)
            assert response.json() == {"status": "ok"}
        for method, path, data in (
            ("GET", "/v1/me", None),
            ("GET", "/v1/projects", None),
            ("POST", "/v1/projects", {"name": "unowned"}),
            ("GET", f"/v1/tasks/{uuid4()}", None),
        ):
            response = client.request(method, path, **({"json": data} if data else {}))
            assert_status(response, 401)
            assert response.headers["www-authenticate"] == "Bearer"
            assert response.headers["content-type"] == "application/problem+json"


def test_owner_project_and_task_lifecycle(scenario):
    with scenario.client("owner") as owner, scenario.client("other") as outsider:
        assert owner.request("GET", "/v1/me").json()["username"] == "owner"
        response = owner.request("POST", "/v1/projects", json={"name": " Café "})
        assert_status(response, 201)
        project = response.json()
        assert project["name"] == " Café "
        project_path = "/v1/projects/" + project["id"]
        assert_status(outsider.request("GET", project_path), 404)
        assert outsider.request("GET", "/v1/projects").json()["items"] == []
        assert owner.request("GET", "/v1/projects").json()["items"] == [project]
        assert owner.request("GET", project_path).json() == project
        assert owner.request("PATCH", project_path, json={"name": "New"}).json()["name"] == "New"

        response = owner.request(
            "POST", project_path + "/tasks", json={"title": "first", "description": "draft"}
        )
        assert_status(response, 201)
        task = response.json()
        assert task["status"] == "todo" and task["priority"] == 3
        task_path = "/v1/tasks/" + task["id"]
        assert_status(outsider.request("GET", task_path), 404)
        assert_status(outsider.request("PATCH", task_path, json={"title": "blocked"}), 404)
        assert owner.request("GET", task_path).json() == task
        assert_status(owner.request("PATCH", task_path, json={"status": "done"}), 409)
        response = owner.request(
            "PATCH", task_path, json={"status": "in_progress", "description": None}
        )
        assert_status(response, 200)
        assert response.json()["description"] is None
        assert response.json()["title"] == "first"
        assert owner.request(
            "GET", project_path + "/tasks", params={"status": "in_progress", "limit": 1}
        ).json()["items"] == [response.json()]
        assert (
            owner.request("GET", project_path + "/tasks", params={"status": "done"}).json()["items"]
            == []
        )
        response = owner.request("DELETE", task_path)
        assert_status(response, 204)
        assert_empty(response)
        assert_status(owner.request("DELETE", task_path), 404)
        response = owner.request("DELETE", project_path)
        assert_status(response, 204)
        assert_empty(response)
        assert_status(owner.request("DELETE", project_path), 404)


def test_same_name_unique_only_within_owner(scenario):
    with scenario.client("owner") as owner, scenario.client("other") as other:
        for client, expected in ((owner, 201), (owner, 409), (other, 201)):
            assert_status(client.request("POST", "/v1/projects", json={"name": "same"}), expected)
        assert_status(owner.request("POST", "/v1/projects", json={"name": "Same"}), 201)
        assert owner.request("GET", "/v1/projects").json()["total"] == 2


def test_invalid_login_returns_generic_401(runtime):
    with runtime.scenario(), runtime.client() as anonymous:
        bad_password = anonymous.request(
            "POST", "/v1/auth/login", json={"username": "owner", "password": "invalid"}
        )
        unknown = anonymous.request(
            "POST", "/v1/auth/login", json={"username": "unknown", "password": "invalid"}
        )
    assert_status(bad_password, 401)
    assert_status(unknown, 401)
    assert bad_password.json() == unknown.json()
