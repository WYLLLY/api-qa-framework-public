import json
from pathlib import Path

import pytest

from apiqa.reporting import Evidence, sanitize_text


def test_reporting_budget_keeps_valid_json_and_latest_exchange():
    evidence = Evidence()
    for _ in range(75):
        evidence.record({"method": "POST", "request": {"body": "ü" * 8000}})
    evidence.record({"status": 201, "response": {"body": {"message": "last"}}})
    content = evidence.drain()
    assert len(content) <= 65536
    payload = json.loads(content)
    assert payload[-1]["status"] == 201
    assert len(payload) < 75
    assert evidence.drain() == b"[]"


def test_replacement_prefers_longer_known_secret():
    assert sanitize_text("a longer-value and longer", {"longer", "longer-value"}) == (
        "a [redacted] and [redacted]"
    )


@pytest.mark.parametrize("phase", ["setup", "call", "teardown"])
def test_failed_pytest_phases_publish_safe_allure_junit_and_console(pytester, phase, monkeypatch):
    canary = "apiqa-" + "synthetic-reporting-canary"
    monkeypatch.setenv("APIQA_TEST_CANARY", canary)
    monkeypatch.setenv("APIQA_TEST_PHASE", phase)
    pytester.makepyfile(
        """
        import os
        import httpx
        import pytest

        from apiqa.client import ApiClient
        from apiqa.config import Settings

        def failure():
            secret = os.environ["APIQA_TEST_CANARY"]
            with ApiClient(Settings(), transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"message": "accepted"})
            )) as client:
                client.request("POST", "/check", json={"password": secret})
            print(secret)
            raise AssertionError(f"Traced candidate {secret}")

        @pytest.fixture
        def around():
            if os.environ["APIQA_TEST_PHASE"] == "setup":
                failure()
            yield
            if os.environ["APIQA_TEST_PHASE"] == "teardown":
                failure()

        def test_demo(around):
            if os.environ["APIQA_TEST_PHASE"] == "call":
                failure()
        """
    )
    result_dir = pytester.path / "allure-results"
    junit = pytester.path / "junit.xml"
    outcome = pytester.runpytest_subprocess(
        "-q",
        "--tb=short",
        "-p",
        "apiqa.pytest_plugin",
        f"--alluredir={result_dir}",
        f"--junitxml={junit}",
        "-o",
        "junit_logging=all",
    )
    assert outcome.ret == 1
    assert canary not in outcome.stdout.str()
    assert canary not in outcome.stderr.str()
    assert canary not in junit.read_text()
    assert "[redacted]" in junit.read_text()
    result_files = list(result_dir.glob("*-result.json"))
    assert len(result_files) == 1
    data = json.loads(result_files[0].read_text())
    assert data["status"] in {"failed", "broken"}
    assert canary not in json.dumps(data)
    assert any(step["name"] == f"pytest {phase}" for step in data["steps"])
    attachments = list(result_dir.glob("*-attachment.json"))
    assert attachments
    for path in result_dir.iterdir():
        if isinstance(path, Path) and path.is_file():
            assert canary.encode() not in path.read_bytes()


def test_report_client_accepts_cli_config_and_manually_registered_values(pytester, monkeypatch):
    known = "apiqa-" + "non-http-secret"
    monkeypatch.setenv("APIQA_TEST_CANARY", known)
    pytester.makepyfile(
        """
        import os
        import httpx

        def test_use(apiqa_client, apiqa_sensitive):
            secret = os.environ["APIQA_TEST_CANARY"]
            apiqa_sensitive(secret)
            def handler(request):
                assert request.url.host == "configured.test"
                return httpx.Response(200, json={"message": "ok"})
            client = apiqa_client(transport=httpx.MockTransport(handler))
            assert client.request("GET", "/").status_code == 200
            raise AssertionError(f"manual: {secret}")
        """
    )
    good = pytester.runpytest_subprocess(
        "-q", "--tb=short", "-p", "apiqa.pytest_plugin", "--apiqa-base-url=https://configured.test"
    )
    good.assert_outcomes(failed=1)
    assert known not in good.stdout.str()
    good.stdout.fnmatch_lines(["*manual: *redacted*"])
    bad = pytester.runpytest_subprocess(
        "-q", "--tb=short", "-p", "apiqa.pytest_plugin", "--apiqa-base-url=file:///tmp"
    )
    bad.assert_outcomes(errors=1)
    bad.stdout.fnmatch_lines(["*base_url must be an HTTP*"])


@pytest.mark.parametrize("unsafe_output", ["-s", "-o", "--log-cli-level=INFO"])
def test_reporting_rejects_live_console_outputs(pytester, unsafe_output):
    pytester.makepyfile("def test_ok(): pass")
    extra = [unsafe_output, "log_cli=true"] if unsafe_output == "-o" else [unsafe_output]
    report = pytester.runpytest_subprocess(
        "-p", "apiqa.pytest_plugin", "--alluredir=evidence", *extra
    )
    assert report.ret == pytest.ExitCode.USAGE_ERROR
    assert "API QA evidence requires" in report.stderr.str()
