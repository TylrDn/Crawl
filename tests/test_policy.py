import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "filename,old,new",
    [
        ("docker-compose.yml", "image: pgvector", "image: example:latest\n    # pgvector"),
        ("pyproject.toml", "pytest==9.2.0", "pytest>=8.4.2"),
        (".github/workflows/checks.yml", "11d5960a326750d5838078e36cf38b85af677262", "main"),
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
