import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from apiqa.assertions import assert_status


@pytest.mark.property
@settings(max_examples=6)
@given(st.integers(0, 1000))
def test_example_teardown_clears_state_even_after_property_raises(fresh_scenario, value):
    with pytest.raises(RuntimeError, match="deliberate control"), fresh_scenario() as ctx:
        with ctx.database.admin() as connection:
            assert connection.execute("SELECT count(*) FROM projects").fetchone() == (0,)
        with ctx.signed_client("owner") as owner:
            assert_status(
                owner.request("POST", "/v1/projects", json={"name": f"Case {value}"}), 201
            )
        raise RuntimeError("deliberate control")
    with ctx.database.admin() as connection:
        assert connection.execute("SELECT count(*) FROM projects").fetchone() == (0,)
        assert connection.execute("SELECT count(*) FROM users").fetchone() == (0,)
