from contextlib import contextmanager

import httpx
import pytest

from apiqa.client import ApiClient
from apiqa.config import Settings
from tests.reference.property.test_properties import test_round_trip as round_trip_property


def test_round_trip_oracle_detects_a_controlled_corrupt_read():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(201, json={"id": "synthetic-id"})
        return httpx.Response(
            200, json={"title": "wrong", "description": None, "priority": 2, "status": "todo"}
        )

    class Scenario:
        def signed_client(self, actor):
            return ApiClient(Settings(), transport=httpx.MockTransport(handler))

    @contextmanager
    def fresh_scenario():
        yield Scenario()

    with pytest.raises(AssertionError, match="wrong"):
        round_trip_property.hypothesis.inner_test(fresh_scenario, "Original", None, 2)


def test_pagination_oracle_orders_timestamps_with_mixed_fractional_precision():
    from tests.reference.property.test_properties import task_order

    first = {"created_at": "2026-12-05T12:00:00Z", "id": "a"}
    tied = {"created_at": "2026-12-05T12:00:00.000000Z", "id": "b"}
    later = {"created_at": "2026-12-05T12:00:00.000001Z", "id": "c"}
    assert sorted([later, tied, first], key=task_order) == [first, tied, later]
