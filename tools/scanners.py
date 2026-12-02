
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from tools.docker_runner import run_in_docker


SCANNERS = {
    "pytest": True,
    "bandit": True,
    "semgrep": True,
    "pip-audit": True,
    "gitleaks": True,
}

TEST_TIMEOUT = 300
SECURITY_TIMEOUT = 600
MAX_OUTPUT_CHARS = 30000

IGNORED_DIRECTORIES = [
    ".git",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".tox",
    ".nox",
    "node_modules",
    "build",
    "dist",
]


def _parse_pytest_output(stdout: str, stderr: str = ""):
    output = f"{stdout}\n{stderr}"

    counts = {
        "collected": None,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "errors": 0,
        "collection_errors": 0,
    }

    patterns = {
        "passed": r"(\d+)\s+passed",
        "failed": r"(\d+)\s+failed",
        "skipped": r"(\d+)\s+skipped",
        "errors": r"(\d+)\s+errors?",
    }

    for key, pattern in patterns.items():
        match = re.search(pattern, output, re.IGNORECASE)
        if match:
            counts[key] = int(match.group(1))

    collected_match = re.search(
        r"collected\s+(\d+)\s+items?",
        output,
        re.IGNORECASE,
    )

    if collected_match:
        counts["collected"] = int(collected_match.group(1))

    collection_match = re.search(
        r"(\d+)\s+errors?\s+during\s+collection",
        output,
        re.IGNORECASE,
    )

    if collection_match:
        counts["collection_errors"] = int(collection_match.group(1))

    if re.search(r"no tests ran", output, re.IGNORECASE):
        counts["collected"] = 0

    return counts


def _classify_pytest_result(returncode, counts, stdout, stderr):
    output = f"{stdout}\n{stderr}".lower()

    if returncode is None:
        return "ERROR"

    if returncode == 5:
        return "NOT_COLLECTED"

    if counts["collection_errors"] > 0:
        return "ERROR"

    if counts["failed"] > 0:
        return "FAILED"

    if counts["errors"] > 0:
        return "ERROR"

    if returncode == 0:
        if counts["collected"] == 0:
            return "NOT_COLLECTED"

        if counts["passed"] > 0:
            return "PASSED"

        if counts["skipped"] > 0:
            return "SKIPPED"

        return "NOT_COLLECTED"

    if returncode == 1:
        if any(
            marker in output
            for marker in (
                "error collecting",
                "error during collection",
                "interrupted:",
                "collection errors",
                "failed to import",
            )
        ):
            return "ERROR"

        return "FAILED"

    return "ERROR"


def _run_pytest(workspace: Path, test_paths=None):
    container_command = [
        "python",
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
    ]

    for directory in IGNORED_DIRECTORIES:
        container_command.append(f"--ignore={directory}")

    if test_paths:
        container_command.extend(str(path) for path in test_paths)

    try:
        result = run_in_docker(
            workspace,
            container_command,
            timeout=TEST_TIMEOUT,
        )

        stdout = result.stdout or ""
        stderr = result.stderr or ""
        counts = _parse_pytest_output(stdout, stderr)

        status = (
            "ERROR"
            if result.timed_out
            else _classify_pytest_result(
                result.returncode,
                counts,
                stdout,
                stderr,
            )
        )

        errors = []

        if result.timed_out:
            errors.append(
                f"Pytest exceeded the {TEST_TIMEOUT}-second timeout."
            )
        elif result.returncode in (125, 126, 127):
            errors.append(
                "The Docker test runner could not start pytest. "
                "Check that Docker is available and the configured "
                "runner image contains pytest."
            )

        if status == "ERROR":
            if not errors:
                errors.append(
                    "Pytest encountered collection or execution errors. "
                    "Inspect stdout and stderr."
                )

        return {
            "status": status,
            "command": " ".join(result.command),
            "started": result.timed_out or result.returncode not in (
                None,
                125,
                126,
                127,
            ),
            "returncode": result.returncode,
            **counts,
            "errors": errors,
            "stdout": stdout[-MAX_OUTPUT_CHARS:],
            "stderr": stderr[-MAX_OUTPUT_CHARS:],
        }

    except (OSError, subprocess.SubprocessError) as error:
        command = ["docker", "run", *container_command]
        return {
            "status": "ERROR",
            "command": " ".join(command),
            "started": False,
            "returncode": None,
            "collected": None,
            "passed": None,
            "failed": None,
            "skipped": None,
            "errors": [
                f"Could not start the isolated Docker test runner: {error}"
            ],
            "collection_errors": 0,
            "stdout": "",
            "stderr": str(error),
        }


def _base_result(name, command):
    return {
        "scanner": name,
        "status": "FAILED",
        "started": False,
        "command": command,
        "returncode": None,
        "findings_count": None,
        "findings": [],
        "errors": [],
        "stdout": "",
        "stderr": "",
    }


def _redact_gitleaks_data(value):
    sensitive_keys = {"match", "secret", "raw"}

    if isinstance(value, dict):
        return {
            key: (
                "[REDACTED]"
                if key.lower() in sensitive_keys and item is not None
                else _redact_gitleaks_data(item)
            )
            for key, item in value.items()
        }

    if isinstance(value, list):
        return [_redact_gitleaks_data(item) for item in value]

    return value


def _count_findings(name, report):
    if name == "bandit":
        return len(report.get("results", []))

    if name == "semgrep":
        return len(report.get("results", []))

    if name == "pip-audit":
        dependencies = report.get("dependencies", [])
        return sum(
            len(dependency.get("vulns", []))
            for dependency in dependencies
        )

    if name == "gitleaks":
        return len(report) if isinstance(report, list) else 0

    return 0


def _find_executable(name):
    executable = shutil.which(name)

    if executable:
        return executable

    interpreter_executable = (
        Path(sys.executable).parent
        / f"{name}{'.exe' if os.name == 'nt' else ''}"
    )

    if interpreter_executable.is_file():
        return str(interpreter_executable)

    if name == "gitleaks":
        local_app_data = os.environ.get("LOCALAPPDATA")

        if local_app_data:
            package_dir = (
                Path(local_app_data)
                / "Microsoft"
                / "WinGet"
                / "Packages"
            )

            matches = list(
                package_dir.glob("Gitleaks.Gitleaks_*/gitleaks.exe")
            )

            if matches:
                return str(matches[0])

    return None


def _run_json_scanner(
    name,
    command,
    workspace,
    timeout=SECURITY_TIMEOUT,
    expected_returncodes=(0,),
    report_file=None,
):
    result_data = _base_result(name, command)

    try:
        completed = subprocess.run(
            command,
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=timeout,
            errors="replace",
        )

        stdout = completed.stdout or ""
        stderr = completed.stderr or ""

        result_data["started"] = True
        result_data["returncode"] = completed.returncode
        if name != "gitleaks":
            result_data["stdout"] = stdout[-MAX_OUTPUT_CHARS:]
            result_data["stderr"] = stderr[-MAX_OUTPUT_CHARS:]

        report_text = ""

        if report_file:
            report_path = Path(report_file)

            if report_path.exists():
                report_text = report_path.read_text(
                    encoding="utf-8",
                    errors="replace",
                )
        else:
            report_text = stdout

        if not report_text.strip():
            result_data["status"] = "FAILED"
            result_data["errors"].append(
                "Scanner did not produce its expected JSON report."
            )
            return result_data

        try:
            report = json.loads(report_text)
        except json.JSONDecodeError as error:
            result_data["status"] = "FAILED"
            result_data["errors"].append(
                f"Invalid JSON report: {error}"
            )
            return result_data

        if not isinstance(report, (dict, list)):
            result_data["status"] = "FAILED"
            result_data["errors"].append(
                "Scanner returned an unexpected JSON structure."
            )
            return result_data

        if name == "gitleaks":
            report = _redact_gitleaks_data(report)

        result_data["findings"] = report
        result_data["findings_count"] = _count_findings(name, report)

        if completed.returncode in expected_returncodes:
            result_data["status"] = "COMPLETED"
        else:
            result_data["status"] = "FAILED"
            result_data["errors"].append(
                f"Scanner exited with code {completed.returncode}."
            )

        return result_data

    except subprocess.TimeoutExpired as error:
        result_data["started"] = True
        result_data["errors"].append(
            f"Scanner exceeded its {timeout}-second timeout."
        )
        if name != "gitleaks":
            result_data["stdout"] = str(error.stdout or "")[-MAX_OUTPUT_CHARS:]
            result_data["stderr"] = str(error.stderr or "")[-MAX_OUTPUT_CHARS:]
        return result_data

    except OSError as error:
        result_data["errors"].append(str(error))
        if name != "gitleaks":
            result_data["stderr"] = str(error)
        return result_data

    finally:
        if report_file:
            try:
                Path(report_file).unlink(missing_ok=True)
            except OSError:
                pass


def _run_bandit(workspace: Path):
    executable = _find_executable("bandit")

    if executable:
        base_command = [executable]
    else:
        base_command = [sys.executable, "-m", "bandit"]

    command = base_command + [
        "-r",
        ".",
        "-f",
        "json",
        "-x",
        ",".join(IGNORED_DIRECTORIES),
    ]

    return _run_json_scanner(
        "bandit",
        command,
        workspace,
        expected_returncodes=(0, 1),
    )


def _run_semgrep(workspace: Path):
    executable = _find_executable("semgrep")

    if not executable:
        return {
            **_base_result("semgrep", []),
            "status": "SKIPPED",
            "errors": ["Semgrep executable was not found on PATH."],
        }

    command = [
        executable,
        "scan",
        "--config",
        "p/security-audit",
        "--json",
        "--quiet",
        "--metrics=off",
        ".",
    ]

    return _run_json_scanner(
        "semgrep",
        command,
        workspace,
        expected_returncodes=(0,),
    )


def _run_pip_audit(workspace: Path):
    requirements = workspace / "requirements.txt"

    if not requirements.is_file():
        return {
            **_base_result("pip-audit", []),
            "status": "SKIPPED",
            "errors": [
                "No root requirements.txt was found. "
                "Dependency auditing was not performed."
            ],
        }

    executable = _find_executable("pip-audit")

    if executable:
        base_command = [executable]
    else:
        base_command = [sys.executable, "-m", "pip_audit"]

    command = base_command + [
        "-r",
        str(requirements),
        "--format",
        "json",
    ]

    return _run_json_scanner(
        "pip-audit",
        command,
        workspace,
        expected_returncodes=(0, 1),
    )


def _run_gitleaks(workspace: Path):
    executable = _find_executable("gitleaks")

    if not executable:
        return {
            **_base_result("gitleaks", []),
            "status": "SKIPPED",
            "errors": ["Gitleaks executable was not found."],
        }

    report_handle = tempfile.NamedTemporaryFile(
        prefix="qa_gitleaks_",
        suffix=".json",
        delete=False,
    )
    report_path = report_handle.name
    report_handle.close()

    command = [
        executable,
        "dir",
        "--redact",
        "100",
        "--report-format",
        "json",
        "--report-path",
        report_path,
        str(workspace),
    ]

    return _run_json_scanner(
        "gitleaks",
        command,
        workspace,
        expected_returncodes=(0, 1),
        report_file=report_path,
    )


def scan(workspace: Path, tools=None, pytest_paths=None):
    """Run selected QA and security scanners against a repository."""

    results = {}
    selected_tools = tools if tools is not None else SCANNERS.keys()

    workspace = Path(workspace).resolve()

    if not workspace.exists() or not workspace.is_dir():
        raise ValueError(
            f"Repository workspace does not exist: {workspace}"
        )

    runners = {
        "bandit": _run_bandit,
        "semgrep": _run_semgrep,
        "pip-audit": _run_pip_audit,
        "gitleaks": _run_gitleaks,
    }

    for name in selected_tools:
        if name not in SCANNERS:
            results[name] = {
                "status": "SKIPPED",
                "returncode": None,
                "stdout": "",
                "stderr": "Unknown scanner.",
                "errors": ["Unknown scanner."],
            }
            continue

        if not SCANNERS[name]:
            results[name] = {
                "status": "SKIPPED",
                "returncode": None,
                "stdout": "",
                "stderr": "Scanner disabled in configuration.",
                "errors": ["Scanner disabled in configuration."],
            }
            continue

        if name == "pytest":
            results[name] = _run_pytest(
                workspace,
                test_paths=pytest_paths,
            )
            continue

        results[name] = runners[name](workspace)

    return results
