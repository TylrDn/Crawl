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
        ("pyproject.toml", "pytest==8.4.2", "pytest>=8.4.2"),
        (".github/workflows/checks.yml", "11d5960a326750d5838078e36cf38b85af677262", "main"),
    ],
)
def test_floating_pins_fail(tmp_path, filename, old, new):
    for name in [
        "docker-compose.yml",
        "pyproject.toml",
        ".github/workflows/checks.yml",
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
