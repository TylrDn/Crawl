"""Check pins in the repository's current manifest, workflow and Compose formats."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def check(root: Path) -> list[str]:
    errors = []
    conf = tomllib.loads((root / "pyproject.toml").read_text())
    groups = conf["dependency-groups"].values()
    deps = [*conf["project"]["dependencies"], *conf["build-system"]["requires"]]
    deps.extend(dep for group in groups for dep in group)
    for dep in deps:
        if not isinstance(dep, str) or not re.fullmatch(r"[\w.\-\[\],]+==[\w.+-]+", dep):
            errors.append(f"expected exact requirement: {dep!r}")
    if conf["tool"]["uv"].get("exclude-newer") != "1 week":
        errors.append("missing one-week cooldown")
    for line in (root / "docker-compose.yml").read_text().splitlines():
        if line.strip().startswith("image:") and not re.fullmatch(
            r"image:\s+\S+@sha256:[0-9a-f]{64}", line.strip()
        ):
            errors.append("unpinned Compose image")
    for path in (root / ".github/workflows").glob("*.y*ml"):
        for line in path.read_text().splitlines():
            ref = re.match(r"\s*(?:-\s*)?uses:\s*(.+)", line)
            if ref and not re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref[1]):
                errors.append(f"unpinned action in {path.name}")
    bot = (root / ".github/dependabot.yml").read_text()
    days = [int(n) for n in re.findall(r"^\s+default-days:\s*(\d+)\s*$", bot, re.MULTILINE)]
    if len(days) != len(re.findall(r"package-ecosystem:", bot)) or any(n < 7 for n in days):
        errors.append("every Dependabot ecosystem needs a cooldown of at least 7 days")
    hooks = (root / ".pre-commit-config.yaml").read_text()
    if "gitleaks" not in hooks:
        errors.append("pre-commit secret scan missing")
    for repo in re.findall(r"^\s*-\s*repo:\s*(\S+)", hooks, re.MULTILINE):
        if repo != "local":
            errors.append(f"pre-commit hooks must be local, not {repo}")
    return errors


if __name__ == "__main__":
    problems = check(ROOT)
    if problems:
        raise SystemExit("\n".join(problems))
    print("Dependency, action, image, cooldown and hook policy checks passed.")
