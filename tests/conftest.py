import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import settings

from tests.support.properties import profile_settings
from tests.support.runtime import Database, Runtime, provision

pytest_plugins = ["pytester", "apiqa.pytest_plugin"]
_ARTIFACTS = pytest.StashKey[Path]()


def pytest_addoption(parser):
    parser.addoption("--apiqa-reverse", action="store_true", help="Reverse test collection order")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--apiqa-reverse"):
        items.reverse()


def pytest_configure(config):
    name = os.environ.get("APIQA_HYPOTHESIS_PROFILE", "local")
    worker = os.environ.get("PYTEST_XDIST_WORKER", "master")
    workerinput = getattr(config, "workerinput", {})
    shared = workerinput.get("apiqa_artifacts") or os.environ.get("APIQA_ARTIFACTS")
    output = Path(shared) if shared else Path("artifacts/runs") / uuid4().hex
    config.stash[_ARTIFACTS] = output.resolve()
    try:
        active = profile_settings(name, worker, config.stash[_ARTIFACTS])
    except ValueError as error:
        raise pytest.UsageError(str(error)) from None
    settings.register_profile("apiqa-active", active)
    settings.load_profile("apiqa-active")


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    node.workerinput["apiqa_artifacts"] = str(node.config.stash[_ARTIFACTS])


@pytest.fixture(scope="session")
def database(testrun_uid, worker_id):
    with provision(testrun_uid, worker_id) as instance:
        yield instance


@pytest.fixture(scope="session")
def runtime(database: Database, worker_id, pytestconfig):
    output = pytestconfig.stash[_ARTIFACTS]
    logs = output / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    instance = Runtime(database, logs / f"task-api-{worker_id}.log")
    instance.start()
    try:
        (output / f"runtime-{worker_id}.json").write_text(
            json.dumps(
                {
                    "worker": worker_id,
                    "database": database.app_url.database,
                    "endpoint": instance.base_url,
                }
            ),
            encoding="utf-8",
        )
        yield instance
    finally:
        instance.stop()


@pytest.fixture
def scenario(runtime: Runtime):
    with runtime.scenario() as ctx:
        yield ctx


@pytest.fixture(scope="session")
def fresh_scenario(runtime: Runtime):
    """Call inside each generated example, including shrink attempts."""
    return runtime.scenario
