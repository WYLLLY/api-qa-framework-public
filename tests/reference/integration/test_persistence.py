from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from uuid import UUID

import psycopg
import pytest

from apiqa.assertions import assert_status

pytestmark = pytest.mark.integration


def test_migration_creates_tables_and_app_cannot_create_databases(database):
    with database.admin() as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )
        }
        assert {"users", "projects", "memberships", "tasks", "alembic_version"} <= tables
    with psycopg.connect(database.app_dsn, autocommit=True) as app:
        row = app.execute(
            "SELECT rolcreatedb, rolcreaterole, rolsuper FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        assert row == (False, False, False)
        privileges = app.execute(
            "SELECT pg_get_userbyid(datdba) = current_user, "
            "has_schema_privilege(current_user, 'public', 'CREATE'), "
            "has_table_privilege(current_user, 'alembic_version', 'UPDATE') "
            "FROM pg_database WHERE datname = current_database()"
        ).fetchone()
        assert privileges == (False, False, False)


def test_persistence_restart_and_project_cascade(runtime, scenario):
    with scenario.client("owner") as owner:
        project = owner.request("POST", "/v1/projects", json={"name": "Persistent"})
        assert_status(project, 201)
        path = "/v1/projects/" + project.json()["id"]
        task = owner.request("POST", path + "/tasks", json={"title": "persistent task"})
        assert_status(task, 201)

    runtime.restart()
    with scenario.client("owner") as owner:
        assert owner.request("GET", path).json() == project.json()
        assert owner.request("GET", "/v1/tasks/" + task.json()["id"]).json() == task.json()
        assert_status(owner.request("DELETE", path), 204)
    with runtime.database.admin() as connection:
        for query in (
            "SELECT count(*) FROM projects",
            "SELECT count(*) FROM tasks",
            "SELECT count(*) FROM memberships",
        ):
            assert connection.execute(query).fetchone() == (0,)


def test_project_and_membership_are_atomic(runtime, scenario):
    with runtime.database.admin() as connection:
        connection.execute(
            "ALTER TABLE memberships ADD CONSTRAINT force_owner_failure CHECK (false)"
        )
    try:
        with scenario.client("owner") as owner:
            result = owner.request("POST", "/v1/projects", json={"name": "Rollback"})
            assert_status(result, 500)
            request_id = str(UUID(result.headers.get("x-request-id", "")))
            log = runtime.logs.read_text(encoding="utf-8")
            assert request_id in log
            assert runtime.password not in log and runtime.jwt_key not in log
        with runtime.database.admin() as connection:
            assert connection.execute("SELECT count(*) FROM projects").fetchone() == (0,)
            assert connection.execute("SELECT count(*) FROM memberships").fetchone() == (0,)
    finally:
        with runtime.database.admin() as connection:
            connection.execute("ALTER TABLE memberships DROP CONSTRAINT force_owner_failure")


def test_scenario_resets_even_when_body_raises(runtime):
    with (
        pytest.raises(RuntimeError, match="deliberate scenario failure"),
        runtime.scenario() as ctx,
    ):
        with ctx.client("owner") as owner:
            assert_status(owner.request("POST", "/v1/projects", json={"name": "temporary"}), 201)
        raise RuntimeError("deliberate scenario failure")
    with runtime.database.admin() as connection:
        assert connection.execute("SELECT count(*) FROM projects").fetchone() == (0,)
        assert connection.execute("SELECT count(*) FROM users").fetchone() == (0,)


def test_concurrent_patch_cannot_regress_done_task(runtime, scenario):
    with scenario.client("owner") as owner:
        result = owner.request("POST", "/v1/projects", json={"name": "Transition race"})
        assert_status(result, 201)
        result = owner.request(
            "POST", f"/v1/projects/{result.json()['id']}/tasks", json={"title": "Monotonic"}
        )
        assert_status(result, 201)
        task_id = UUID(result.json()["id"])
        path = f"/v1/tasks/{task_id}"
        with ThreadPoolExecutor(max_workers=1) as pool:
            with runtime.database.admin() as writer, runtime.database.admin() as observer:
                observer.autocommit = True
                writer.execute("SELECT id FROM tasks WHERE id = %s FOR UPDATE", (task_id,))
                pending = pool.submit(owner.request, "PATCH", path, json={"status": "in_progress"})
                deadline = monotonic() + 3
                while monotonic() < deadline:
                    blocked = observer.execute(
                        "SELECT EXISTS (SELECT FROM pg_stat_activity "
                        "WHERE datname = current_database() AND usename <> current_user "
                        "AND wait_event_type = 'Lock')"
                    ).fetchone()
                    if blocked == (True,):
                        break
                    sleep(0.02)
                else:
                    pytest.fail("The API request did not reach the contested row")
                for status in ("in_progress", "done"):
                    writer.execute("UPDATE tasks SET status = %s WHERE id = %s", (status, task_id))
            assert_status(pending.result(timeout=5), 409)
        assert owner.request("GET", path).json()["status"] == "done"


def test_waiting_editor_write_observes_committed_downgrade(runtime, scenario):
    with scenario.client("owner") as owner, scenario.client("other") as editor:
        project = owner.request("POST", "/v1/projects", json={"name": "Revocation"})
        assert_status(project, 201)
        project_id = UUID(project.json()["id"])
        path = f"/v1/projects/{project_id}"
        member = scenario.actors["other"]
        assert_status(
            owner.request("PUT", f"{path}/members/{member}", json={"role": "editor"}), 200
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            with runtime.database.admin() as writer, runtime.database.admin() as observer:
                observer.autocommit = True
                writer.execute(
                    "SELECT id FROM projects WHERE id = %s FOR NO KEY UPDATE", (project_id,)
                )
                pending = pool.submit(
                    editor.request, "POST", path + "/tasks", json={"title": "blocked"}
                )
                deadline = monotonic() + 3
                while monotonic() < deadline:
                    blocked = observer.execute(
                        "SELECT EXISTS (SELECT FROM pg_stat_activity "
                        "WHERE datname = current_database() AND usename <> current_user "
                        "AND wait_event_type = 'Lock')"
                    ).fetchone()
                    if blocked == (True,):
                        break
                    sleep(0.02)
                else:
                    pytest.fail("The API request did not reach the contested project")
                writer.execute(
                    "UPDATE memberships SET role = 'viewer' WHERE project_id = %s AND user_id = %s",
                    (project_id, member),
                )
            assert_status(pending.result(timeout=5), 403)
        assert owner.request("GET", path + "/tasks").json()["items"] == []
