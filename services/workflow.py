
import ast
import os
import re
import asyncio
import difflib
import subprocess
import tempfile
import traceback
from pathlib import Path

from sqlalchemy import select

from database.session import AsyncSessionLocal
from database.models import (
    Workflow,
    AgentExecution,
    Approval,
    CodeChange,
)

from services.events import emit

from tools.github import clone_repository
from tools.scanners import scan
from tools.patches import safe_target

from agents.qa_analysis import QAAnalysisAgent
from agents.fix_planning import FixPlanningAgent
from agents.building import BuildingAgent
from agents.retesting import RetestingAgent
from agents.regression_tests import RegressionTestAgent
from agents.security import SecurityAgent


MAX_INVENTORY_FILES = 15
MAX_FILE_CHARS = 1500
MAX_TOTAL_INVENTORY_CHARS = 16000
MAX_BUILD_FILE_CHARS = 100000
MAX_TEST_OUTPUT_CHARS = 3000
MAX_GENERATED_TEST_CHARS = 20000

REQUIRED_SECURITY_SCANNERS = {
    "bandit",
    "semgrep",
    "pip-audit",
    "gitleaks",
}

SKIP_DIRECTORIES = {
    ".git", ".venv", "venv", "env", "__pycache__",
    "node_modules", "dist", "build", ".tox",
    ".pytest_cache", ".mypy_cache", ".idea", ".vscode",
}

SOURCE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx",
    ".java", ".go", ".rs", ".cpp", ".c",
    ".h", ".cs", ".php", ".rb",
    ".html", ".css", ".sql",
    ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg",
    ".md", ".txt", ".sh",
}


# ============================================================
# IDENTIFIER UTILITIES
# ============================================================

def _split_ids(value):
    """Split comma-separated identifiers while preserving order."""

    if value is None:
        return []

    values = (
        value
        if isinstance(value, (list, tuple, set))
        else [value]
    )

    result = []

    for item in values:
        if item is None:
            continue

        for part in str(item).split(","):
            identifier = part.strip()

            if identifier and identifier not in result:
                result.append(identifier)

    return result


def _normalise_fix_ids(value):
    """Normalize fix IDs without splitting commas inside an identifier."""

    if value is None:
        return []

    values = (
        value
        if isinstance(value, (list, tuple, set))
        else [value]
    )

    result = []

    for item in values:
        if item is None:
            continue

        identifier = str(item).strip()

        if identifier and identifier not in result:
            result.append(identifier)

    return result


def _finding_ids(item):
    """Return explicitly mapped individual finding IDs."""

    if not isinstance(item, dict):
        return []

    explicit = item.get("finding_ids")

    if explicit is not None:
        return _split_ids(explicit)

    explicit = item.get("finding_id")

    if explicit is not None:
        return _split_ids(explicit)

    return []


def _normalise_path(path):
    return str(path).replace("\\", "/").strip()


# ============================================================
# REPOSITORY INVENTORY
# ============================================================

def _inventory(root: Path):
    root = root.resolve()
    items = []
    total_chars = 0
    files = []

    for path in root.rglob("*"):
        if path.is_symlink():
            continue

        if not path.is_file():
            continue

        try:
            resolved_path = path.resolve(strict=True)
            resolved_path.relative_to(root)
        except (OSError, ValueError):
            continue

        relative = resolved_path.relative_to(root)

        if any(part in SKIP_DIRECTORIES for part in relative.parts):
            continue

        if resolved_path.suffix.lower() not in SOURCE_EXTENSIONS:
            continue

        files.append(resolved_path)

    important = {
        "readme.md": 0,
        "pyproject.toml": 1,
        "requirements.txt": 2,
        "package.json": 3,
        "setup.py": 4,
        "main.py": 5,
        "app.py": 6,
        "manage.py": 7,
    }

    files.sort(
        key=lambda p: (
            important.get(p.name.lower(), 10),
            len(p.parts),
            str(p).lower(),
        )
    )

    for path in files:
        if len(items) >= MAX_INVENTORY_FILES:
            break

        try:
            if path.stat().st_size > 150000:
                continue

            remaining = MAX_TOTAL_INVENTORY_CHARS - total_chars

            if remaining <= 0:
                break

            content = path.read_text(
                encoding="utf-8",
                errors="replace",
            )

            content = content[:min(MAX_FILE_CHARS, remaining)]

            items.append({
                "path": str(path.relative_to(root)),
                "content": content,
            })

            total_chars += len(content)

        except OSError:
            continue

    return items


# ============================================================
# SOURCE SNAPSHOTS
# ============================================================

def _snapshot_files(root: Path, file_context: list):
    snapshots = {}

    for item in file_context:
        relative = item.get("path")

        if not relative:
            continue

        target = safe_target(root, relative)

        if not target.is_file():
            continue

        try:
            if target.stat().st_size > MAX_BUILD_FILE_CHARS:
                continue

            snapshots[_normalise_path(relative)] = target.read_text(
                encoding="utf-8",
                errors="replace",
            )

        except OSError:
            continue

    return snapshots


def _capture_missing_original_files(
    root: Path,
    executable_fixes: list,
    original_sources: dict,
):
    for fix in executable_fixes:
        for file_data in fix.get("files", []):
            path = file_data.get("path")

            if not path:
                continue

            path = _normalise_path(path)

            if path in original_sources:
                continue

            target = safe_target(root, path)

            if not target.is_file():
                continue

            try:
                if target.stat().st_size > MAX_BUILD_FILE_CHARS:
                    continue

                original_sources[path] = target.read_text(
                    encoding="utf-8",
                    errors="replace",
                )

            except OSError:
                continue


def _read_modified_files(root: Path, paths: list):
    result = []

    for relative in sorted(set(paths)):
        target = safe_target(root, relative)

        if not target.is_file():
            continue

        try:
            if target.stat().st_size > MAX_BUILD_FILE_CHARS:
                continue

            result.append({
                "path": str(relative),
                "content": target.read_text(
                    encoding="utf-8",
                    errors="replace",
                ),
            })

        except OSError:
            continue

    return result


# ============================================================
# TEST RESULT NORMALIZATION
# ============================================================

def _parse_pytest_output(stdout, stderr):
    output = f"{stdout or ''}\n{stderr or ''}"

    counts = {
        "collected": None,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "collection_errors": 0,
    }

    summary_match = re.search(
        r"(?P<summary>(?:\d+\s+"
        r"(?:passed|failed|skipped|error|errors|xfailed|xpassed)"
        r"(?:,\s*)?)+)",
        output,
        re.IGNORECASE,
    )

    if summary_match:
        summary = summary_match.group("summary")

        for number, label in re.findall(
            r"(\d+)\s+(passed|failed|skipped|errors?|xfailed|xpassed)",
            summary,
            re.IGNORECASE,
        ):
            label = label.lower()
            count = int(number)

            if label == "passed":
                counts["passed"] += count
            elif label == "failed":
                counts["failed"] += count
            elif label == "skipped":
                counts["skipped"] += count

    collected_match = re.search(
        r"collected\s+(\d+)\s+items?",
        output,
        re.IGNORECASE,
    )

    if collected_match:
        counts["collected"] = int(collected_match.group(1))

    if re.search(r"no tests ran", output, re.IGNORECASE):
        counts["collected"] = 0

    collection_match = re.search(
        r"(\d+)\s+errors?\s+during\s+collection",
        output,
        re.IGNORECASE,
    )

    if collection_match:
        counts["collection_errors"] = int(
            collection_match.group(1)
        )

    if counts["collected"] is None:
        executed = (
            counts["passed"]
            + counts["failed"]
            + counts["skipped"]
        )

        if executed:
            counts["collected"] = executed

    return counts


def _normalise_test_results(results):
    pytest = (
        results.get("pytest", {})
        if isinstance(results, dict)
        else {}
    )

    if not isinstance(pytest, dict):
        pytest = {}

    stdout = str(pytest.get("stdout") or "")
    stderr = str(pytest.get("stderr") or "")

    returncode = pytest.get("returncode")

    scanner_status = str(
        pytest.get("status") or ""
    ).upper()

    counts = _parse_pytest_output(stdout, stderr)

    for key in (
        "collected",
        "passed",
        "failed",
        "skipped",
        "collection_errors",
    ):
        value = pytest.get(key)

        if isinstance(value, int) and not isinstance(value, bool):
            counts[key] = value

    errors = pytest.get("errors", [])

    if not isinstance(errors, list):
        errors = [str(errors)]

    collection_errors = counts["collection_errors"]

    if scanner_status == "SKIPPED":
        status = "SKIPPED"

    elif scanner_status == "NOT_COLLECTED" or returncode == 5:
        status = "NOT_COLLECTED"

    elif scanner_status == "ERROR" or collection_errors > 0:
        status = "ERROR"

    elif returncode is None:
        status = (
            "NOT_RUN"
            if not pytest.get("started")
            else "ERROR"
        )

    elif counts["failed"] > 0:
        status = "FAILED"

    elif returncode == 0:
        if counts["collected"] == 0:
            status = "NOT_COLLECTED"
        elif counts["passed"] > 0:
            status = "PASSED"
        elif counts["skipped"] > 0:
            status = "SKIPPED"
        else:
            status = "NOT_COLLECTED"

    elif returncode == 1:
        status = "FAILED"

    else:
        status = "ERROR"

    return {
        "command": pytest.get(
            "command",
            "python -m pytest",
        ),
        "status": status,
        "exit_code": returncode,
        **counts,
        "errors": errors,
        "stdout": stdout[-MAX_TEST_OUTPUT_CHARS:],
        "stderr": stderr[-MAX_TEST_OUTPUT_CHARS:],
    }


def _normalise_generated_regression_tests(output, finding_ids):
    expected_ids = set(finding_ids)
    test_code = {}
    errors = {}
    notes = []

    if not isinstance(output, dict) or not isinstance(
        output.get("tests"),
        list,
    ):
        reason = "The regression test generator returned no tests list."
        return {}, {finding_id: reason for finding_id in expected_ids}, [reason]

    for entry in output["tests"]:
        if not isinstance(entry, dict):
            notes.append("Ignored a malformed generated test entry.")
            continue

        finding_id = entry.get("finding_id")

        if not isinstance(finding_id, str):
            notes.append("Ignored a generated test without a finding ID.")
            continue

        finding_id = finding_id.strip()

        if finding_id not in expected_ids:
            notes.append(
                f"Ignored generated test for unapproved finding {finding_id}."
            )
            continue

        if finding_id in test_code or finding_id in errors:
            test_code.pop(finding_id, None)
            errors[finding_id] = (
                "The generator returned multiple tests for this finding."
            )
            continue

        code = entry.get("code")

        if not isinstance(code, str) or not code.strip():
            errors[finding_id] = "The generated test code was empty."
            continue

        if len(code) > MAX_GENERATED_TEST_CHARS:
            errors[finding_id] = (
                f"The generated test exceeded {MAX_GENERATED_TEST_CHARS} "
                "characters."
            )
            continue

        try:
            module = ast.parse(code)
        except SyntaxError as error:
            errors[finding_id] = (
                "The generated test has invalid Python syntax: "
                f"{error.msg}."
            )
            continue

        test_functions = [
            node
            for node in ast.walk(module)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test_")
        ]

        if not test_functions:
            errors[finding_id] = (
                "The generated module contains no pytest test function."
            )
            continue

        if any(
            not any(
                isinstance(node, ast.Assert)
                for node in ast.walk(function)
            )
            for function in test_functions
        ):
            errors[finding_id] = (
                "Every generated test function must contain an assertion."
            )
            continue

        test_code[finding_id] = code

    limitations = output.get("limitations", [])

    if isinstance(limitations, list):
        notes.extend(
            str(limitation)
            for limitation in limitations
            if limitation
        )
    elif limitations:
        notes.append(str(limitations))

    for finding_id in expected_ids:
        if finding_id not in test_code and finding_id not in errors:
            errors[finding_id] = (
                "No regression test was generated for this finding."
            )

    return test_code, errors, notes


def _generated_test_error(reason):
    return {
        "command": "python -m pytest <generated regression test>",
        "status": "NOT_RUN",
        "exit_code": None,
        "collected": 0,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "errors": [reason],
        "stdout": "",
        "stderr": "",
    }


def _aggregate_generated_test_results(
    initial_results,
    finding_ids,
    results_by_finding,
    test_details,
    generation_notes,
):
    results = [
        results_by_finding[finding_id]
        for finding_id in finding_ids
        if results_by_finding.get(finding_id) is not None
    ]
    statuses = [result["status"] for result in results]
    missing_results = any(
        results_by_finding.get(finding_id) is None
        for finding_id in finding_ids
    )

    if "FAILED" in statuses:
        status = "FAILED"
    elif "ERROR" in statuses:
        status = "ERROR"
    elif missing_results or "NOT_RUN" in statuses:
        status = "ERROR" if statuses else "NOT_COLLECTED"
    elif "NOT_COLLECTED" in statuses:
        status = "NOT_COLLECTED"
    elif "SKIPPED" in statuses:
        status = "SKIPPED"
    elif statuses and all(item == "PASSED" for item in statuses):
        status = "PASSED"
    else:
        status = "NOT_COLLECTED"

    errors = list(generation_notes)

    for result in results:
        errors.extend(str(error) for error in result.get("errors", []))

    return {
        "command": "python -m pytest (generated regression tests)",
        "status": status,
        "exit_code": (
            0 if status == "PASSED"
            else 1 if status == "FAILED"
            else initial_results.get("exit_code")
            if status == "NOT_COLLECTED"
            else None
        ),
        "collected": sum(
            count
            for result in results
            for count in (result.get("collected"),)
            if isinstance(count, int) and not isinstance(count, bool)
        ),
        "passed": sum(
            count
            for result in results
            for count in (result.get("passed"),)
            if isinstance(count, int) and not isinstance(count, bool)
        ),
        "failed": sum(
            count
            for result in results
            for count in (result.get("failed"),)
            if isinstance(count, int) and not isinstance(count, bool)
        ),
        "skipped": sum(
            count
            for result in results
            for count in (result.get("skipped"),)
            if isinstance(count, int) and not isinstance(count, bool)
        ),
        "errors": errors,
        "initial_run": initial_results,
        "generated_regression_tests": test_details,
    }


def _should_generate_regression_tests(
    baseline_test_results,
    post_change_test_results,
    approved_fixes,
):
    return (
        bool(approved_fixes)
        and isinstance(baseline_test_results, dict)
        and isinstance(post_change_test_results, dict)
        and baseline_test_results.get("status") == "NOT_COLLECTED"
        and post_change_test_results.get("status") == "NOT_COLLECTED"
    )


async def _generate_and_run_regression_tests(
    workflow_id,
    root,
    approved_fixes,
    approved_findings,
    source_comparisons,
    modified_sources,
    initial_test_results,
):
    root = Path(root).resolve()
    finding_ids = sorted({
        finding_id
        for fix in approved_fixes
        for finding_id in _finding_ids(fix)
    })
    results_by_finding = {
        finding_id: None
        for finding_id in finding_ids
    }
    test_details = []
    agent_test_results = []
    notes = []

    if not any(
        Path(source.get("path", "")).suffix.lower() == ".py"
        for source in modified_sources
    ):
        notes.append(
            "Regression test generation is currently supported only for "
            "Python changes because the isolated test runner uses pytest."
        )
        test_details = [
            {
                "finding_id": finding_id,
                "status": "NOT_RUN",
                "errors": [notes[0]],
            }
            for finding_id in finding_ids
        ]
    else:
        try:
            output = await _agent(
                workflow_id,
                RegressionTestAgent(),
                {
                    "approved_fixes": approved_fixes,
                    "approved_findings": approved_findings,
                    "source_comparisons": source_comparisons,
                },
            )
        except Exception as error:
            output = None
            notes.append(
                "Regression test generation failed: "
                f"{error}"
            )

        test_code, generation_errors, generation_notes = (
            _normalise_generated_regression_tests(
                output,
                finding_ids,
            )
        )
        notes.extend(generation_notes)

        with tempfile.TemporaryDirectory(
            prefix="qa_engine_regression_",
            dir=root,
        ) as temp_directory:
            temp_root = Path(temp_directory)

            for index, finding_id in enumerate(finding_ids):
                code = test_code.get(finding_id)

                if code is None:
                    result = _generated_test_error(
                        generation_errors.get(
                            finding_id,
                            "No regression test was available to run.",
                        )
                    )
                else:
                    test_path = temp_root / f"test_regression_{index}.py"
                    test_path.write_text(code, encoding="utf-8")
                    relative_path = test_path.relative_to(root).as_posix()

                    try:
                        scan_results = await asyncio.to_thread(
                            scan,
                            root,
                            ["pytest"],
                            [relative_path],
                        )
                        result = _normalise_test_results(scan_results)
                    except Exception as error:
                        result = _generated_test_error(
                            f"Generated regression test execution failed: {error}"
                        )
                        result["status"] = "ERROR"

                    if result["status"] == "PASSED" and (
                        result.get("failed", 0) > 0
                        or result.get("skipped", 0) > 0
                        or result.get("passed", 0) < 1
                    ):
                        result["status"] = (
                            "SKIPPED"
                            if result.get("skipped", 0) > 0
                            and result.get("failed", 0) == 0
                            else "FAILED"
                        )

                    agent_test_results.append({
                        "finding_id": finding_id,
                        "code": code,
                        "test_result": result,
                    })

                results_by_finding[finding_id] = result
                test_details.append({
                    "finding_id": finding_id,
                    "status": result["status"],
                    "command": result.get("command"),
                    "exit_code": result.get("exit_code"),
                    "collected": result.get("collected"),
                    "passed": result.get("passed"),
                    "failed": result.get("failed"),
                    "skipped": result.get("skipped"),
                    "errors": result.get("errors", []),
                })

    combined_results = _aggregate_generated_test_results(
        initial_test_results,
        finding_ids,
        results_by_finding,
        test_details,
        notes,
    )

    return (
        agent_test_results,
        test_details,
        results_by_finding,
        combined_results,
        notes,
    )


def _compact_scan_results(results):
    compact = {}

    for name, result in results.items():
        if not isinstance(result, dict):
            continue

        compact[name] = {
            "status": result.get("status"),
            "returncode": result.get("returncode"),
            "collected": result.get("collected"),
            "passed": result.get("passed"),
            "failed": result.get("failed"),
            "skipped": result.get("skipped"),
            "collection_errors": result.get("collection_errors"),
            "errors": result.get("errors", []),
            "stdout": str(
                result.get("stdout", "")
            )[-MAX_TEST_OUTPUT_CHARS:],
            "stderr": str(
                result.get("stderr", "")
            )[-MAX_TEST_OUTPUT_CHARS:],
        }

    return compact


# ============================================================
# FIX PLAN NORMALIZATION
# ============================================================

def _normalise_fix_plans(
    planning: dict,
    findings: list | None = None,
):
    raw_fixes = planning.get("fixes")

    if not isinstance(raw_fixes, list):
        raw_fixes = planning.get("plans", [])

    if not isinstance(raw_fixes, list):
        raise ValueError(
            "Fix Planning Agent did not return a fixes array."
        )

    known_finding_ids = {
        str(item["id"]).strip()
        for item in (findings or [])
        if isinstance(item, dict) and item.get("id")
    }

    if raw_fixes and not known_finding_ids:
        raise ValueError(
            "Cannot validate fix plans because QA finding IDs are unavailable."
        )

    fixes = []
    seen_fix_ids = set()
    seen_finding_ids = set()

    for index, item in enumerate(raw_fixes, start=1):
        if not isinstance(item, dict):
            raise ValueError(
                f"Fix plan {index} is not a JSON object."
            )

        raw_id = item.get("id") or item.get("fix_id")

        if not raw_id:
            raise ValueError(
                f"Fix plan {index} has no fix ID."
            )

        fix_id = str(raw_id).strip()

        if not fix_id or fix_id in seen_fix_ids:
            raise ValueError(
                f"Missing or duplicate fix ID: {fix_id!r}"
            )

        explicit = item.get("finding_ids")

        if explicit is not None:
            finding_ids = _split_ids(explicit)

        elif item.get("finding_id") is not None:
            finding_ids = _split_ids(item["finding_id"])

        else:
            # Resolve combined fix IDs using the actual QA finding IDs.
            # Do not split IDs on hyphens: the individual IDs contain
            # hyphens themselves.
            finding_ids = [
                finding_id
                for finding_id in sorted(
                    known_finding_ids,
                    key=len,
                    reverse=True,
                )
                if re.search(
                    r"(?<![A-Za-z0-9])"
                    + re.escape(finding_id)
                    + r"(?![A-Za-z0-9])",
                    fix_id,
                )
            ]

        if not finding_ids:
            raise ValueError(
                f"Cannot map fix {fix_id} to individual QA finding IDs."
            )

        unknown = set(finding_ids) - known_finding_ids

        if unknown:
            raise ValueError(
                f"Fix {fix_id} references unknown finding IDs: "
                + ", ".join(sorted(unknown))
            )

        overlap = seen_finding_ids.intersection(finding_ids)

        if overlap:
            raise ValueError(
                "The same QA finding is assigned to multiple fix plans: "
                + ", ".join(sorted(overlap))
            )

        seen_fix_ids.add(fix_id)
        seen_finding_ids.update(finding_ids)

        title = (
            item.get("title")
            or item.get("proposed_change")
            or item.get("root_cause")
            or f"Proposed fix for {', '.join(finding_ids)}"
        )

        explanation = (
            item.get("explanation")
            or item.get("change_description")
            or item.get("implementation_strategy")
            or item.get("proposed_change")
            or item.get("root_cause")
            or "No explanation supplied."
        )

        files = item.get("files", [])

        if not isinstance(files, list):
            files = []

        files = list(files)

        if item.get("file") and not any(
            isinstance(entry, dict)
            and (
                entry.get("path") or entry.get("file")
            ) == item.get("file")
            for entry in files
        ):
            files.append({"path": str(item["file"])})

        normalized = dict(item)

        normalized.update({
            "id": fix_id,
            "fix_id": fix_id,
            "finding_id": finding_ids[0],
            "finding_ids": finding_ids,
            "title": str(title),
            "explanation": str(explanation),
            "risk": str(item.get("risk", "UNSPECIFIED")),
            "root_cause": item.get("root_cause", ""),
            "implementation_strategy": (
                item.get("implementation_strategy")
                or item.get("change_description")
                or ""
            ),
            "change_description": item.get("change_description", ""),
            "expected_behavior": item.get("expected_behavior", ""),
            "diff": item.get("diff", ""),
            "test_recommendations": item.get(
                "test_recommendations",
                [],
            ),
            "regression_tests": item.get(
                "regression_tests",
                item.get("test_recommendations", []),
            ),
            "requires_manual_review": bool(
                item.get("requires_manual_review", False)
            ),
            "requires_investigation": bool(
                item.get("requires_investigation", False)
            ),
            "files": files,
        })

        fixes.append(normalized)

    return fixes


# ============================================================
# BUILD OUTPUT NORMALIZATION
# ============================================================

def _normalise_build_patches(
    build_output: dict,
    approved_fixes: list,
):
    if not isinstance(build_output, dict):
        raise ValueError(
            "Building Agent output must be a JSON object."
        )

    patches = build_output.get("patches")

    if not isinstance(patches, list):
        raise ValueError(
            "Building Agent output must contain a patches array."
        )

    approved_by_id = {
        str(fix["id"]): fix
        for fix in approved_fixes
    }

    if len(approved_by_id) != len(approved_fixes):
        raise ValueError(
            "Approved fix plans contain duplicate IDs."
        )

    grouped = {}

    for index, item in enumerate(patches, start=1):
        if not isinstance(item, dict):
            raise ValueError(
                f"Building patch {index} is not a JSON object."
            )

        if not isinstance(item.get("fix_ids"), list):
            raise ValueError(
                f"Building patch {index} is missing fix_ids."
            )

        if not isinstance(item.get("finding_ids"), list):
            raise ValueError(
                f"Building patch {index} is missing finding_ids."
            )

        fix_ids = _normalise_fix_ids(item["fix_ids"])
        finding_ids = _split_ids(item["finding_ids"])

        if not fix_ids or not finding_ids:
            raise ValueError(
                f"Building patch {index} has empty identifier arrays."
            )

        unknown_fix_ids = set(fix_ids) - set(approved_by_id)

        if unknown_fix_ids:
            raise ValueError(
                "Building Agent returned unapproved fix IDs: "
                + ", ".join(sorted(unknown_fix_ids))
            )

        expected_finding_ids = set()

        for fix_id in fix_ids:
            expected_finding_ids.update(
                _finding_ids(approved_by_id[fix_id])
            )

        if not expected_finding_ids:
            raise ValueError(
                "Approved fixes have no individual finding mapping."
            )

        supplied_finding_ids = set(finding_ids)

        if supplied_finding_ids != expected_finding_ids:
            missing = expected_finding_ids - supplied_finding_ids
            extra = supplied_finding_ids - expected_finding_ids

            details = []

            if missing:
                details.append(
                    "missing: " + ", ".join(sorted(missing))
                )

            if extra:
                details.append(
                    "unexpected: " + ", ".join(sorted(extra))
                )

            raise ValueError(
                "Incorrect finding_ids mapping for "
                + ", ".join(fix_ids)
                + ". "
                + "; ".join(details)
            )

        path = item.get("file")

        if not isinstance(path, str) or not path.strip():
            raise ValueError(
                f"Building patch {index} has no valid file path."
            )

        path = _normalise_path(path)

        patch = item.get("patch") or ""

        if not isinstance(patch, str):
            raise ValueError(
                f"Patch for {path} must be a string."
            )

        updated_content = item.get("updated_content")

        if updated_content is not None and not isinstance(
            updated_content,
            str,
        ):
            raise ValueError(
                f"Invalid updated_content for {path}."
            )

        if updated_content is None and not patch.strip():
            raise ValueError(
                f"Patch for {path} contains no usable changes."
            )

        normalized_path = path.casefold()
        entry = grouped.get(normalized_path)

        if entry is None:
            entry = {
                "path": path,
                "diff": patch.strip(),
                "updated_content": updated_content,
                "fix_ids": set(),
                "finding_ids": set(),
            }

            grouped[normalized_path] = entry

        else:
            existing = entry["updated_content"]

            if (
                existing is not None
                and updated_content is not None
                and existing != updated_content
            ):
                raise ValueError(
                    f"Conflicting complete file contents returned for {path}."
                )

            if (
                existing is None
                and updated_content is None
                and patch.strip()
                and entry["diff"]
                and entry["diff"] != patch.strip()
            ):
                raise ValueError(
                    f"Multiple independent diffs returned for {path}. "
                    "The Building Agent must consolidate them."
                )

            if (
                existing is not None
                and patch.strip()
                and entry["diff"]
                and entry["diff"] != patch.strip()
            ):
                raise ValueError(
                    f"Conflicting patch strings returned for {path}."
                )

            if existing is None and updated_content is not None:
                entry["updated_content"] = updated_content

            if not entry["diff"] and patch.strip():
                entry["diff"] = patch.strip()

        entry["fix_ids"].update(fix_ids)
        entry["finding_ids"].update(finding_ids)

    result = []

    for entry in grouped.values():
        fix_ids = sorted(entry["fix_ids"])
        finding_ids = sorted(entry["finding_ids"])

        result.append({
            "id": fix_ids[0],
            "fix_ids": fix_ids,
            "finding_ids": finding_ids,
            "files": [{
                "path": entry["path"],
                "diff": entry["diff"],
                "updated_content": entry["updated_content"],
            }],
        })

    return result


def _normalise_build_blocked(
    build_output: dict,
    approved_fixes: list,
):
    raw_blocked = build_output.get("blocked", [])

    if not isinstance(raw_blocked, list):
        raise ValueError(
            "Building Agent blocked must be an array."
        )

    approved_by_id = {
        str(fix["id"]): fix
        for fix in approved_fixes
    }

    blocked_by_id = {}

    for index, item in enumerate(raw_blocked, start=1):
        if not isinstance(item, dict):
            raise ValueError(
                f"Blocked entry {index} is invalid."
            )

        fix_id = str(item.get("fix_id") or "").strip()
        finding_id = str(item.get("finding_id") or "").strip()
        reason = str(item.get("reason") or "").strip()

        if fix_id not in approved_by_id:
            raise ValueError(
                f"Building Agent blocked an unknown fix: {fix_id}"
            )

        if not finding_id:
            raise ValueError(
                f"Blocked entry for {fix_id} has no finding_id."
            )

        if not reason:
            raise ValueError(
                f"Blocked entry for {fix_id} has no reason."
            )

        expected = set(
            _finding_ids(approved_by_id[fix_id])
        )

        if finding_id not in expected:
            raise ValueError(
                f"Finding {finding_id} does not belong to fix {fix_id}."
            )

        blocked_by_id.setdefault(fix_id, {})

        if finding_id in blocked_by_id[fix_id]:
            raise ValueError(
                f"Duplicate blocked finding {finding_id}."
            )

        blocked_by_id[fix_id][finding_id] = reason

    normalized = []

    for fix_id, finding_map in blocked_by_id.items():
        expected = set(
            _finding_ids(approved_by_id[fix_id])
        )

        if set(finding_map) != expected:
            missing = expected - set(finding_map)

            raise ValueError(
                f"Blocked combined fix {fix_id} does not account for "
                "all its findings. Missing: "
                + ", ".join(sorted(missing))
            )

        for finding_id, reason in finding_map.items():
            normalized.append({
                "fix_id": fix_id,
                "finding_id": finding_id,
                "reason": reason,
            })

    return normalized


# ============================================================
# BUILDING FILE CONTEXT
# ============================================================

def _build_file_context(
    root: Path,
    approved_fixes: list,
    findings: list,
):
    finding_by_id = {
        str(item.get("id")): item
        for item in findings
        if isinstance(item, dict) and item.get("id")
    }

    paths = set()

    for fix in approved_fixes:
        for item in fix.get("files", []):
            if isinstance(item, dict):
                candidate = item.get("path") or item.get("file")

                if candidate:
                    paths.add(_normalise_path(candidate))

        if fix.get("file"):
            paths.add(_normalise_path(fix["file"]))

        for finding_id in _finding_ids(fix):
            finding = finding_by_id.get(finding_id)

            if finding and finding.get("file"):
                paths.add(_normalise_path(finding["file"]))

    result = []

    for relative in sorted(paths):
        target = safe_target(root, relative)

        if not target.is_file():
            continue

        try:
            if target.stat().st_size > MAX_BUILD_FILE_CHARS:
                continue

            result.append({
                "path": relative,
                "content": target.read_text(
                    encoding="utf-8",
                    errors="replace",
                ),
            })

        except OSError:
            continue

    return result


# ============================================================
# RETEST OUTPUT VALIDATION
# ============================================================

def _fallback_retest(
    approved_fixes,
    test_results,
    reason,
):
    entries = []
    seen = set()

    for fix in approved_fixes:
        for finding_id in _finding_ids(fix):
            if finding_id in seen:
                continue

            seen.add(finding_id)

            entries.append({
                "finding_id": finding_id,
                "implementation_status": "BLOCKED",
                "verification_status": "UNVERIFIED",
                "reason": (
                    "Retesting could not establish successful verification. "
                    + reason
                ),
                "required_test": (
                    "Add and execute a regression test directly "
                    "covering the original finding."
                ),
                "expected_behavior": (
                    fix.get("expected_behavior")
                    or "The original defect should no longer occur."
                ),
            })

    return {
        "summary": (
            "Retesting analysis was unavailable; "
            "no fixes are verified."
        ),
        "tests": test_results,
        "verified_fixes": [],
        "failed_fixes": [],
        "unverified_fixes": entries,
        "regressions": [],
        "notes": [reason],
    }


def _validate_retest_accountability(
    retest,
    approved_fixes,
    test_results,
    required_test_results=None,
):
    if not isinstance(retest, dict):
        return _fallback_retest(
            approved_fixes,
            test_results,
            "The Retesting Agent returned an invalid response.",
        )

    approved_ids = set()

    for fix in approved_fixes:
        approved_ids.update(_finding_ids(fix))

    priority = {
        "verified_fixes": 1,
        "unverified_fixes": 2,
        "failed_fixes": 3,
    }

    candidates = {}
    unknown_ids = []

    for category, rank in priority.items():
        items = retest.get(category, [])

        if not isinstance(items, list):
            continue

        for item in items:
            if not isinstance(item, dict):
                continue

            identifiers = _split_ids(
                item.get("finding_id")
                or item.get("finding_ids")
            )

            for finding_id in identifiers:
                if finding_id not in approved_ids:
                    unknown_ids.append(finding_id)
                    continue

                existing = candidates.get(finding_id)

                if existing is None or rank > existing["rank"]:
                    normalized = dict(item)
                    normalized["finding_id"] = finding_id

                    candidates[finding_id] = {
                        "rank": rank,
                        "category": category,
                        "item": normalized,
                    }

    categories = {
        "verified_fixes": [],
        "failed_fixes": [],
        "unverified_fixes": [],
    }

    for finding_id in sorted(approved_ids):
        selected = candidates.get(finding_id)

        if selected is None:
            categories["unverified_fixes"].append({
                "finding_id": finding_id,
                "implementation_status": "UNKNOWN",
                "verification_status": "UNVERIFIED",
                "reason": (
                    "The Retesting Agent did not provide a verification "
                    "result for this approved finding."
                ),
            })
            continue

        category = selected["category"]
        item = selected["item"]

        if category == "verified_fixes":
            if required_test_results is not None:
                relevant_result = required_test_results.get(finding_id)
                tests_passed = (
                    isinstance(relevant_result, dict)
                    and relevant_result.get("status") == "PASSED"
                )
            else:
                tests_passed = test_results.get("status") == "PASSED"

            if tests_passed:
                item["verification_status"] = "VERIFIED"
            else:
                category = "unverified_fixes"
                item["verification_status"] = "UNVERIFIED"
                item["reason"] = (
                    "The relevant regression test did not pass; "
                    "verification is not supported by the test evidence."
                )

        elif category == "failed_fixes":
            item["verification_status"] = "FAILED"

        else:
            item["verification_status"] = "UNVERIFIED"

        categories[category].append(item)

    result = dict(retest)
    result.update(categories)

    notes = result.get("notes", [])

    if not isinstance(notes, list):
        notes = [str(notes)]

    if unknown_ids:
        notes.append(
            "Ignored unapproved or unknown finding IDs returned by "
            "Retesting Agent: "
            + ", ".join(sorted(set(unknown_ids)))
        )

    result["notes"] = notes
    result["tests"] = test_results

    return result


def _append_blocked_retest_entries(
    retest,
    blocked_fixes,
    approved_fixes,
):
    """Ensure blocked fixes can never be reported as verified."""

    if not blocked_fixes:
        return retest

    blocked_ids = {
        item["finding_id"]
        for item in blocked_fixes
    }

    for category in (
        "verified_fixes",
        "failed_fixes",
        "unverified_fixes",
    ):
        retest[category] = [
            item
            for item in retest.get(category, [])
            if item.get("finding_id") not in blocked_ids
        ]

    approved_by_id = {
        str(fix["id"]): fix
        for fix in approved_fixes
    }

    for item in blocked_fixes:
        fix = approved_by_id[item["fix_id"]]

        retest["unverified_fixes"].append({
            "finding_id": item["finding_id"],
            "implementation_status": "BLOCKED",
            "verification_status": "UNVERIFIED",
            "reason": item["reason"],
            "expected_behavior": fix.get("expected_behavior"),
        })

    return retest


# ============================================================
# AGENT EXECUTION
# ============================================================

async def _agent(
    workflow_id: str,
    agent,
    payload: dict,
):
    async with AsyncSessionLocal() as s:
        row = AgentExecution(
            workflow_id=workflow_id,
            agent=agent.name,
            status="running",
            output={},
        )

        s.add(row)
        await s.commit()

        row_id = row.id

    await emit(
        workflow_id,
        agent.name,
        f"{agent.name} started",
    )

    try:
        output = await agent.run(payload)

        if not isinstance(output, dict):
            raise ValueError(
                f"{agent.name} returned an invalid response. "
                "Expected a JSON object."
            )

        async with AsyncSessionLocal() as s:
            row = await s.get(AgentExecution, row_id)

            if row:
                row.status = "completed"
                row.output = output
                await s.commit()

        await emit(
            workflow_id,
            agent.name,
            f"{agent.name} completed",
            payload={"output": output},
        )

        return output

    except Exception as e:
        error_traceback = traceback.format_exc()

        print(
            f"\nAGENT ERROR [{agent.name}]\n"
            f"{error_traceback}"
        )

        async with AsyncSessionLocal() as s:
            row = await s.get(AgentExecution, row_id)

            if row:
                row.status = "failed"
                row.output = {
                    "error": str(e),
                    "traceback": error_traceback,
                }

                await s.commit()

        await emit(
            workflow_id,
            agent.name,
            f"{agent.name} failed: {e}",
            "error",
        )

        raise


# ============================================================
# PATCH UTILITIES
# ============================================================

def _strip_markdown_fence(value: str) -> str:
    value = value.strip()

    if not value.startswith("```"):
        return value

    lines = value.splitlines()

    if lines and lines[0].lstrip().startswith("```"):
        lines = lines[1:]

    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]

    return "\n".join(lines).strip()


def _make_unified_diff(
    original: str,
    updated: str,
    path: str,
) -> str:
    diff_lines = difflib.unified_diff(
        original.splitlines(keepends=True),
        updated.splitlines(keepends=True),
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        lineterm="\n",
    )

    return "".join(diff_lines)


def apply_approved_fixes(
    root: Path,
    fixes: list,
    approvals: dict,
):
    patches_to_apply = []
    seen_paths = set()

    for fix in fixes:
        fix_ids = _normalise_fix_ids(
            fix.get("fix_ids", [fix.get("id")])
        )

        if not fix_ids:
            raise ValueError(
                "A consolidated patch has no fix IDs."
            )

        if not all(
            approvals.get(fid) is True
            for fid in fix_ids
        ):
            raise ValueError(
                "Consolidated patch contains an unapproved fix: "
                + ", ".join(fix_ids)
            )

        for file_data in fix.get("files", []):
            path = file_data.get("path")

            if not path:
                raise ValueError(
                    "A patch contains a file without a path."
                )

            target = safe_target(root, path)

            if not target.is_file():
                raise ValueError(
                    f"Patch target does not exist: {path}"
                )

            normalized_path = str(
                target.resolve()
            ).casefold()

            if normalized_path in seen_paths:
                raise ValueError(
                    f"Duplicate consolidated patch target: {path}"
                )

            seen_paths.add(normalized_path)

            original = target.read_text(
                encoding="utf-8",
                errors="replace",
            )

            updated_content = file_data.get("updated_content")

            supplied_diff = _strip_markdown_fence(
                str(file_data.get("diff") or "")
            )

            if updated_content is not None:
                updated_content = str(updated_content)

                if updated_content == "":
                    raise ValueError(
                        f"Building Agent returned empty content for {path}."
                    )

                diff = _make_unified_diff(
                    original,
                    updated_content,
                    str(path),
                )

            else:
                diff = supplied_diff

            if not diff.strip():
                raise ValueError(
                    f"No usable changes returned for {path}."
                )

            diff_lines = diff.splitlines()

            if not (
                any(line.startswith("--- ") for line in diff_lines)
                and any(line.startswith("+++ ") for line in diff_lines)
                and any(line.startswith("@@ ") for line in diff_lines)
            ):
                raise ValueError(
                    f"Invalid unified diff for {path}."
                )

            patches_to_apply.append({
                "fix_id": fix_ids[0],
                "fix_ids": fix_ids,
                "path": str(path),
                "diff": diff,
            })

    if not patches_to_apply:
        return []

    combined_diff = "\n".join(
        item["diff"].rstrip("\n")
        for item in patches_to_apply
    ) + "\n"

    check = subprocess.run(
        [
            "git",
            "apply",
            "--check",
            "--whitespace=nowarn",
            "-",
        ],
        input=combined_diff,
        text=True,
        cwd=root,
        capture_output=True,
    )

    if check.returncode != 0:
        details = (
            check.stderr or check.stdout
        ).strip()

        raise ValueError(
            f"Git patch validation failed: {details}"
        )

    result = subprocess.run(
        [
            "git",
            "apply",
            "--whitespace=nowarn",
            "-",
        ],
        input=combined_diff,
        text=True,
        cwd=root,
        capture_output=True,
    )

    if result.returncode != 0:
        details = (
            result.stderr or result.stdout
        ).strip()

        raise ValueError(
            f"Could not apply patches: {details}"
        )

    return patches_to_apply


# ============================================================
# FINAL REPORT AGGREGATION
# ============================================================

def _severity_counts(findings):
    counts = {
        "critical": 0,
        "high": 0,
        "medium": 0,
        "low": 0,
    }

    for finding in findings:
        if not isinstance(finding, dict):
            continue

        severity = str(
            finding.get("severity", "")
        ).lower()

        if severity in counts:
            counts[severity] += 1

    return counts


def _build_final_report(report: dict):
    qa = report.get("qa") or {}
    building = report.get("building") or {}
    retest = report.get("retest") or {}
    security_data = report.get("security") or {}

    findings = qa.get("findings", [])
    fixes = report.get("fixes", [])

    if not isinstance(findings, list):
        findings = []

    if not isinstance(fixes, list):
        fixes = []

    approvals = report.get("approval_summary") or {}

    approved = approvals.get("approved", 0)
    rejected = approvals.get("rejected", 0)
    pending = approvals.get("pending", 0)

    manual_review = sum(
        1 for fix in fixes
        if fix.get("requires_manual_review") is True
        or fix.get("requires_investigation") is True
    )

    implemented_ids = set()

    for change in report.get("changes", []):
        if isinstance(change, dict):
            implemented_ids.update(
                _normalise_fix_ids(
                    change.get(
                        "fix_ids",
                        [change.get("fix_id")],
                    )
                )
            )

    blocked = building.get("blocked", [])

    if not isinstance(blocked, list):
        blocked = []

    verified = retest.get("verified_fixes", [])
    failed = retest.get("failed_fixes", [])
    unverified = retest.get("unverified_fixes", [])
    regressions = retest.get("regressions", [])

    if not isinstance(verified, list):
        verified = []

    if not isinstance(failed, list):
        failed = []

    if not isinstance(unverified, list):
        unverified = []

    if not isinstance(regressions, list):
        regressions = []

    tests = retest.get("tests", {})

    if not isinstance(tests, dict):
        tests = {}

    security = security_data.get("analysis", {})

    if not isinstance(security, dict):
        security = {}

    security_findings = security.get("findings", [])

    if not isinstance(security_findings, list):
        security_findings = []

    scanner_results = security_data.get(
        "scanner_results",
        {},
    )

    if not isinstance(scanner_results, dict):
        scanner_results = {}

    scanner_statuses = {
        "completed": 0,
        "failed": 0,
        "skipped": 0,
        "unavailable": 0,
    }

    for result in scanner_results.values():
        if not isinstance(result, dict):
            continue

        status_value = str(
            result.get("status", "unavailable")
        ).strip().lower()

        if status_value in scanner_statuses:
            scanner_statuses[status_value] += 1
        else:
            scanner_statuses["unavailable"] += 1

    normalized_scanner_results = {
        str(name).strip().lower(): result
        for name, result in scanner_results.items()
        if isinstance(result, dict)
    }

    all_scanners_present = REQUIRED_SECURITY_SCANNERS.issubset(
        normalized_scanner_results.keys()
    )

    all_scanners_completed = all(
        str(
            normalized_scanner_results[name].get("status", "")
        ).strip().upper() == "COMPLETED"
        for name in REQUIRED_SECURITY_SCANNERS
        if name in normalized_scanner_results
    )

    security_scanning_completed = (
        all_scanners_present and all_scanners_completed
    )

    severity = _severity_counts(findings)
    security_severity = _severity_counts(security_findings)

    test_status = str(
        tests.get("status", "NOT_RUN")
    ).upper()

    verified_ids = {
        finding_id
        for item in verified
        if isinstance(item, dict)
        for finding_id in _split_ids(item.get("finding_id"))
    }

    failed_ids = {
        finding_id
        for item in failed
        if isinstance(item, dict)
        for finding_id in _split_ids(item.get("finding_id"))
    }

    unverified_ids = {
        finding_id
        for item in unverified
        if isinstance(item, dict)
        for finding_id in _split_ids(item.get("finding_id"))
    }

    verified_count = len(verified_ids)
    failed_count = len(failed_ids)
    unverified_count = len(unverified_ids)

    total_findings = len(findings)

    approved_finding_ids = set(
        _split_ids(report.get("approved_finding_ids", []))
    )

    if not approved_finding_ids and approved > 0:
        for fix in fixes:
            if isinstance(fix, dict):
                approved_finding_ids.update(
                    _finding_ids(fix)
                )

    all_fixes_verified = (
        not approved_finding_ids
        or (
            approved_finding_ids.issubset(verified_ids)
            and not failed_ids.intersection(approved_finding_ids)
            and not unverified_ids.intersection(approved_finding_ids)
        )
    )

    tests_passed = test_status == "PASSED"

    critical_unresolved = (
        severity["critical"] > 0
        or security_severity["critical"] > 0
    )

    has_unresolved_work = (
        failed_count > 0
        or unverified_count > 0
        or len(regressions) > 0
        or pending > 0
        or manual_review > 0
        or bool(blocked)
    )

    if (
        total_findings == 0
        and tests_passed
        and security_scanning_completed
        and not security_findings
    ):
        status = "SUCCESS"

    elif (
        all_fixes_verified
        and tests_passed
        and security_scanning_completed
        and not critical_unresolved
        and not has_unresolved_work
    ):
        status = "SUCCESS"

    elif not report.get("qa"):
        status = "FAILED"

    else:
        status = "PARTIAL_SUCCESS"

    verification_by_id = {}

    for category, entries in (
        ("VERIFIED", verified),
        ("FAILED", failed),
        ("UNVERIFIED", unverified),
    ):
        for item in entries:
            if not isinstance(item, dict):
                continue

            for finding_id in _split_ids(item.get("finding_id")):
                verification_by_id[finding_id] = {
                    "status": category,
                    "reason": (
                        item.get("reason")
                        or item.get("evidence")
                        or item.get("test_result")
                        or "No additional explanation supplied."
                    ),
                }

    unresolved = []
    seen_findings = set()

    for finding in findings:
        if not isinstance(finding, dict):
            continue

        finding_id = str(
            finding.get("id", "")
        ).strip()

        if not finding_id or finding_id in seen_findings:
            continue

        seen_findings.add(finding_id)

        verification = verification_by_id.get(finding_id)

        if verification and verification["status"] == "VERIFIED":
            continue

        if verification:
            reason = verification["reason"]
        else:
            reason = (
                "This finding was not verified as resolved. "
                "It may not have been approved for repair."
            )

        unresolved.append({
            "id": finding_id,
            "title": finding.get("title"),
            "severity": finding.get("severity"),
            "file": finding.get("file"),
            "verification_status": (
                verification["status"]
                if verification
                else "NOT_VERIFIED"
            ),
            "reason": reason,
        })

    recommendations = []

    if not tests_passed:
        recommendations.append(
            "Run a valid test suite and execute relevant regression tests."
        )

    if not security_scanning_completed:
        missing_scanners = (
            REQUIRED_SECURITY_SCANNERS
            - normalized_scanner_results.keys()
        )

        incomplete_scanners = [
            name
            for name in REQUIRED_SECURITY_SCANNERS
            if name in normalized_scanner_results
            and str(
                normalized_scanner_results[name].get("status", "")
            ).strip().upper() != "COMPLETED"
        ]

        details = []

        if missing_scanners:
            details.append(
                "missing: " + ", ".join(sorted(missing_scanners))
            )

        if incomplete_scanners:
            details.append(
                "not completed: "
                + ", ".join(sorted(incomplete_scanners))
            )

        recommendations.append(
            "Complete all required security scans"
            + (
                " (" + "; ".join(details) + ")."
                if details
                else "."
            )
        )

    if failed_count or unverified_count:
        recommendations.append(
            "Investigate failed and unverified findings before treating them as resolved."
        )

    if regressions:
        recommendations.append(
            "Resolve the regressions detected during retesting."
        )

    if manual_review:
        recommendations.append(
            "Review fixes flagged for manual investigation."
        )

    if pending:
        recommendations.append(
            "Resolve pending approval decisions."
        )

    if blocked:
        recommendations.append(
            "Review the fixes blocked by the Building Agent."
        )

    if security_findings:
        recommendations.append(
            "Review the security findings and address confirmed vulnerabilities."
        )

    if not recommendations:
        recommendations.append(
            "Review the final report and retain the test and security evidence."
        )

    modified_files = sorted({
        change.get("path")
        for change in report.get("changes", [])
        if isinstance(change, dict) and change.get("path")
    })

    return {
        "status": status,
        "summary": (
            f"QA workflow finished with status {status}. "
            f"Analyzed {total_findings} finding(s), "
            f"approved {approved} fix(es), "
            f"verified {verified_count} finding(s), "
            f"and identified {len(security_findings)} security finding(s)."
        ),
        "qa_summary": {
            "total_findings": total_findings,
            **severity,
        },
        "approval_summary": {
            "approved": approved,
            "rejected": rejected,
            "pending": pending,
            "manual_review": manual_review,
        },
        "building_summary": {
            "implemented": len(implemented_ids),
            "partially_implemented": 0,
            "blocked": len(blocked),
            "not_implemented": max(
                0,
                approved - len(implemented_ids) - len({
                    item["fix_id"]
                    for item in blocked
                    if isinstance(item, dict)
                }),
            ),
            "modified_files": modified_files,
            "notes": building.get("notes", []),
        },
        "retesting_summary": {
            "verified": verified_count,
            "failed": failed_count,
            "unverified": unverified_count,
            "regressions": regressions,
            "test_results": tests,
        },
        "security_summary": {
            "confirmed_findings": len(security_findings),
            **security_severity,
            "scanners_completed": scanner_statuses["completed"],
            "scanners_failed": scanner_statuses["failed"],
            "scanners_skipped": scanner_statuses["skipped"],
            "scanners_unavailable": scanner_statuses["unavailable"],
            "all_required_scanners_completed": security_scanning_completed,
            "required_scanners": sorted(REQUIRED_SECURITY_SCANNERS),
            "limitations": security.get("limitations", []),
        },
        "unresolved_issues": unresolved,
        "recommendations": recommendations,
    }


# ============================================================
# INITIAL WORKFLOW
# ============================================================

async def execute_workflow(
    workflow_id: str,
    repository_url: str,
):
    root = (
        Path(os.getenv("WORKSPACE_ROOT", "./workspaces")).resolve()
        / workflow_id
    )

    current_stage = "repository"

    try:
        await emit(
            workflow_id,
            "repository",
            "Cloning repository into isolated workspace",
        )

        await asyncio.to_thread(
            clone_repository,
            repository_url,
            root,
        )

        current_stage = "inventory"
        inventory = _inventory(root)

        await emit(
            workflow_id,
            "repository",
            "Repository cloned; source inventory collected",
            payload={
                "file_count": len(inventory),
                "inventory_characters": sum(
                    len(item["content"])
                    for item in inventory
                ),
            },
        )

        current_stage = "pytest"

        baseline_scan = await asyncio.to_thread(
            scan,
            root,
            ["pytest"],
        )

        baseline_tests = _normalise_test_results(
            baseline_scan
        )

        current_stage = "qa_analysis"

        qa = await _agent(
            workflow_id,
            QAAnalysisAgent(),
            {
                "repository": repository_url,
                "files": inventory,
                "test_results": _compact_scan_results(
                    baseline_scan
                ),
            },
        )

        findings = qa.get("findings", [])

        if not isinstance(findings, list):
            findings = []

        report = {
            "qa": qa,
            "baseline_tests": baseline_tests,
            "fix_planning": {},
            "fixes": [],
            "approved_finding_ids": [],
            "approval_summary": {
                "approved": 0,
                "rejected": 0,
                "pending": 0,
                "manual_review": 0,
            },
            "building": {},
            "security": {},
            "retest": None,
            "changes": [],
            "inventory": inventory,
        }

        if findings:
            current_stage = "fix_planning"

            planning = await _agent(
                workflow_id,
                FixPlanningAgent(),
                {
                    "findings": findings,
                    "files": inventory,
                },
            )

            fixes = _normalise_fix_plans(
                planning,
                findings,
            )

            report["fix_planning"] = planning
            report["fixes"] = fixes

            report["approval_summary"]["manual_review"] = sum(
                1
                for fix in fixes
                if fix.get("requires_manual_review") is True
                or fix.get("requires_investigation") is True
            )

            if fixes:
                async with AsyncSessionLocal() as s:
                    wf = await s.get(Workflow, workflow_id)

                    if not wf:
                        raise ValueError("Workflow not found")

                    wf.status = "awaiting_approval"
                    wf.current_stage = "approval"
                    wf.report = report

                    await s.commit()

                await emit(
                    workflow_id,
                    "approval",
                    f"{len(fixes)} proposed fix(es) are awaiting human approval",
                    payload={"fixes": fixes},
                )

                return

            await emit(
                workflow_id,
                "fix_planning",
                "The planner returned no actionable fixes; approval skipped",
                "warning",
            )

        else:
            await emit(
                workflow_id,
                "building",
                "No confirmed findings; repair stage skipped",
            )

        current_stage = "finalization"

        await _finish(
            workflow_id,
            root,
            report,
            repository_url,
        )

    except Exception as e:
        error_traceback = traceback.format_exc()

        print(
            f"\nWORKFLOW ERROR [{current_stage}]\n"
            f"{error_traceback}"
        )

        async with AsyncSessionLocal() as s:
            wf = await s.get(Workflow, workflow_id)

            if wf:
                wf.status = "failed"
                wf.report = {
                    "error": str(e),
                    "failed_stage": current_stage,
                    "traceback": error_traceback,
                }

                await s.commit()

        await emit(
            workflow_id,
            "workflow",
            f"Workflow failed during {current_stage}: {e}",
            "error",
        )


# ============================================================
# APPROVAL AND REPAIR WORKFLOW
# ============================================================

async def resume_workflow(workflow_id: str):
    async with AsyncSessionLocal() as s:
        wf = await s.get(Workflow, workflow_id)

        if not wf:
            raise ValueError("Workflow not found")

        report = wf.report or {}
        repository_url = wf.repository_url

        approvals = (
            await s.scalars(
                select(Approval).where(
                    Approval.workflow_id == workflow_id
                )
            )
        ).all()

    root = (
        Path(os.getenv("WORKSPACE_ROOT", "./workspaces")).resolve()
        / workflow_id
    )

    decisions = {
        str(approval.fix_id): approval.approved
        for approval in approvals
    }

    all_fixes = report.get("fixes", [])

    approved_fixes = [
        fix
        for fix in all_fixes
        if decisions.get(str(fix.get("id"))) is True
    ]

    rejected_fixes = [
        fix
        for fix in all_fixes
        if decisions.get(str(fix.get("id"))) is False
    ]

    pending_fixes = [
        fix
        for fix in all_fixes
        if str(fix.get("id")) not in decisions
    ]

    approved_finding_ids = set()

    for fix in approved_fixes:
        approved_finding_ids.update(
            _finding_ids(fix)
        )

    report["approved_finding_ids"] = sorted(
        approved_finding_ids
    )

    report["approval_summary"] = {
        "approved": len(approved_fixes),
        "rejected": len(rejected_fixes),
        "pending": len(pending_fixes),
        "manual_review": sum(
            1
            for fix in all_fixes
            if fix.get("requires_manual_review") is True
            or fix.get("requires_investigation") is True
        ),
    }

    current_stage = "building"

    try:
        changes = []
        blocked_fixes = []
        executable_fixes = []

        if approved_fixes:
            await emit(
                workflow_id,
                "building",
                f"Building patches for {len(approved_fixes)} approved fix(es)",
            )

            findings = report.get(
                "qa",
                {},
            ).get("findings", [])

            if not isinstance(findings, list):
                findings = []

            file_context = _build_file_context(
                root,
                approved_fixes,
                findings,
            )

            original_sources = _snapshot_files(
                root,
                file_context,
            )

            approved_findings = [
                finding
                for finding in findings
                if str(finding.get("id", ""))
                in approved_finding_ids
            ]

            build_output = await _agent(
                workflow_id,
                BuildingAgent(),
                {
                    "approved_fix_ids": [
                        str(fix["id"])
                        for fix in approved_fixes
                    ],
                    "approved_fixes": approved_fixes,
                    "fixes": approved_fixes,
                    "findings": approved_findings,
                    "files": file_context,
                },
            )

            executable_fixes = _normalise_build_patches(
                build_output,
                approved_fixes,
            )

            blocked_fixes = _normalise_build_blocked(
                build_output,
                approved_fixes,
            )

            generated_ids = {
                fix_id
                for fix in executable_fixes
                for fix_id in fix["fix_ids"]
            }

            blocked_ids = {
                item["fix_id"]
                for item in blocked_fixes
            }

            overlap = generated_ids.intersection(blocked_ids)

            if overlap:
                raise ValueError(
                    "Building Agent both implemented and blocked fix(es): "
                    + ", ".join(sorted(overlap))
                )

            approved_ids = {
                str(fix["id"])
                for fix in approved_fixes
            }

            accounted_ids = generated_ids | blocked_ids

            missing = approved_ids - accounted_ids
            unexpected = accounted_ids - approved_ids

            if missing:
                raise ValueError(
                    "Building Agent did not implement or block approved "
                    "fix(es): "
                    + ", ".join(sorted(missing))
                )

            if unexpected:
                raise ValueError(
                    "Building Agent returned unexpected fix IDs: "
                    + ", ".join(sorted(unexpected))
                )

            report["building"] = dict(build_output)
            report["building"]["blocked"] = blocked_fixes

            if executable_fixes:
                _capture_missing_original_files(
                    root,
                    executable_fixes,
                    original_sources,
                )

                await emit(
                    workflow_id,
                    "building",
                    "Building Agent generated consolidated changes; validating Git patches",
                )

                current_stage = "apply_patches"

                changes = await asyncio.to_thread(
                    apply_approved_fixes,
                    root,
                    executable_fixes,
                    decisions,
                )

                if not changes:
                    raise ValueError(
                        "No approved patches were applied."
                    )

                async with AsyncSessionLocal() as s:
                    for change in changes:
                        for fix_id in change["fix_ids"]:
                            s.add(
                                CodeChange(
                                    workflow_id=workflow_id,
                                    fix_id=fix_id,
                                    file_path=change["path"],
                                    diff=change["diff"],
                                    applied=True,
                                )
                            )

                    await s.commit()

                report["changes"] = changes

                await emit(
                    workflow_id,
                    "building",
                    (
                        f"Applied {len(changes)} consolidated file change(s) "
                        f"covering {len(generated_ids)} approved fix(es)"
                    ),
                )

            if blocked_fixes:
                await emit(
                    workflow_id,
                    "building",
                    (
                        f"Building Agent blocked "
                        f"{len(blocked_ids)} approved fix(es)"
                    ),
                    "warning",
                )

            # ----------------------------------------------------
            # RETESTING
            # ----------------------------------------------------

            current_stage = "retesting"

            if changes:
                post_change_scan = await asyncio.to_thread(
                    scan,
                    root,
                    ["pytest"],
                )

                post_change_tests = _normalise_test_results(
                    post_change_scan
                )

                modified_paths = [
                    change["path"]
                    for change in changes
                ]

                modified_sources = _read_modified_files(
                    root,
                    modified_paths,
                )

                source_comparisons = []

                for modified in modified_sources:
                    path = _normalise_path(modified["path"])

                    source_comparisons.append({
                        "path": path,
                        "original_content": original_sources.get(path),
                        "modified_content": modified["content"],
                    })

                implemented_fix_ids = generated_ids

                retestable_fixes = [
                    fix
                    for fix in approved_fixes
                    if str(fix["id"]) in implemented_fix_ids
                ]

                retestable_finding_ids = {
                    finding_id
                    for fix in retestable_fixes
                    for finding_id in _finding_ids(fix)
                }

                retestable_findings = [
                    finding
                    for finding in approved_findings
                    if str(finding.get("id", ""))
                    in retestable_finding_ids
                ]

                retest_test_results = post_change_tests
                required_test_results = None
                generated_test_payload = []
                generated_test_details = []
                generation_notes = []

                if _should_generate_regression_tests(
                    report.get("baseline_tests", {}),
                    post_change_tests,
                    retestable_fixes,
                ):
                    try:
                        (
                            generated_test_payload,
                            generated_test_details,
                            required_test_results,
                            retest_test_results,
                            generation_notes,
                        ) = await _generate_and_run_regression_tests(
                            workflow_id,
                            root,
                            retestable_fixes,
                            retestable_findings,
                            source_comparisons,
                            modified_sources,
                            post_change_tests,
                        )
                    except Exception as generation_error:
                        generation_notes = [
                            "Regression test generation or execution failed: "
                            f"{generation_error}"
                        ]
                        required_test_results = {
                            finding_id: None
                            for finding_id in retestable_finding_ids
                        }
                        generated_test_details = [
                            {
                                "finding_id": finding_id,
                                "status": "NOT_RUN",
                                "errors": generation_notes,
                            }
                            for finding_id in sorted(
                                retestable_finding_ids
                            )
                        ]
                        retest_test_results = (
                            _aggregate_generated_test_results(
                                post_change_tests,
                                sorted(retestable_finding_ids),
                                required_test_results,
                                generated_test_details,
                                generation_notes,
                            )
                        )

                try:
                    retest_output = await _agent(
                        workflow_id,
                        RetestingAgent(),
                        {
                            "baseline": report.get("qa", {}),
                            "baseline_test_results": report.get(
                                "baseline_tests",
                                {},
                            ),
                            "post_change_tests": retest_test_results,
                            "initial_post_change_tests": post_change_tests,
                            "generated_regression_tests": (
                                generated_test_payload
                            ),
                            "generated_regression_test_runs": (
                                generated_test_details
                            ),
                            "approved_fixes": retestable_fixes,
                            "approved_findings": retestable_findings,
                            "original_findings": findings,
                            "approved_finding_ids": sorted(
                                retestable_finding_ids
                            ),
                            "changes": changes,
                            "source_comparisons": source_comparisons,
                            "modified_files": modified_sources,
                        },
                    )

                    retest = _validate_retest_accountability(
                        retest_output,
                        retestable_fixes,
                        retest_test_results,
                        required_test_results,
                    )
                    retest["generated_regression_tests"] = (
                        generated_test_details
                    )

                    if generation_notes:
                        retest["notes"].extend(generation_notes)

                except Exception as retest_error:
                    retest = _fallback_retest(
                        retestable_fixes,
                        retest_test_results,
                        f"Retesting Agent error: {str(retest_error)}",
                    )
                    retest["generated_regression_tests"] = (
                        generated_test_details
                    )

                    await emit(
                        workflow_id,
                        "retesting",
                        "Retesting failed; implemented fixes remain unverified",
                        "warning",
                    )

            else:
                post_change_tests = report.get(
                    "baseline_tests",
                    {},
                )

                retest = {
                    "summary": (
                        "No patches were applied. Approved fixes remain "
                        "unverified."
                    ),
                    "tests": post_change_tests,
                    "verified_fixes": [],
                    "failed_fixes": [],
                    "unverified_fixes": [],
                    "regressions": [],
                    "notes": [
                        "No executable changes were returned by the Building Agent."
                    ],
                }

            retest = _append_blocked_retest_entries(
                retest,
                blocked_fixes,
                approved_fixes,
            )

            # Any approved finding that was neither implemented nor
            # explicitly blocked is an error and cannot be silently omitted.
            report["retest"] = retest

        else:
            report["retest"] = {
                "summary": (
                    "No fixes were approved. No repair verification "
                    "was performed."
                ),
                "tests": report.get(
                    "baseline_tests",
                    {},
                ),
                "verified_fixes": [],
                "failed_fixes": [],
                "unverified_fixes": [],
                "regressions": [],
                "notes": [
                    "No approved fixes were available for retesting."
                ],
            }

            report["building"] = {
                "summary": "No fixes were approved.",
                "patches": [],
                "blocked": [],
                "notes": [],
            }

            await emit(
                workflow_id,
                "building",
                "No fixes were approved; skipping patch generation",
            )

        current_stage = "finalization"

        await _finish(
            workflow_id,
            root,
            report,
            repository_url,
        )

    except Exception as e:
        error_traceback = traceback.format_exc()

        print(
            f"\nREPAIR WORKFLOW ERROR [{current_stage}]\n"
            f"{error_traceback}"
        )

        async with AsyncSessionLocal() as s:
            wf = await s.get(Workflow, workflow_id)

            if wf:
                wf.status = "failed"
                wf.report = {
                    **report,
                    "error": str(e),
                    "failed_stage": current_stage,
                    "traceback": error_traceback,
                }

                await s.commit()

        await emit(
            workflow_id,
            "workflow",
            f"Repair workflow failed during {current_stage}: {e}",
            "error",
        )


# ============================================================
# FINALIZATION
# ============================================================

async def _finish(
    workflow_id: str,
    root: Path,
    report: dict,
    repository_url: str,
):
    await emit(
        workflow_id,
        "security",
        "Running security scanners",
    )

    scanner_results = await asyncio.to_thread(
        scan,
        root,
        sorted(REQUIRED_SECURITY_SCANNERS),
    )

    security = await _agent(
        workflow_id,
        SecurityAgent(),
        {
            "scanner_results": scanner_results,
        },
    )

    report["security"] = {
        "scanner_results": scanner_results,
        "analysis": security,
    }

    report["repository"] = repository_url
    report.pop("inventory", None)

    report["final_report"] = _build_final_report(report)

    async with AsyncSessionLocal() as s:
        wf = await s.get(Workflow, workflow_id)

        if not wf:
            raise ValueError("Workflow not found")

        wf.status = "completed"
        wf.current_stage = "final_report"
        wf.report = report

        await s.commit()

    await emit(
        workflow_id,
        "final_report",
        "Final QA report generated",
        payload={
            "final_report": report["final_report"]
        },
    )
