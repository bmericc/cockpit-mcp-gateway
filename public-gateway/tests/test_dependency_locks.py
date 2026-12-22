from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("dev", [False, True])
def test_direct_dependencies_match_hash_lock(dev):
    pins = (ROOT / "requirements.txt").read_text().splitlines()
    if dev:
        pins += (ROOT / "requirements-dev.txt").read_text().splitlines()
    lock = ROOT / ("requirements-dev.lock" if dev else "requirements.lock")
    locked = {line.split()[0] for line in lock.read_text().splitlines() if line and not line.startswith(" ")}
    assert {pin for pin in pins if "==" in pin} <= locked
