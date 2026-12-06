"""Run pytest with a reproducible manifest and persist sanitized pytest output."""

import hashlib
import importlib.metadata
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

_PACKAGES = ("pytest", "pytest-xdist", "hypothesis", "httpx", "openapi-core", "allure-pytest")


def _manifest(args: list[str]) -> dict[str, Any]:
    return {
        "source_sha": os.environ.get("APIQA_SOURCE_SHA", "unavailable"),
        "dirty_tree": os.environ.get("APIQA_SOURCE_DIRTY", "unknown"),
        "lock_sha256": hashlib.sha256(Path("uv.lock").read_bytes()).hexdigest(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "libraries": {name: importlib.metadata.version(name) for name in _PACKAGES},
        "postgres_image": os.environ.get("APIQA_DB_IMAGE"),
        "runner_image": os.environ.get("APIQA_RUNNER_IMAGE"),
        "hypothesis_profile": os.environ.get("APIQA_HYPOTHESIS_PROFILE", "local"),
        "pytest_arg_count": len(args),
    }


def main() -> int:
    output = Path(os.environ["APIQA_ARTIFACTS"]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    metadata_path = output / "manifest.json"
    args = sys.argv[1:] or ["-q"]
    mandatory = [
        f"--alluredir={output / 'allure-results'}",
        f"--junitxml={output / 'junit.xml'}",
        "--allure-no-capture",
        "--tb=short",
        "-o",
        "junit_logging=all",
        "-o",
        "junit_log_passing_tests=false",
        "-o",
        "cache_dir=/tmp/apiqa-pytest-cache",
    ]
    metadata = _manifest(args)
    try:
        with metadata_path.open("x", encoding="utf-8") as manifest:
            json.dump(metadata, manifest, indent=2)
            manifest.write("\n")
    except FileExistsError:
        print(f"Artifact directory already contains a run: {output}", file=sys.stderr)
        return 2
    started = time.monotonic()
    status = 2
    try:
        with (output / "pytest.log").open("w", encoding="utf-8") as log:
            with subprocess.Popen(
                [sys.executable, "-m", "pytest", *args, *mandatory],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            ) as process:
                assert process.stdout is not None
                for line in process.stdout:
                    log.write(line)
                    print(line, end="", flush=True)
                status = process.wait()
    finally:
        metadata.update(pytest_exit=status, duration_seconds=round(time.monotonic() - started, 3))
        metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
