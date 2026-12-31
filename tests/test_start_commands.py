"""The start commands from the README have to work from their own folder."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


@pytest.mark.parametrize("folder", ["analyzer", "insights"])
def test_documented_command_starts(folder):
    result = subprocess.run(
        [sys.executable, "-m", "src.main", "--help"], cwd=ROOT / folder, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout
