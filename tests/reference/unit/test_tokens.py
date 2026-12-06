from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
import time_machine

from examples.task_api.auth import AUDIENCE, ISSUER, issue_token, token_identity

pytestmark = pytest.mark.unit
NOW = datetime(2026, 12, 2, tzinfo=UTC)
KEY = "synthetic-unit-test-key-material-not-used-by-the-service"


def test_exact_expiry_and_no_role_claim():
    user = uuid4()
    with time_machine.travel(NOW, tick=False):
        token = issue_token(user, KEY)
        claims = jwt.decode(token, KEY, algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER)
    assert set(claims) == {"iss", "aud", "sub", "iat", "nbf", "exp"}
    assert claims["exp"] - claims["iat"] == 300
    with time_machine.travel(NOW + timedelta(seconds=299), tick=False):
        assert token_identity(token, KEY) == user
    with time_machine.travel(NOW + timedelta(seconds=300), tick=False):
        assert token_identity(token, KEY) is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("iss", "wrong"),
        ("aud", "wrong"),
        ("sub", "invalid"),
        ("iat", True),
        ("exp", None),
        ("nbf", 0.1),
        ("exp", "1796179500"),
        ("iat", 1797000000),
        ("nbf", 1797000000),
    ],
)
def test_claims_reject_wrong_values_and_noninteger_dates(field, value):
    with time_machine.travel(NOW, tick=False):
        issued = issue_token(uuid4(), KEY)
        claims = jwt.decode(issued, KEY, algorithms=["HS256"], options={"verify_aud": False})
        claims[field] = value
        assert token_identity(jwt.encode(claims, KEY), KEY) is None


@pytest.mark.parametrize("field", ["iss", "aud", "sub", "iat", "nbf", "exp"])
def test_required_claims(field):
    with time_machine.travel(NOW, tick=False):
        issued = issue_token(uuid4(), KEY)
        claims = jwt.decode(issued, KEY, algorithms=["HS256"], options={"verify_aud": False})
        claims.pop(field)
        assert token_identity(jwt.encode(claims, KEY), KEY) is None


def test_rejects_wrong_algorithm_and_key():
    with time_machine.travel(NOW, tick=False):
        issued = issue_token(uuid4(), KEY)
        claims = jwt.decode(issued, KEY, algorithms=["HS256"], options={"verify_aud": False})
        assert token_identity(jwt.encode(claims, KEY, algorithm="HS384"), KEY) is None
        assert token_identity(issued, KEY + "-different") is None
        assert token_identity("invalid", KEY) is None
