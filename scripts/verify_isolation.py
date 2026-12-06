"""Re-run the same full suite with varied scheduling and compare outcomes."""

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree

type Cases = Counter[tuple[str, str, str]]
type Resources = tuple[set[str], set[str]]


def _signal_group(process: subprocess.Popen[bytes], signum: signal.Signals) -> None:
    try:
        os.killpg(process.pid, signum)
    except ProcessLookupError:
        pass


def _wait_for_trial(process: subprocess.Popen[bytes], timeout: int) -> int:
    try:
        status = process.wait(timeout=timeout)
    except BaseException:
        _signal_group(process, signal.SIGTERM)
        try:
            process.wait(timeout=3)
        finally:
            # Descendants may survive the controller's graceful exit.
            _signal_group(process, signal.SIGKILL)
            process.wait(timeout=3)
        raise
    if status:
        _signal_group(process, signal.SIGKILL)
    return status


def run_trial(
    root: Path, label: str, workers: int, reverse: bool = False
) -> tuple[Cases, Resources]:
    output = root / label
    output.mkdir()
    junit = output / "junit.xml"
    args = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "--tb=short",
        "-n",
        str(workers),
        "--dist",
        "load",
        "--max-worker-restart",
        "0",
        f"--junitxml={junit}",
    ]
    if reverse:
        args.append("--apiqa-reverse")
    env = dict(os.environ, APIQA_ARTIFACTS=str(output))
    with (output / "pytest.log").open("w") as log:
        process = subprocess.Popen(
            args,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        status = _wait_for_trial(process, 300)
    if status:
        raise RuntimeError(f"{label} exited {status}; see {output / 'pytest.log'}")
    root_node = ElementTree.parse(junit).getroot()
    outcomes: Cases = Counter(
        (test.attrib["classname"], test.attrib["name"], test[0].tag if len(test) else "passed")
        for test in root_node.iter("testcase")
    )
    if not outcomes or any(outcome != "passed" for _, _, outcome in outcomes):
        raise RuntimeError(f"{label} returned missing or non-passing cases")
    manifests = [json.loads(path.read_text()) for path in output.glob("runtime-*.json")]
    databases = {data["database"] for data in manifests}
    endpoints = {data["endpoint"] for data in manifests}
    if (
        len(manifests) != max(workers, 1)
        or len(databases) != len(manifests)
        or len(endpoints) != len(manifests)
    ):
        raise RuntimeError(f"{label} reused or omitted worker resources")
    print(
        f"{label}: {sum(outcomes.values())} passed, {len(manifests)} distinct runtimes", flush=True
    )
    return outcomes, (databases, endpoints)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/isolation"))
    parser.add_argument("--repetitions", type=int, default=5)
    options = parser.parse_args()
    if options.repetitions < 1:
        parser.error("--repetitions must be positive")
    options.output.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="matrix-", dir=options.output)).resolve()
    print(f"Evidence: {root}", flush=True)

    def verify(expected: Cases, actual: Cases) -> None:
        if expected != actual:
            raise RuntimeError("The test identities or outcomes differ across executions")

    baseline, _ = run_trial(root, "n0-1", 0)
    for count in range(1, options.repetitions + 1):
        for workers in (0, 2, 4):
            if count == 1 and workers == 0:
                continue
            result, _ = run_trial(root, f"n{workers}-{count}", workers, reverse=count % 2 == 0)
            verify(baseline, result)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run_trial, root, f"overlap-{i}", 2, bool(i)) for i in range(2)]
        first, second = [future.result() for future in futures]
    verify(baseline, first[0])
    verify(baseline, second[0])
    if first[1][0] & second[1][0] or first[1][1] & second[1][1]:
        raise RuntimeError("Concurrent runs shared a database or endpoint")
    print("Run identities, endpoints and test outcomes verified", flush=True)


if __name__ == "__main__":
    main()
