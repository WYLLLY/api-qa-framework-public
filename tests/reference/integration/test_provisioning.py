from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from tests.support.runtime import Database, provision

pytestmark = pytest.mark.integration


def test_another_worker_database_is_inaccessible_to_first_worker(database):
    with provision(uuid4().hex, "gw91") as other:
        assert database.app_url.database != other.app_url.database
        assert other.app_url.database is not None
        wrong_dsn = make_conninfo(database.app_dsn, dbname=other.app_url.database)
        with pytest.raises(psycopg.OperationalError, match="permission denied for database"):
            with psycopg.connect(wrong_dsn, connect_timeout=3):
                pytest.fail("A worker connected to a different worker's database")


def test_failed_migration_removes_only_its_database_and_role(database, monkeypatch):
    attempted = []

    def fail_migration(instance: Database) -> None:
        attempted.append(instance.app_url.database)
        raise RuntimeError("controlled migration failure")

    monkeypatch.setattr(Database, "migrate", fail_migration)
    with pytest.raises(RuntimeError, match="controlled migration failure"):
        with provision(uuid4().hex, "gw92"):
            pytest.fail("The failed migration yielded a resource")
    assert len(attempted) == 1
    with database.admin() as connection:
        assert connection.execute(
            "SELECT EXISTS(SELECT FROM pg_database WHERE datname = %s), "
            "EXISTS(SELECT FROM pg_roles WHERE rolname = %s)",
            (attempted[0], attempted[0]),
        ).fetchone() == (False, False)
        assert connection.execute("SELECT current_database()").fetchone() == (
            database.app_url.database,
        )
