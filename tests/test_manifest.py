"""Tests that the manifest matches the development environment."""

import json
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parent.parent


@pytest.fixture
def manifest() -> dict[str, Any]:
    """Return the manifest of the integration."""
    path = ROOT / "custom_components" / "smb_backup" / "manifest.json"
    result: dict[str, Any] = json.loads(path.read_text())
    return result


@pytest.fixture
def pyproject() -> dict[str, Any]:
    """Return the project file."""
    return tomllib.loads((ROOT / "pyproject.toml").read_text())


def test_requirements_match(
    manifest: dict[str, Any], pyproject: dict[str, Any]
) -> None:
    """Users get the same library versions that the tests ran with."""
    assert set(manifest["requirements"]) <= set(pyproject["dependency-groups"]["dev"])
