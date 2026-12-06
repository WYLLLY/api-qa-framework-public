import os
import subprocess
import sys
from pathlib import Path


def test_run_manifest_does_not_store_arbitrary_argument_values(tmp_path):
    output = tmp_path / "report"
    canary = "synthetic-argument-canary-never-publish"
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.run_tests",
            "-q",
            "--apiqa-base-url=http://example.test/" + canary,
            "tests/framework/test_reporting.py",
            "-k",
            "replacement_prefers",
        ],
        env={**os.environ, "APIQA_ARTIFACTS": str(output)},
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert run.returncode == 0, run.stderr
    manifest = (output / "manifest.json").read_text()
    assert canary not in manifest
    assert "pytest_arg_count" in manifest


def test_compose_wrapper_rejects_reuse_before_touching_docker(tmp_path):
    output = tmp_path / "report"
    output.mkdir()
    (output / ".apiqa-run").mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text("#!/bin/sh\necho 'UNEXPECTED_DOCKER_CALL'\nexit 91\n")
    docker.chmod(0o700)
    run = subprocess.run(
        ["bash", "scripts/run-api.sh", "-q"],
        env={
            **os.environ,
            "APIQA_OUTPUT": str(output),
            "PATH": os.pathsep.join((str(bin_dir), os.environ["PATH"])),
        },
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert run.returncode == 2, run.stderr
    assert "Artifact directory already contains a run" in run.stderr
    assert "UNEXPECTED_DOCKER_CALL" not in run.stdout
