import re


def test_shrunken_failure_can_be_replayed(pytester):
    code = """
from hypothesis import given, settings, strategies as st, reproduce_failure

@settings(max_examples=30, derandomize=True, print_blob=True, database=None)
@given(st.integers(min_value=0, max_value=30))
def test_demo(value):
    assert value < 3, f"intentionally incorrect threshold: {value}"
"""
    test_file = pytester.makepyfile(code)
    first = pytester.runpytest_subprocess("-q", "--tb=short")
    first.assert_outcomes(failed=1)
    first.stdout.fnmatch_lines(["*intentionally incorrect threshold: 3*"])
    blob = re.search(r"@reproduce_failure\(([^\n]+)\)", first.stdout.str())
    assert blob is not None

    test_file.write_text(code.replace("@given", f"@reproduce_failure({blob[1]})\n@given"))
    replay = pytester.runpytest_subprocess("-q", "--tb=short")
    replay.assert_outcomes(failed=1)
    replay.stdout.fnmatch_lines(["*intentionally incorrect threshold: 3*"])
