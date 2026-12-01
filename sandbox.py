"""Inspection-only command detection.

This module intentionally does not execute repository commands. Native
execution is not a sandbox and is not enabled in this project revision.
"""
import json
from pathlib import Path

IGNORED = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache"}

def detect_commands(workspace: Path):
    root = Path(workspace)
    commands = []

    if any(root.rglob("pyproject.toml")) or any(root.rglob("pytest.ini")) or any(root.rglob("test_*.py")) or (root / "tests").exists():
        commands.extend(["python -m compileall -q .", "python -m pytest -q"])

    package = root / "package.json"
    if package.is_file():
        try:
            data = json.loads(package.read_text(encoding="utf-8"))
            scripts = data.get("scripts", {})
            if "build" in scripts:
                commands.append("npm run build")
            if "test" in scripts:
                commands.append("npm test")
        except (OSError, json.JSONDecodeError, AttributeError):
            pass

    if (root / "pom.xml").is_file():
        commands.extend(["mvn -q -DskipTests package", "mvn -q test"])
    if (root / "build.gradle").is_file() or (root / "build.gradle.kts").is_file():
        commands.extend(["gradle build", "gradle test"])
    if any(root.glob("*.sln")):
        commands.append("dotnet build")

    return list(dict.fromkeys(commands))
