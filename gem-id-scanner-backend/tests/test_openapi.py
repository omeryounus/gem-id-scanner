"""openapi.yaml must match what the app generates.

On failure the test prints a unified diff. Fix it by running
`python scripts/export_openapi.py` and committing openapi.yaml.
"""
import importlib.util
from pathlib import Path

import pytest

from tests.conftest import require

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "export_openapi.py"


def load_exporter():
    spec = importlib.util.spec_from_file_location("export_openapi", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_openapi_yaml_is_current(monkeypatch):
    require("fastapi")
    require("yaml")
    monkeypatch.setenv("ALLOW_SESSION_HEADER", "1")
    exporter = load_exporter()
    generated = exporter.current_spec()
    committed = exporter.load_file()
    if committed != generated:
        pytest.fail(
            "openapi.yaml is out of date. Run `python scripts/export_openapi.py` in gem-id-scanner-backend "
            "and commit the result.\n\n" + exporter.diff(generated, committed),
            pytrace=False,
        )
