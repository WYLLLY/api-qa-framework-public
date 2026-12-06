"""Opt-in client configuration and safe diagnostic publication for pytest."""

import os
from collections.abc import Callable, Generator, Iterator
from contextlib import ExitStack
from typing import Any

import allure
import attrs
import httpx
import pytest
from allure_commons import hookimpl as allure_hook
from allure_commons import plugin_manager

from apiqa.client import ApiClient
from apiqa.config import Settings
from apiqa.reporting import Evidence, current_evidence, sanitize_text

_FIELDS = ("base_url", "connect", "read", "write", "pool")


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("apiqa")
    for field in _FIELDS:
        group.addoption("--apiqa-" + field.replace("_", "-"), dest="apiqa_" + field, default=None)


def _redact_model(value: Any, secrets: set[str]) -> Any:
    if isinstance(value, str):
        return sanitize_text(value, secrets)
    if isinstance(value, list):
        return [_redact_model(item, secrets) for item in value]
    if attrs.has(type(value)):
        for field in attrs.fields(type(value)):
            setattr(value, field.name, _redact_model(getattr(value, field.name), secrets))
    return value


class _AllureSanitizer:
    @allure_hook(tryfirst=True)
    def report_result(self, result: Any) -> None:
        self._sanitize(result)

    @allure_hook(tryfirst=True)
    def report_container(self, container: Any) -> None:
        self._sanitize(container)

    @staticmethod
    def _sanitize(model: Any) -> None:
        evidence = current_evidence.get()
        if evidence is not None and evidence.secrets:
            _redact_model(model, evidence.secrets)


def pytest_configure(config: pytest.Config) -> None:
    config.option.showlocals = False
    if config.getoption("allure_report_dir", None):
        if config.getoption("capture") == "no":
            raise pytest.UsageError("API QA evidence requires pytest output capture")
        config.option.attach_capture = False
        if config.getini("log_cli") or config.getoption("log_cli_level", None):
            raise pytest.UsageError("API QA evidence requires captured logs")
    sanitizer = _AllureSanitizer()
    plugin_manager.register(sanitizer)
    config.add_cleanup(lambda: plugin_manager.unregister(sanitizer))


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None) -> Generator[None]:
    token = current_evidence.set(Evidence())
    try:
        yield
    finally:
        current_evidence.reset(token)


@pytest.hookimpl(hookwrapper=True, trylast=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[Any]
) -> Generator[None, Any]:
    outcome = yield
    report = outcome.get_result()
    evidence = current_evidence.get()
    if evidence is None:
        return
    if evidence.secrets:
        if report.longrepr:
            original = report.longreprtext
            sanitized = sanitize_text(original, evidence.secrets)
            if sanitized != original:
                report.longrepr = sanitized
        report.sections = [
            (title, sanitize_text(content, evidence.secrets)) for title, content in report.sections
        ]
    attachment = evidence.drain()
    if attachment != b"[]" and item.config.getoption("allure_report_dir", None):
        with allure.step(f"pytest {report.when}"):
            allure.attach(
                attachment, name="HTTP exchanges", attachment_type=allure.attachment_type.JSON
            )


@pytest.fixture
def apiqa_client(pytestconfig: pytest.Config) -> Iterator[Callable[..., ApiClient]]:
    try:
        settings = Settings.resolve(
            {field: pytestconfig.getoption("apiqa_" + field) for field in _FIELDS}, os.environ
        )
    except ValueError as error:
        raise pytest.UsageError(str(error)) from None
    with ExitStack() as stack:

        def factory(
            *, auth: httpx.Auth | None = None, transport: httpx.BaseTransport | None = None
        ) -> ApiClient:
            return stack.enter_context(ApiClient(settings, auth=auth, transport=transport))

        yield factory


@pytest.fixture
def apiqa_sensitive() -> Callable[[str], None]:
    """Register a value obtained outside HTTP before using it in a test."""
    evidence = current_evidence.get()
    if evidence is None:
        raise RuntimeError("API QA diagnostic context is unavailable")
    return evidence.secrets.add
