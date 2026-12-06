from contextlib import ExitStack
from datetime import datetime

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from apiqa.assertions import assert_status

pytestmark = pytest.mark.property

titles = st.text(
    alphabet=st.characters(exclude_categories=("Cs",), exclude_characters="\0"),
    min_size=1,
    max_size=120,
).filter(lambda value: bool(value.strip()))
descriptions = st.one_of(
    st.none(),
    st.text(
        alphabet=st.characters(exclude_categories=("Cs",), exclude_characters="\0"),
        max_size=150,
    ),
)


def create_project(client, name="Property"):
    response = client.request("POST", "/v1/projects", json={"name": name})
    assert_status(response, 201)
    return "/v1/projects/" + response.json()["id"]


def create_task(client, project, **data):
    response = client.request("POST", project + "/tasks", json=data)
    assert_status(response, 201)
    return "/v1/tasks/" + response.json()["id"]


@given(titles, descriptions, st.integers(1, 5))
@example(" ⛄ Café ", None, 1)
def test_round_trip(fresh_scenario, title, description, priority):
    with fresh_scenario() as ctx, ctx.signed_client("owner") as owner:
        path = create_task(
            owner, create_project(owner), title=title, description=description, priority=priority
        )
        body = owner.request("GET", path).json()
        assert (body["title"], body["description"], body["priority"], body["status"]) == (
            title,
            description,
            priority,
            "todo",
        )


@given(
    st.one_of(
        st.integers(max_value=0),
        st.integers(min_value=6),
        st.booleans(),
        st.text(max_size=20),
        st.none(),
    )
)
@example(False)
def test_invalid_priority_does_not_change_storage(fresh_scenario, invalid):
    with fresh_scenario() as ctx, ctx.signed_client("owner") as owner:
        project = create_project(owner)
        task = create_task(owner, project, title="Original")
        before = owner.request("GET", task).json()
        assert_status(owner.request("PATCH", task, json={"priority": invalid}), 422)
        assert owner.request("GET", task).json() == before
        assert_status(
            owner.request(
                "POST", project + "/tasks", json={"title": "Rejected", "priority": invalid}
            ),
            422,
        )
        assert owner.request("GET", project + "/tasks").json()["total"] == 1


def task_order(task):
    return datetime.fromisoformat(task["created_at"]), task["id"]


@given(st.integers(1, 9), st.integers(1, 5))
def test_pagination_lossless_and_ordered(fresh_scenario, count, limit):
    with fresh_scenario() as ctx, ctx.signed_client("owner") as owner:
        project = create_project(owner)
        for i in range(count):
            create_task(owner, project, title=f"Task {i}")
        whole = owner.request("GET", project + "/tasks").json()["items"]
        paged = []
        for offset in range(0, count, limit):
            page = owner.request(
                "GET", project + "/tasks", params={"offset": offset, "limit": limit}
            )
            assert_status(page, 200)
            assert page.json()["total"] == count
            paged.extend(page.json()["items"])
        assert paged == whole == sorted(whole, key=task_order)
        assert len({task["id"] for task in paged}) == count


@given(st.sampled_from(["editor", "viewer", "outsider"]), titles)
def test_generated_permissions(fresh_scenario, role, title):
    with fresh_scenario() as ctx, ExitStack() as stack:
        owner = stack.enter_context(ctx.signed_client("owner"))
        other = stack.enter_context(ctx.signed_client("other"))
        project = create_project(owner)
        task = create_task(owner, project, title="Original")
        if role != "outsider":
            member = project + f"/members/{ctx.actors['other']}"
            assert_status(owner.request("PUT", member, json={"role": role}), 200)
        assert_status(other.request("GET", task), 404 if role == "outsider" else 200)
        expected = {"editor": 200, "viewer": 403, "outsider": 404}[role]
        assert_status(other.request("PATCH", task, json={"title": title}), expected)
        assert owner.request("GET", task).json()["title"] == (
            title if role == "editor" else "Original"
        )


@given(
    st.lists(
        st.sampled_from(["todo", "in_progress", "done", "delete", "rename"]),
        min_size=1,
        max_size=10,
    )
)
@example(["in_progress", "done", "todo", "delete", "rename"])
def test_short_model_sequences(fresh_scenario, actions):
    statuses = ("todo", "in_progress", "done")
    with fresh_scenario() as ctx, ctx.signed_client("owner") as owner:
        task = create_task(owner, create_project(owner), title="Start")
        state = 0
        alive = True
        title = "Start"
        for index, action in enumerate(actions):
            if action == "delete":
                assert_status(owner.request("DELETE", task), 204 if alive else 404)
                alive = False
            elif action == "rename":
                name = f"Updated {index}"
                assert_status(
                    owner.request("PATCH", task, json={"title": name}), 200 if alive else 404
                )
                if alive:
                    title = name
            else:
                target = statuses.index(action)
                allowed = alive and state <= target <= state + 1
                expected = 200 if allowed else 409 if alive else 404
                assert_status(owner.request("PATCH", task, json={"status": action}), expected)
                if allowed:
                    state = target
            snapshot = owner.request("GET", task)
            assert_status(snapshot, 200 if alive else 404)
            if alive:
                assert (snapshot.json()["status"], snapshot.json()["title"]) == (
                    statuses[state],
                    title,
                )
