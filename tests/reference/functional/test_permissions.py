from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier
from uuid import uuid4

import pytest

from apiqa.assertions import assert_empty, assert_status

pytestmark = pytest.mark.functional


def test_project_role_matrix_and_immediate_changes(scenario):
    with ExitStack() as stack:
        owner, editor, viewer, outsider = (
            stack.enter_context(scenario.client(actor))
            for actor in ("owner", "other", "viewer", "outsider")
        )
        project = owner.request("POST", "/v1/projects", json={"name": "Shared"})
        assert_status(project, 201)
        path = "/v1/projects/" + project.json()["id"]
        editor_path = path + f"/members/{scenario.actors['other']}"
        viewer_path = path + f"/members/{scenario.actors['viewer']}"
        assert_status(owner.request("PUT", editor_path, json={"role": "editor"}), 200)
        assert_status(owner.request("PUT", viewer_path, json={"role": "viewer"}), 200)
        task = editor.request("POST", path + "/tasks", json={"title": "Editable"})
        assert_status(task, 201)
        direct = "/v1/tasks/" + task.json()["id"]
        for actor, expected in ((owner, 200), (editor, 200), (viewer, 200), (outsider, 404)):
            for route in (path, path + "/tasks", direct):
                assert_status(actor.request("GET", route), expected)
            results = actor.request("GET", "/v1/projects").json()["items"]
            assert (project.json() in results) == (expected == 200)
        for actor, denied in ((editor, 403), (viewer, 403), (outsider, 404)):
            assert_status(actor.request("PATCH", path, json={"name": "blocked"}), denied)
            assert_status(actor.request("DELETE", path), denied)
            assert_status(actor.request("PUT", editor_path, json={"role": "viewer"}), denied)
            assert_status(actor.request("DELETE", viewer_path), denied)
        for actor, denied in ((viewer, 403), (outsider, 404)):
            assert_status(actor.request("POST", path + "/tasks", json={"title": "blocked"}), denied)
            assert_status(actor.request("PATCH", direct, json={"status": "done"}), denied)
            assert_status(actor.request("DELETE", direct), denied)

        other_project = owner.request("POST", "/v1/projects", json={"name": "Different"})
        other_path = "/v1/projects/" + other_project.json()["id"]
        assert_status(
            owner.request(
                "PUT", other_path + f"/members/{scenario.actors['other']}", json={"role": "viewer"}
            ),
            200,
        )
        assert_status(editor.request("POST", other_path + "/tasks", json={"title": "Blocked"}), 403)
        assert_status(editor.request("PATCH", direct, json={"title": "Changed"}), 200)
        assert_status(editor.request("DELETE", direct), 204)
        assert_status(owner.request("PUT", editor_path, json={"role": "viewer"}), 200)
        assert_status(editor.request("POST", path + "/tasks", json={"title": "Blocked"}), 403)
        response = owner.request("DELETE", editor_path)
        assert_status(response, 204)
        assert_empty(response)
        assert_status(owner.request("DELETE", editor_path), 404)
        assert_status(editor.request("GET", path), 404)


def test_owner_is_immutable_and_unknown_targets_are_hidden(scenario):
    with scenario.client("owner") as owner:
        result = owner.request("POST", "/v1/projects", json={"name": "Owner"})
        assert_status(result, 201)
        prefix = f"/v1/projects/{result.json()['id']}/members/"
        owner_path = prefix + str(scenario.actors["owner"])
        assert_status(owner.request("DELETE", owner_path), 409)
        assert_status(owner.request("PUT", owner_path, json={"role": "editor"}), 409)
        assert_status(owner.request("PUT", prefix + str(uuid4()), json={"role": "viewer"}), 404)
        assert_status(
            owner.request("PUT", prefix + str(scenario.actors["other"]), json={"role": "owner"}),
            422,
        )


@pytest.mark.parametrize(
    ("body", "media", "status"),
    [
        (b"{", "application/json", 400),
        (b'{"title":"\xff"}', "application/json", 400),
        (b'{"title":"\\ud800"}', "application/json", 422),
        (b'{"title":"\\u0000"}', "application/json", 422),
        (b'{"title":"x","priority":true}', "application/json", 422),
        (b'{"title":"x","priority":0}', "application/json", 422),
        (b'{"title":"x","priority":6}', "application/json", 422),
        (b'{"title":"x","status":"todo"}', "application/json", 422),
        (b'{"title":"x","secret":"synthetic-do-not-reflect"}', "application/json", 422),
        (b'{"title":"x"}', "text/plain", 415),
    ],
)
def test_bad_inputs_never_persist_or_reflect(scenario, body, media, status):
    with scenario.client("owner") as owner:
        result = owner.request("POST", "/v1/projects", json={"name": "Inputs"})
        path = f"/v1/projects/{result.json()['id']}/tasks"
        response = owner.request("POST", path, content=body, headers={"Content-Type": media})
        assert_status(response, status)
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["status"] == status
        assert "synthetic-do-not-reflect" not in response.text
        assert owner.request("GET", path).json()["items"] == []


def test_concurrent_duplicate_creates_only_one_owned_project(scenario):
    barrier = Barrier(2)
    with scenario.client("owner") as first, scenario.client("owner") as second:

        def create(client):
            barrier.wait(timeout=5)
            return client.request("POST", "/v1/projects", json={"name": "Concurrent"}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(pool.map(create, (first, second)))
        assert statuses == [201, 409]
        assert first.request("GET", "/v1/projects").json()["total"] == 1


def test_patch_null_and_field_bounds(scenario):
    with scenario.client("owner") as owner:
        for name, status in (("", 422), (" ", 422), ("a" * 81, 422), ("a" * 80, 201)):
            result = owner.request("POST", "/v1/projects", json={"name": name})
            assert_status(result, status)
        path = f"/v1/projects/{result.json()['id']}"
        for payload in ({}, {"name": None}, {"owner_id": str(uuid4())}):
            assert_status(owner.request("PATCH", path, json=payload), 422)
        for payload in (
            {"title": ""},
            {"title": "a" * 121},
            {"title": "x", "description": "d" * 2001},
        ):
            assert_status(owner.request("POST", path + "/tasks", json=payload), 422)
        task = owner.request(
            "POST",
            path + "/tasks",
            json={"title": "a" * 120, "description": "d" * 2000, "priority": 5},
        )
        assert_status(task, 201)
        task_path = "/v1/tasks/" + task.json()["id"]
        for payload in ({}, {"title": None}, {"priority": None}, {"status": None}):
            assert_status(owner.request("PATCH", task_path, json=payload), 422)
        assert owner.request("GET", task_path).json() == task.json()
        for query in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 10001}):
            assert_status(owner.request("GET", path + "/tasks", params=query), 422)
        assert_status(
            owner.request("GET", path + "/tasks", params={"limit": 100, "offset": 10000}), 200
        )
        assert_status(owner.request("GET", "/v1/tasks/not-a-uuid"), 422)


def test_signed_unknown_identity_is_unauthenticated(scenario):
    from examples.task_api.auth import issue_token

    with scenario.client() as anonymous:
        token = issue_token(uuid4(), scenario.jwt_key)
        response = anonymous.request("GET", "/v1/me", headers={"Authorization": f"Bearer {token}"})
        assert_status(response, 401)
        assert response.headers["www-authenticate"] == "Bearer"
