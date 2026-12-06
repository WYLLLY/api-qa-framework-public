"""Own the reference process and database for one test worker."""

import os
import re
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import psycopg
from alembic import command
from alembic.config import Config
from argon2 import PasswordHasher
from psycopg import sql
from psycopg.conninfo import make_conninfo
from sqlalchemy import URL, create_engine

from apiqa.assertions import assert_status
from apiqa.auth import BearerAuth
from apiqa.client import ApiClient
from apiqa.config import Settings
from examples.task_api.auth import issue_token

_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Database:
    admin_dsn: str = field(repr=False)
    app_dsn: str = field(repr=False)
    app_url: URL = field(repr=False)
    migration_url: URL = field(repr=False)

    def admin(self) -> psycopg.Connection[tuple]:
        return psycopg.connect(self.admin_dsn, connect_timeout=3)

    def migrate(self) -> None:
        engine = create_engine(
            self.migration_url, hide_parameters=True, connect_args={"connect_timeout": 3}
        )
        try:
            with engine.begin() as connection:
                config = Config()
                config.set_main_option(
                    "script_location", str(_ROOT / "examples/task_api/migrations")
                )
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
        finally:
            engine.dispose()


@contextmanager
def provision(run_id: str, worker_id: str) -> Iterator[Database]:
    if os.environ.get("APIQA_EPHEMERAL_DB") != "1":
        raise RuntimeError("Run with Compose or set APIQA_EPHEMERAL_DB=1 for a dedicated instance")
    host = os.environ.get("APIQA_DB_HOST", "db")
    if host not in {"db", "127.0.0.1"}:
        raise RuntimeError("Reference tests require the Compose database or a local test instance")
    if not re.fullmatch(r"[a-f0-9]{32}", run_id) or not re.fullmatch(r"gw[0-9]+|master", worker_id):
        raise RuntimeError("Expected a pytest-xdist run and worker identity")
    name = f"apiqa_{run_id[:16]}_{worker_id}_{secrets.token_hex(4)}"
    marker = f"apiqa:{run_id}:{worker_id}"
    port = int(os.environ.get("APIQA_DB_PORT", "5432"))
    admin_password = os.environ["APIQA_DB_PASSWORD"]
    app_password = secrets.token_urlsafe(32)
    connection_params = {"host": host, "port": str(port)}
    admin_params = dict(**connection_params, user="postgres", password=admin_password)
    maintenance_dsn = make_conninfo(**admin_params, dbname="postgres", connect_timeout=3)
    with psycopg.connect(maintenance_dsn, autocommit=True) as db:
        role_created = False
        database_created = False
        try:
            db.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(name), sql.Literal(app_password)
                )
            )
            role_created = True
            db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            database_created = True
            db.execute(
                sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                    sql.Identifier(name), sql.Literal(marker)
                )
            )
            db.execute(
                sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name))
            )
            db.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(name), sql.Identifier(name)
                )
            )
            database = Database(
                make_conninfo(**admin_params, dbname=name),
                make_conninfo(**connection_params, dbname=name, user=name, password=app_password),
                URL.create("postgresql+psycopg", name, app_password, host, port, name),
                URL.create("postgresql+psycopg", "postgres", admin_password, host, port, name),
            )
            database.migrate()
            with database.admin() as connection:
                connection.execute(
                    sql.SQL(
                        "GRANT SELECT, INSERT, UPDATE, DELETE "
                        "ON users, projects, memberships, tasks TO {}"
                    ).format(sql.Identifier(name))
                )
            yield database
        finally:
            if database_created:
                record = db.execute(
                    "SELECT pg_catalog.shobj_description(oid, 'pg_database'), "
                    "pg_catalog.pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s",
                    (name,),
                ).fetchone()
                if record != (marker, "postgres"):
                    raise RuntimeError("Refusing to remove a database without this run's marker")
                db.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            if role_created:
                db.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))


class Runtime:
    def __init__(self, database: Database, logs: Path) -> None:
        self.database = database
        self.logs = logs
        self.process: subprocess.Popen[bytes] | None = None
        self.base_url = ""
        self.jwt_key = secrets.token_urlsafe(48)
        self.password = secrets.token_urlsafe(24)
        self.password_hash = PasswordHasher().hash(self.password)
        self.actors: dict[str, UUID] = {}

    def start(self) -> None:
        with socket.socket() as sock, self.logs.open("ab") as logs:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            self.base_url = f"http://127.0.0.1:{sock.getsockname()[1]}"
            fd = sock.fileno()
            env = dict(os.environ)
            env.pop("APIQA_DB_PASSWORD", None)
            env.update(
                TASK_API_DB_URL=self.database.app_url.render_as_string(hide_password=False),
                TASK_API_JWT_KEY=self.jwt_key,
                TASK_API_DUMMY_HASH=self.password_hash,
            )
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "examples.task_api.app:create_app",
                    "--factory",
                    "--fd",
                    str(fd),
                    "--no-access-log",
                    "--log-level",
                    "warning",
                ],
                pass_fds=(fd,),
                env=env,
                stdout=logs,
                stderr=subprocess.STDOUT,
            )
        deadline = time.monotonic() + 15
        try:
            with httpx.Client(timeout=0.25, trust_env=False) as client:
                while time.monotonic() < deadline:
                    if self.process.poll() is not None:
                        break
                    try:
                        if client.get(self.base_url + "/health/ready").status_code == 200:
                            return
                    except httpx.RequestError:
                        pass
                    time.sleep(0.05)
            raise RuntimeError(f"Reference API did not become ready; see {self.logs}")
        except BaseException:
            self.stop()
            raise

    def stop(self) -> None:
        process, self.process = self.process, None
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def restart(self) -> None:
        self.stop()
        self.start()

    def client(self, actor: str | None = None) -> ApiClient:
        settings = Settings(base_url=self.base_url)
        if actor is None:
            return ApiClient(settings)
        with ApiClient(settings) as anonymous:
            response = anonymous.request(
                "POST", "/v1/auth/login", json={"username": actor, "password": self.password}
            )
            assert_status(response, 200)
            token = response.json()["access_token"]
        return ApiClient(settings, auth=BearerAuth(token))

    def signed_client(self, actor: str) -> ApiClient:
        """Use a fresh synthetic token without repeating expensive logins per example."""
        token = issue_token(self.actors[actor], self.jwt_key)
        return ApiClient(Settings(base_url=self.base_url), auth=BearerAuth(token))

    def reset(self, *, seed: bool) -> None:
        with self.database.admin() as connection:
            connection.execute("TRUNCATE tasks, memberships, projects, users")
            if seed:
                self.actors = {name: uuid4() for name in ("owner", "other", "viewer", "outsider")}
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO users (id, username, password_hash) VALUES (%s, %s, %s)",
                        [
                            (identity, name, self.password_hash)
                            for name, identity in self.actors.items()
                        ],
                    )

    @contextmanager
    def scenario(self) -> Iterator["Runtime"]:
        try:
            self.reset(seed=True)
            yield self
        finally:
            self.reset(seed=False)
