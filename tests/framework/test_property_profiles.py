import pytest
from hypothesis.database import DirectoryBasedExampleDatabase

from tests.support.properties import profile_settings


@pytest.mark.parametrize(("name", "count"), [("local", 25), ("ci", 50), ("extended", 200)])
def test_profiles_bound_examples_and_isolate_replay_database(tmp_path, name, count):
    first = profile_settings(name, "gw0", tmp_path)
    second = profile_settings(name, "gw1", tmp_path)
    assert first.max_examples == count
    assert first.deadline is None
    assert first.print_blob
    assert not first.suppress_health_check
    assert isinstance(first.database, DirectoryBasedExampleDatabase)
    assert isinstance(second.database, DirectoryBasedExampleDatabase)
    assert first.database.path == tmp_path / "hypothesis" / "gw0"
    assert first.database.path != second.database.path


def test_bad_profiles_fail_explicitly(tmp_path):
    with pytest.raises(ValueError, match="Hypothesis profile"):
        profile_settings("unknown", "master", tmp_path)
