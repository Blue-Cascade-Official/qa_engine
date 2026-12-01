
from pathlib import Path
import json
import re

from sandbox import detect_commands
from agents.llm_client import call_agent_llm


IGNORED_DIRS = {
    ".git", "node_modules", ".venv", "venv",
    "__pycache__", ".pytest_cache", "dist", "build", ".next"
}

IMPORTANT_FILES = {
    "requirements.txt", "pyproject.toml", "setup.py",
    "setup.cfg", "package.json", "package-lock.json",
    "pom.xml", "build.gradle", "build.gradle.kts",
    "Cargo.toml", "go.mod", "Dockerfile", "Makefile",
    "Pipfile", "poetry.lock"
}

MAX_CONFIG_FILES = 50
MAX_FILE_SIZE = 500_000


def extract_json(response):
    if isinstance(response, dict):
        return response

    if not isinstance(response, str):
        raise ValueError("AI response is not valid text.")

    text = response.strip()

    try:
        result = json.loads(text)
        if isinstance(result, dict):
            return result
    except json.JSONDecodeError:
        pass

    text = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        text,
        flags=re.IGNORECASE
    ).strip()

    try:
        result = json.loads(text)
        if isinstance(result, dict):
            return result
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    if start >= 0:
        try:
            result, _ = json.JSONDecoder().raw_decode(text[start:])
            if isinstance(result, dict):
                return result
        except json.JSONDecodeError:
            pass

    raise ValueError("Could not parse AI response as JSON.")


def redact_secrets(text):
    patterns = [
        (
            r'(?i)(api[_-]?key|secret|password|token|access[_-]?key)'
            r'(\s*[:=]\s*)["\']?([^\s"\']{8,})',
            r'\1\2[REDACTED]'
        ),
        (r'(?i)sk-[a-zA-Z0-9_-]{12,}', '[REDACTED_API_KEY]'),
        (r'(?i)gh[pousr]_[A-Za-z0-9_]{20,}', '[REDACTED_GITHUB_TOKEN]')
    ]

    for pattern, replacement in patterns:
        text = re.sub(pattern, replacement, text)

    return text


def collect_config_files(root):
    config_files = []

    for path in root.rglob("*"):
        if len(config_files) >= MAX_CONFIG_FILES:
            break

        if not path.is_file() or path.is_symlink():
            continue

        try:
            relative = path.relative_to(root)

            if any(part.lower() in IGNORED_DIRS for part in relative.parts):
                continue

            if path.name.lower() in {
                ".env", ".env.local", ".env.production",
                "secrets.json", "credentials.json"
            }:
                continue

            if path.name not in IMPORTANT_FILES:
                continue

            if path.stat().st_size > MAX_FILE_SIZE:
                continue

            content = path.read_text(
                encoding="utf-8",
                errors="replace"
            )

            config_files.append({
                "path": relative.as_posix(),
                "content": redact_secrets(content[:10000])
            })

        except (OSError, ValueError):
            continue

    return config_files


def run(workspace, qa_result=None):
    """Inspect repository build configuration without executing commands."""

    root = Path(workspace).resolve()

    if not root.exists() or not root.is_dir():
        return {
            "summary": "Build analysis could not start because the workspace is invalid.",
            "recommended_commands": [],
            "commands": [],
            "dependencies": [],
            "risks": ["Repository workspace does not exist."],
            "recommendations": [],
            "build_blockers": [],
            "execution_status": "disabled_inspection_only",
            "execution_performed": False,
            "ai_note": "Invalid workspace."
        }

    try:
        commands = detect_commands(root)
        if not isinstance(commands, list):
            commands = []
        detection_error = None
    except Exception as error:
        commands = []
        detection_error = str(error)

    config_files = collect_config_files(root)

    qa_findings = []
    if isinstance(qa_result, dict):
        qa_findings = qa_result.get("findings", [])
        if not isinstance(qa_findings, list):
            qa_findings = []

    task = {
        "repository": root.name,
        "detected_commands": commands,
        "configuration_files": config_files,
        "qa_findings": qa_findings,
        "instructions": """
You are a senior build and release engineering specialist.

Analyze the supplied repository configuration.

Evaluate:
1. Build configuration correctness.
2. Dependency declarations and missing dependencies.
3. Runtime and language requirements.
4. Package manager configuration.
5. Build command suitability.
6. Configuration inconsistencies.
7. Likely build failures supported by supplied files.
8. QA findings that may prevent a successful build.

Rules:
- Do not execute any commands.
- Do not claim a build or test was performed.
- Do not invent dependencies or commands.
- Distinguish confirmed configuration problems from possible risks.
- Base conclusions on supplied configuration files.
- Do not claim complete repository coverage.
- Return only a valid JSON object.

Required structure:
{
  "summary": "Build analysis summary",
  "recommended_commands": [],
  "dependencies": [],
  "risks": [],
  "recommendations": [],
  "build_blockers": []
}
"""
    }

    fallback = {
        "summary": "Repository build configuration inspected. AI analysis unavailable.",
        "recommended_commands": commands,
        "dependencies": [],
        "risks": [],
        "recommendations": [],
        "build_blockers": []
    }

    try:
        response = call_agent_llm(
            "build",
            json.dumps(task, indent=2, default=str)
        )

        analysis = extract_json(response)

        for key, default in fallback.items():
            if key not in analysis or analysis[key] is None:
                analysis[key] = default

        if not isinstance(analysis["recommended_commands"], list):
            analysis["recommended_commands"] = commands

        for key in (
            "dependencies",
            "risks",
            "recommendations",
            "build_blockers"
        ):
            if not isinstance(analysis[key], list):
                analysis[key] = []

        ai_note = "Build Agent AI analysis completed."

    except Exception as error:
        analysis = fallback
        ai_note = f"Build Agent AI analysis unavailable: {error}"

    result = {
        **analysis,
        "commands": commands,
        "workspace": str(root),
        "configuration_files_inspected": len(config_files),
        "execution_status": "disabled_inspection_only",
        "execution_performed": False,
        "execution_mode": "inspection_only",
        "note": (
            "Build commands are recommendations only. "
            "Repository commands have not been executed. "
            "Execution remains disabled until an isolated runner is configured."
        ),
        "ai_note": ai_note
    }

    if detection_error:
        result["command_detection_note"] = detection_error

    return result


def execute(workspace, command):
    """Refuse build execution until an isolated runner is configured."""

    return {
        "status": "blocked_inspection_only",
        "execution_performed": False,
        "command": str(command),
        "message": (
            "Build execution is disabled. Configure and validate "
            "an isolated execution environment before enabling it."
        )
    }
