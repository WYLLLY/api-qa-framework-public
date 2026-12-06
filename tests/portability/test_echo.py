from pathlib import Path
from threading import Thread

import pytest

from apiqa.assertions import assert_status
from apiqa.client import ApiClient
from apiqa.config import Settings
from apiqa.contracts import OpenAPIContract
from examples.echo_api import create_server

pytestmark = pytest.mark.portability


@pytest.fixture
def echo_url():
    with create_server() as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


def test_ping_reuses_generic_client_and_validator(echo_url):
    events = []
    contract = OpenAPIContract.load(Path("contracts/echo-api.openapi.yaml"))
    with ApiClient(Settings(base_url=echo_url), recorder=events.append) as client:
        response = client.request("GET", "/ping")
    assert_status(response, 200)
    contract.validate_request(response.request)
    contract.validate_response(response.request, response)
    assert response.json() == {"message": "pong"}
    assert events[0]["status"] == 200


def test_echo_reuses_the_core_against_another_tcp_contract(echo_url):
    contract = OpenAPIContract.load(Path("contracts/echo-api.openapi.yaml"))
    payload = {"message": "Synthetic — ⛄", "data": {"number": 7, "optional": None}}
    with ApiClient(Settings(base_url=echo_url)) as client:
        response = client.request("POST", "/echo", json=payload)
    assert_status(response, 200)
    contract.validate_request(response.request)
    contract.validate_response(response.request, response)
    assert response.json() == payload
