from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate


@pytest.mark.parametrize("path", sorted(Path("contracts").glob("*.yaml")))
def test_canonical_documents_are_valid(path):
    validate(yaml.safe_load(path.read_text()))


def test_canonical_schema_does_not_accept_empty_patches_or_invalid_output():
    schemas = yaml.safe_load(Path("contracts/task-api.openapi.yaml").read_text())["components"][
        "schemas"
    ]
    for name in ["ProjectPatch", "TaskPatch"]:
        assert not Draft202012Validator(schemas[name]).is_valid({})
    for model, field, invalid in [
        ("TaskRead", "priority", 0),
        ("TaskRead", "title", ""),
        ("ProjectRead", "name", " "),
        ("TaskCreate", "title", "\x00"),
    ]:
        assert not Draft202012Validator(schemas[model]["properties"][field]).is_valid(invalid)
