
import json
import os
import shutil
import sqlite3
import tempfile
import threading

from pathlib import Path
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import interrupt, Command

from config import CHECKPOINT_PATH, MAX_FIX_ATTEMPTS
from database import add_event, update_workflow
from repository import download_repository

from agents import (
    qa_agent,
    fix_agent,
    build_agent,
    test_agent,
    retest_agent,
    security_agent,
)


# ============================================================
# CONFIGURATION
# ============================================================

GRAPH_LOCK = threading.RLock()

MAX_ATTEMPTS = max(1, int(MAX_FIX_ATTEMPTS))

LOCAL_WORKSPACE_ROOT = (
    Path(tempfile.gettempdir()) / "nexus_qa_workspaces"
)

LOCAL_COPY_IGNORE = shutil.ignore_patterns(
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    ".mypy_cache",
    ".ruff_cache",
)


# ============================================================
# WORKFLOW STATE
# ============================================================

class State(TypedDict, total=False):
    workflow_id: str

    repository_url: str
    source_type: str
    branch: str

    workspace: str
    resolved_branch: str

    qa: dict
    fix_proposal: dict
    test_proposal: dict
    build: dict
    retest: dict
    security: dict
    report: dict

    fix_attempts: int

    status: str
    approval_note: str

    fix_approval: dict
    test_approval: dict

    error: str


# ============================================================
# EVENT LOGGING
# ============================================================

def record_event(
    workflow_id,
    event_type,
    message,
    detail=None,
):
    payload = {
        "message": str(message),
        "detail": detail or {},
    }

    try:
        add_event(
            workflow_id,
            event_type,
            json.dumps(payload, default=str),
        )
    except Exception as exc:
        print(
            f"NEXUS event logging failed: {exc}"
        )


# ============================================================
# AGENT EXECUTION
# ============================================================

def run_agent(
    workflow_id,
    agent_name,
    function,
    *args,
):
    record_event(
        workflow_id,
        "agent_started",
        f"{agent_name} started",
    )

    try:
        result = function(*args)

        if not isinstance(result, dict):
            raise TypeError(
                f"{agent_name} must return a dictionary."
            )

        record_event(
            workflow_id,
            "agent_completed",
            f"{agent_name} completed",
            result,
        )

        return result

    except Exception as exc:
        record_event(
            workflow_id,
            "agent_failed",
            f"{agent_name} failed",
            {"error": str(exc)},
        )
        raise


# ============================================================
# REPOSITORY DOWNLOAD / LOCAL INTAKE
# ============================================================

def node_download(state: State):
    wid = state["workflow_id"]

    source_type = state.get(
        "source_type",
        "github",
    )

    repository_ref = state["repository_url"]

    if source_type == "local":

        source = Path(
            repository_ref
        ).expanduser().resolve(strict=True)

        if not source.is_dir():
            raise NotADirectoryError(
                str(source)
            )

        LOCAL_WORKSPACE_ROOT.mkdir(
            parents=True,
            exist_ok=True,
        )

        workspace = (
            LOCAL_WORKSPACE_ROOT / wid
        )

        if workspace.exists():
            shutil.rmtree(workspace)

        # Work on a copy, not the user's original folder.
        shutil.copytree(
            source,
            workspace,
            ignore=LOCAL_COPY_IGNORE,
        )

        resolved_branch = "local-copy"

    elif source_type == "github":

        result = download_repository(
            repository_ref,
            wid,
            state.get("branch"),
        )

        if not isinstance(result, (tuple, list)) or len(result) != 2:
            raise RuntimeError(
                "download_repository() must return "
                "(workspace_path, resolved_branch)."
            )

        workspace, resolved_branch = result

        workspace = Path(workspace).resolve()

        if not workspace.is_dir():
            raise NotADirectoryError(
                f"Downloaded workspace not found: {workspace}"
            )

    else:
        raise ValueError(
            f"Unsupported repository source: {source_type}"
        )

    record_event(
        wid,
        "repository_ready",
        "Repository workspace prepared",
        {
            "source_type": source_type,
            "workspace": str(workspace),
            "resolved_branch": str(resolved_branch),
        },
    )

    return {
        "workspace": str(workspace),
        "resolved_branch": str(resolved_branch),
        "status": "repository_ready",
    }


# ============================================================
# QA AGENT
# ============================================================

def node_qa(state: State):

    result = run_agent(
        state["workflow_id"],
        "QA Agent",
        qa_agent.run,
        state["workspace"],
    )

    return {
        "qa": result,
        "status": "qa_completed",
    }


# ============================================================
# FIX AGENT
# ============================================================

def node_fix(state: State):

    result = run_agent(
        state["workflow_id"],
        "Fix Agent",
        fix_agent.run,
        state["workspace"],
        state.get("qa", {}),
        state.get("retest", {}),
    )

    changes = result.get("changes", [])

    if not isinstance(changes, list):
        raise TypeError(
            "Fix Agent changes must be a list."
        )

    return {
        "fix_proposal": result,
        "status": (
            "awaiting_fix_approval"
            if changes
            else "no_fix_required"
        ),
    }


# ============================================================
# FIX APPROVAL
# ============================================================

def node_approve_fix(state: State):

    decision = interrupt({
        "type": "fix_approval",
        "workflow_id": state["workflow_id"],
        "message": "Review proposed source-code changes.",
        "proposal": state.get("fix_proposal", {}),
    })

    if not isinstance(decision, dict):
        decision = {
            "approved": bool(decision),
            "comment": "",
        }

    approved = bool(
        decision.get("approved", False)
    )

    return {
        "fix_approval": decision,
        "approval_note": decision.get("comment", ""),
        "status": (
            "fix_approved"
            if approved
            else "fix_rejected"
        ),
    }


# ============================================================
# SAFE FILE PATH VALIDATION
# ============================================================

def validate_workspace_path(
    workspace,
    relative_path,
):
    if (
        not isinstance(relative_path, str)
        or not relative_path.strip()
    ):
        raise ValueError(
            "Invalid file path."
        )

    root = Path(workspace).resolve()

    target = (
        root / relative_path
    ).resolve()

    try:
        target.relative_to(root)

    except ValueError:
        raise ValueError(
            "File path escapes repository workspace."
        )

    return target


# ============================================================
# ATOMIC FILE WRITING
# ============================================================

def write_file_atomically(
    target,
    content,
):
    target.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    fd, temp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=".nexus_",
        suffix=".tmp",
    )

    try:
        with os.fdopen(
            fd,
            "w",
            encoding="utf-8",
            newline="",
        ) as file:
            file.write(content)

        os.replace(
            temp_name,
            target,
        )

    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass

        raise


# ============================================================
# APPLY APPROVED FIXES
# ============================================================

def node_apply_fix(state: State):

    wid = state["workflow_id"]

    if state.get("status") != "fix_approved":
        raise RuntimeError(
            "Fix approval is required."
        )

    attempts = int(
        state.get("fix_attempts", 0)
    )

    if attempts >= MAX_ATTEMPTS:
        raise RuntimeError(
            "Maximum fix attempts reached."
        )

    changes = state.get(
        "fix_proposal", {}
    ).get("changes", [])

    if not isinstance(changes, list):
        raise TypeError(
            "Invalid fix proposal."
        )

    if len(changes) > 20:
        raise ValueError(
            "Too many proposed file changes."
        )

    validated = []
    seen = set()

    for change in changes:

        if not isinstance(change, dict):
            raise ValueError(
                "Invalid file change entry."
            )

        path = change.get("path")
        content = change.get("full_content")

        if not isinstance(content, str):
            raise ValueError(
                "Invalid proposed file content."
            )

        if len(content) > 500_000:
            raise ValueError(
                "Proposed file is too large."
            )

        target = validate_workspace_path(
            state["workspace"],
            path,
        )

        key = str(target).casefold()

        if key in seen:
            raise ValueError(
                f"Duplicate file change: {path}"
            )

        seen.add(key)

        if not target.exists() or not target.is_file():
            raise ValueError(
                f"Target file does not exist: {path}"
            )

        validated.append(
            (target, content)
        )

    # Save originals so a failed multi-file write can be rolled back.
    backups = {
        target: target.read_bytes()
        for target, _ in validated
    }

    try:
        for target, content in validated:
            write_file_atomically(
                target,
                content,
            )

    except Exception:
        for target, original in backups.items():
            try:
                target.write_bytes(original)
            except OSError as rollback_error:
                record_event(
                    wid,
                    "rollback_failed",
                    str(rollback_error),
                    {"file": str(target)},
                )

        raise

    attempts += 1

    record_event(
        wid,
        "fixes_applied",
        "Approved fixes applied",
        {
            "files_changed": len(validated),
            "attempt": attempts,
        },
    )

    return {
        "fix_attempts": attempts,
        "status": "fixes_applied",
    }


# ============================================================
# BUILD AGENT
# ============================================================

def node_build(state: State):

    result = run_agent(
        state["workflow_id"],
        "Build Agent",
        build_agent.run,
        state["workspace"],
    )

    # Do not claim execution happened unless the agent reports it.
    result.setdefault(
        "execution_performed",
        False,
    )

    result.setdefault(
        "execution_status",
        "not_verified",
    )

    record_event(
        state["workflow_id"],
        "build_result",
        "Build result recorded",
        result,
    )

    return {
        "build": result,
        "status": "build_completed",
    }


# ============================================================
# TEST GENERATION AGENT
# ============================================================

def node_tests(state: State):

    result = run_agent(
        state["workflow_id"],
        "Test Generation Agent",
        test_agent.run,
        state["workspace"],
        state.get("qa", {}),
    )

    tests = result.get("tests", [])

    if not isinstance(tests, list):
        raise TypeError(
            "Generated tests must be a list."
        )

    return {
        "test_proposal": result,
        "status": (
            "awaiting_test_approval"
            if tests
            else "no_tests_proposed"
        ),
    }


# ============================================================
# TEST APPROVAL
# ============================================================

def node_approve_tests(state: State):

    decision = interrupt({
        "type": "test_approval",
        "workflow_id": state["workflow_id"],
        "message": "Review generated test files.",
        "proposal": state.get("test_proposal", {}),
    })

    if not isinstance(decision, dict):
        decision = {
            "approved": bool(decision),
            "comment": "",
        }

    approved = bool(
        decision.get("approved", False)
    )

    return {
        "test_approval": decision,
        "status": (
            "tests_approved"
            if approved
            else "tests_rejected"
        ),
    }


# ============================================================
# WRITE APPROVED TESTS
# ============================================================

def node_write_tests(state: State):

    wid = state["workflow_id"]

    if state.get("status") != "tests_approved":
        raise RuntimeError(
            "Test approval is required."
        )

    tests = state.get(
        "test_proposal", {}
    ).get("tests", [])

    if not isinstance(tests, list):
        raise TypeError(
            "Generated tests must be a list."
        )

    if len(tests) > 30:
        raise ValueError(
            "Too many generated test files."
        )

    validated = []
    seen = set()

    for test in tests:

        if not isinstance(test, dict):
            raise ValueError(
                "Invalid generated test entry."
            )

        path = test.get("path")
        content = test.get("content")

        if not isinstance(path, str):
            raise ValueError(
                "Invalid test path."
            )

        normalized_path = path.replace("\\", "/")

        if not normalized_path.startswith("tests/"):
            raise ValueError(
                "Generated tests must be inside tests/."
            )

        if not isinstance(content, str):
            raise ValueError(
                "Invalid test content."
            )

        if len(content) > 200_000:
            raise ValueError(
                "Generated test file is too large."
            )

        target = validate_workspace_path(
            state["workspace"],
            normalized_path,
        )

        key = str(target).casefold()

        if key in seen:
            raise ValueError(
                f"Duplicate test file: {path}"
            )

        seen.add(key)

        if target.exists():
            raise ValueError(
                f"Test file already exists: {path}"
            )

        validated.append(
            (target, content)
        )

    created = []

    try:
        for target, content in validated:
            write_file_atomically(
                target,
                content,
            )
            created.append(target)

    except Exception:
        for target in created:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass

        raise

    record_event(
        wid,
        "tests_written",
        "Approved test files created",
        {"count": len(created)},
    )

    return {
        "status": "tests_written",
    }


# ============================================================
# RETESTING AGENT
# ============================================================

def node_retest(state: State):

    result = run_agent(
        state["workflow_id"],
        "Retesting Agent",
        retest_agent.run,
        state["workspace"],
        state.get("qa", {}),
        state.get("build", {}),
    )

    result.setdefault(
        "execution_performed",
        False,
    )

    result.setdefault(
        "execution_status",
        "not_verified",
    )

    record_event(
        state["workflow_id"],
        "retest_result",
        "Retest result recorded",
        result,
    )

    return {
        "retest": result,
        "status": "retest_completed",
    }


# ============================================================
# DETECT RETEST FAILURES
# ============================================================

def has_retest_failures(result):

    if not isinstance(result, dict):
        return False

    if result.get("success") is False:
        return True

    if result.get("passed") is False:
        return True

    if result.get("failed") is True:
        return True

    status = str(
        result.get("status", "")
    ).lower()

    if status in {
        "failed",
        "failure",
        "failing",
        "tests_failed",
    }:
        return True

    for key in (
        "failures",
        "failed_tests",
        "errors",
    ):
        value = result.get(key)

        if isinstance(value, list) and value:
            return True

        if isinstance(value, int) and value > 0:
            return True

    failed_count = result.get(
        "failed_count",
        result.get("failures_count", 0),
    )

    if isinstance(failed_count, (int, float)):
        if failed_count > 0:
            return True

    return False


# ============================================================
# SECURITY AGENT
# ============================================================

def node_security(state: State):

    result = run_agent(
        state["workflow_id"],
        "Security Agent",
        security_agent.run,
        state["workspace"],
    )

    return {
        "security": result,
        "status": "security_completed",
    }


# ============================================================
# FINAL REPORT
# ============================================================

def node_report(state: State):

    qa = state.get("qa", {})
    security = state.get("security", {})
    build = state.get("build", {})
    retest = state.get("retest", {})

    findings = qa.get("findings", [])

    if not isinstance(findings, list):
        findings = []

    criticals = [
        item
        for item in findings
        if isinstance(item, dict)
        and str(
            item.get("severity", "")
        ).lower() == "critical"
    ]

    unresolved_failures = has_retest_failures(
        retest
    )

    report = {
        "workflow_id": state["workflow_id"],
        "status": "completed",
        "source_type": state.get(
            "source_type",
            "github",
        ),
        "qa_findings": findings,
        "critical_findings": criticals,
        "fix_attempts": state.get(
            "fix_attempts",
            0,
        ),
        "unresolved_retest_failures": unresolved_failures,
        "build": build,
        "retest": retest,
        "security": security,
        "execution_performed": {
            "build": build.get(
                "execution_performed",
                False,
            ),
            "retest": retest.get(
                "execution_performed",
                False,
            ),
        },
    }

    record_event(
        state["workflow_id"],
        "report_created",
        "Final workflow report created",
        report,
    )

    return {
        "report": report,
        "status": "completed",
    }


# ============================================================
# ROUTING
# ============================================================

def route_after_fix_proposal(state: State):

    changes = state.get(
        "fix_proposal", {}
    ).get("changes", [])

    if changes:
        return "approve_fix"

    # No repair proposal during a repair cycle.
    if state.get("retest"):
        return "security"

    return "build"


def route_after_fix_approval(state: State):

    if state.get("status") == "fix_approved":
        return "apply_fix"

    # Rejected initial fixes can still proceed to build.
    # Rejected repair proposals must not create an endless loop.
    if state.get("retest"):
        return "security"

    return "build"


def route_after_build(state: State):

    # After a repair, build and retest again.
    if state.get("retest"):
        return "retest"

    # Initial workflow continues to test generation.
    return "tests"


def route_after_tests(state: State):

    tests = state.get(
        "test_proposal", {}
    ).get("tests", [])

    if tests:
        return "approve_tests"

    return "retest"


def route_after_test_approval(state: State):

    if state.get("status") == "tests_approved":
        return "write_tests"

    return "retest"


def route_after_retest(state: State):

    result = state.get("retest", {})

    if not has_retest_failures(result):
        return "security"

    attempts = int(
        state.get("fix_attempts", 0)
    )

    if attempts >= MAX_ATTEMPTS:
        record_event(
            state["workflow_id"],
            "repair_limit_reached",
            "Maximum repair attempts reached",
            {
                "attempts": attempts,
                "maximum": MAX_ATTEMPTS,
            },
        )

        return "security"

    return "fix"


# ============================================================
# BUILD LANGGRAPH
# ============================================================

def build_graph(checkpointer):

    builder = StateGraph(State)

    nodes = {
        "download": node_download,
        "qa": node_qa,
        "fix": node_fix,
        "approve_fix": node_approve_fix,
        "apply_fix": node_apply_fix,
        "build": node_build,
        "tests": node_tests,
        "approve_tests": node_approve_tests,
        "write_tests": node_write_tests,
        "retest": node_retest,
        "security": node_security,
        "report": node_report,
    }

    for name, function in nodes.items():
        builder.add_node(
            name,
            function,
        )

    builder.add_edge(START, "download")
    builder.add_edge("download", "qa")
    builder.add_edge("qa", "fix")

    builder.add_conditional_edges(
        "fix",
        route_after_fix_proposal,
        {
            "approve_fix": "approve_fix",
            "build": "build",
            "security": "security",
        },
    )

    builder.add_conditional_edges(
        "approve_fix",
        route_after_fix_approval,
        {
            "apply_fix": "apply_fix",
            "build": "build",
            "security": "security",
        },
    )

    builder.add_edge(
        "apply_fix",
        "build",
    )

    builder.add_conditional_edges(
        "build",
        route_after_build,
        {
            "tests": "tests",
            "retest": "retest",
        },
    )

    builder.add_conditional_edges(
        "tests",
        route_after_tests,
        {
            "approve_tests": "approve_tests",
            "retest": "retest",
        },
    )

    builder.add_conditional_edges(
        "approve_tests",
        route_after_test_approval,
        {
            "write_tests": "write_tests",
            "retest": "retest",
        },
    )

    builder.add_edge(
        "write_tests",
        "retest",
    )

    builder.add_conditional_edges(
        "retest",
        route_after_retest,
        {
            "fix": "fix",
            "security": "security",
        },
    )

    builder.add_edge(
        "security",
        "report",
    )

    builder.add_edge(
        "report",
        END,
    )

    return builder.compile(
        checkpointer=checkpointer
    )


# ============================================================
# SQLITE CHECKPOINT STORAGE
# ============================================================

Path(CHECKPOINT_PATH).parent.mkdir(
    parents=True,
    exist_ok=True,
)

_CHECKPOINT_CONNECTION = sqlite3.connect(
    str(CHECKPOINT_PATH),
    check_same_thread=False,
    timeout=30,
)

_CHECKPOINT_CONNECTION.execute(
    "PRAGMA busy_timeout = 30000"
)

_CHECKPOINTER = SqliteSaver(
    _CHECKPOINT_CONNECTION
)

_CHECKPOINTER.setup()

_graph = build_graph(
    _CHECKPOINTER
)


# ============================================================
# GRAPH CONFIGURATION
# ============================================================

def _config(workflow_id):

    return {
        "configurable": {
            "thread_id": workflow_id,
        }
    }


# ============================================================
# WORKFLOW SNAPSHOT
# ============================================================

def workflow_snapshot(workflow_id):

    with GRAPH_LOCK:
        snapshot = _graph.get_state(
            _config(workflow_id)
        )

    return {
        "values": snapshot.values or {},
        "next": list(snapshot.next or []),
        "tasks": [
            str(task)
            for task in (
                snapshot.tasks or []
            )
        ],
    }


# ============================================================
# START WORKFLOW
# ============================================================

def start_workflow(
    workflow_id,
    repository_url,
    branch,
    source_type="github",
):

    initial_state = {
        "workflow_id": workflow_id,
        "repository_url": repository_url,
        "branch": branch,
        "source_type": source_type,
        "fix_attempts": 0,
        "status": "starting",
    }

    record_event(
        workflow_id,
        "workflow_started",
        "Workflow execution started",
        {
            "source_type": source_type,
            "repository": repository_url,
            "branch": branch,
        },
    )

    try:

        with GRAPH_LOCK:
            _graph.invoke(
                initial_state,
                config=_config(workflow_id),
            )

        snapshot = workflow_snapshot(
            workflow_id
        )

        values = snapshot["values"]

        status = (
            "awaiting_approval"
            if snapshot["next"]
            else values.get(
                "status",
                "completed",
            )
        )

        update_workflow(
            workflow_id,
            status,
            values,
        )

        record_event(
            workflow_id,
            "workflow_updated",
            f"Workflow status: {status}",
        )

    except Exception as exc:

        mark_failed(
            workflow_id,
            exc,
        )


# ============================================================
# RESUME WORKFLOW AFTER APPROVAL
# ============================================================

def resume_workflow(
    workflow_id,
    approved,
    comment="",
):

    try:

        with GRAPH_LOCK:
            _graph.invoke(
                Command(
                    resume={
                        "approved": approved,
                        "comment": comment,
                    }
                ),
                config=_config(workflow_id),
            )

        snapshot = workflow_snapshot(
            workflow_id
        )

        values = snapshot["values"]

        status = (
            "awaiting_approval"
            if snapshot["next"]
            else values.get(
                "status",
                "completed",
            )
        )

        update_workflow(
            workflow_id,
            status,
            values,
        )

        record_event(
            workflow_id,
            "workflow_resumed",
            f"Workflow status: {status}",
            {
                "approved": approved,
                "comment": comment,
            },
        )

    except Exception as exc:

        mark_failed(
            workflow_id,
            exc,
        )


# ============================================================
# FAILURE HANDLING
# ============================================================

def mark_failed(
    workflow_id,
    error,
):

    message = str(error)

    record_event(
        workflow_id,
        "workflow_failed",
        message,
        {"error": message},
    )

    try:
        update_workflow(
            workflow_id,
            "failed",
            {
                "error": message,
            },
        )

    except Exception as db_error:
        print(
            f"Could not update failed workflow: {db_error}"
        )
