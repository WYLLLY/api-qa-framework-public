def test_a_crashed_worker_is_reported_without_restarting_it(pytester):
    pytester.makepyfile(
        """
        import os

        def test_crash():
            os._exit(17)
        """
    )
    result = pytester.runpytest_subprocess("-q", "-n1", "--max-worker-restart=0")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*worker*crashed*"])
    assert "replacing crashed worker" not in result.stdout.str().lower()
