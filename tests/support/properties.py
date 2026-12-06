"""Property run profiles shared by test processes."""

from pathlib import Path

from hypothesis import settings
from hypothesis.database import DirectoryBasedExampleDatabase

_COUNTS = {"local": 25, "ci": 50, "extended": 200}


def profile_settings(name: str, worker: str, output: Path) -> settings:
    if name not in _COUNTS:
        raise ValueError(f"Unknown Hypothesis profile. Choose from {', '.join(_COUNTS)}")
    if worker != "master" and not (worker.startswith("gw") and worker[2:].isdigit()):
        raise ValueError("Invalid Hypothesis worker identity")
    return settings(
        max_examples=_COUNTS[name],
        deadline=None,
        print_blob=True,
        database=DirectoryBasedExampleDatabase(output / "hypothesis" / worker),
    )
