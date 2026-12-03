import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Read the current pins from the files, so a version bump does not break this test.
PYTEST_PIN = re.search(r"pytest==[\w.]+", (ROOT / "pyproject.toml").read_text())[0]
ACTION_SHA = re.search(
    r"uses: \S+@([0-9a-f]{40})", (ROOT / ".github/workflows/checks.yml").read_text()
)[1]


@pytest.mark.parametrize(
    "filename,old,new",
    [
        ("docker-compose.yml", "image: pgvector", "image: example:latest\n    # pgvector"),
        ("pyproject.toml", PYTEST_PIN, PYTEST_PIN.replace("==", ">=")),
        (".github/workflows/checks.yml", ACTION_SHA, "main"),
        (".github/dependabot.yml", "default-days: 7", "default-days: 3"),
        (
            ".github/dependabot.yml",
            "interval: weekly\n    cooldown:\n      default-days: 7\n  - package",
            "interval: weekly\n  - package",
        ),
        (".pre-commit-config.yaml", "repo: local", "repo: https://example.com/hooks\n    rev: v1"),
        (".pre-commit-config.yaml", "gitleaks", "nothing"),
    ],
    ids=["image", "dependency", "action", "short-cooldown", "no-cooldown", "hook-rev", "no-scan"],
)
def test_weakened_policy_fails(tmp_path, filename, old, new):
    for name in [
        "docker-compose.yml",
        "pyproject.toml",
        ".github/workflows/checks.yml",
        ".github/dependabot.yml",
        ".pre-commit-config.yaml",
        "scripts/check_policy.py",
    ]:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    path = tmp_path / filename
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))
    result = subprocess.run([sys.executable, tmp_path / "scripts/check_policy.py"])
    assert result.returncode == 1
