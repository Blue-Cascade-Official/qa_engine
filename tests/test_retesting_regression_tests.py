import asyncio
from pathlib import Path
from types import SimpleNamespace

import services.workflow as workflow


FIX = {
    "id": "FIX-1",
    "finding_ids": ["F-001"],
    "expected_behavior": "The fixed behavior is returned.",
}

FINDING = {
    "id": "F-001",
    "description": "The original behavior is incorrect.",
}

SOURCE_COMPARISON = {
    "path": "app.py",
    "original_content": "def value(): return None\n",
    "modified_content": "def value(): return 1\n",
}

MODIFIED_SOURCE = {
    "path": "app.py",
    "content": "def value(): return 1\n",
}


def _generator_response(code):
    return {
        "tests": [{
            "finding_id": "F-001",
            "code": code,
        }],
        "limitations": [],
    }


def test_generated_tests_are_run_through_pytest_and_removed(
    tmp_path,
    monkeypatch,
):
    generated_code = (
        "def test_value_regression():\n"
        "    assert 1 == 1\n"
    )
    run_paths = []

    async def fake_agent(workflow_id, agent, payload):
        assert agent.name == "regression_test_generation"
        assert payload["approved_findings"] == [FINDING]
        return _generator_response(generated_code)

    def fake_scan(root, tools, pytest_paths):
        test_path = Path(root) / pytest_paths[0]
        run_paths.append(test_path)
        assert tools == ["pytest"]
        assert test_path.read_text(encoding="utf-8") == generated_code
        return {
            "pytest": {
                "status": "PASSED",
                "started": True,
                "returncode": 0,
                "collected": 1,
                "passed": 1,
                "failed": 0,
                "skipped": 0,
                "errors": [],
                "stdout": "1 passed",
                "stderr": "",
            },
        }

    monkeypatch.setattr(workflow, "_agent", fake_agent)
    monkeypatch.setattr(workflow, "scan", fake_scan)
    monkeypatch.setattr(
        workflow,
        "RegressionTestAgent",
        lambda: SimpleNamespace(name="regression_test_generation"),
    )

    (
        agent_tests,
        test_details,
        results_by_finding,
        combined_results,
        notes,
    ) = asyncio.run(
        workflow._generate_and_run_regression_tests(
            "workflow-1",
            tmp_path,
            [FIX],
            [FINDING],
            [SOURCE_COMPARISON],
            [MODIFIED_SOURCE],
            {"status": "NOT_COLLECTED", "exit_code": 5},
        )
    )

    assert results_by_finding["F-001"]["status"] == "PASSED"
    assert combined_results["status"] == "PASSED"
    assert test_details[0]["passed"] == 1
    assert agent_tests[0]["code"] == generated_code
    assert not run_paths[0].exists()
    assert notes == []


def test_invalid_generated_test_is_not_executed(
    tmp_path,
    monkeypatch,
):
    async def fake_agent(workflow_id, agent, payload):
        return _generator_response("def test_broken(:\n    assert True\n")

    def fail_if_executed(*args, **kwargs):
        raise AssertionError("Invalid generated test must not execute.")

    monkeypatch.setattr(workflow, "_agent", fake_agent)
    monkeypatch.setattr(workflow, "scan", fail_if_executed)
    monkeypatch.setattr(
        workflow,
        "RegressionTestAgent",
        lambda: SimpleNamespace(name="regression_test_generation"),
    )

    (
        agent_tests,
        test_details,
        results_by_finding,
        combined_results,
        _,
    ) = asyncio.run(
        workflow._generate_and_run_regression_tests(
            "workflow-1",
            tmp_path,
            [FIX],
            [FINDING],
            [SOURCE_COMPARISON],
            [MODIFIED_SOURCE],
            {"status": "NOT_COLLECTED", "exit_code": 5},
        )
    )

    assert agent_tests == []
    assert results_by_finding["F-001"]["status"] == "NOT_RUN"
    assert "invalid Python syntax" in test_details[0]["errors"][0]
    assert combined_results["status"] == "ERROR"


def test_failed_generated_test_is_reported_as_failed(
    tmp_path,
    monkeypatch,
):
    async def fake_agent(workflow_id, agent, payload):
        return _generator_response(
            "def test_value_regression():\n"
            "    assert 1 == 2\n"
        )

    def fake_scan(root, tools, pytest_paths):
        return {
            "pytest": {
                "status": "FAILED",
                "started": True,
                "returncode": 1,
                "collected": 1,
                "passed": 0,
                "failed": 1,
                "skipped": 0,
                "errors": [],
                "stdout": "1 failed",
                "stderr": "",
            },
        }

    monkeypatch.setattr(workflow, "_agent", fake_agent)
    monkeypatch.setattr(workflow, "scan", fake_scan)
    monkeypatch.setattr(
        workflow,
        "RegressionTestAgent",
        lambda: SimpleNamespace(name="regression_test_generation"),
    )

    result = asyncio.run(
        workflow._generate_and_run_regression_tests(
            "workflow-1",
            tmp_path,
            [FIX],
            [FINDING],
            [SOURCE_COMPARISON],
            [MODIFIED_SOURCE],
            {"status": "NOT_COLLECTED", "exit_code": 5},
        )
    )

    assert result[2]["F-001"]["status"] == "FAILED"
    assert result[3]["status"] == "FAILED"


def test_non_python_changes_remain_unverified_without_a_runner(
    tmp_path,
    monkeypatch,
):
    async def fail_if_called(*args, **kwargs):
        raise AssertionError("No pytest generator should be called.")

    monkeypatch.setattr(workflow, "_agent", fail_if_called)

    result = asyncio.run(
        workflow._generate_and_run_regression_tests(
            "workflow-1",
            tmp_path,
            [FIX],
            [FINDING],
            [SOURCE_COMPARISON],
            [{"path": "app.js", "content": "module.exports = 1;\n"}],
            {"status": "NOT_COLLECTED", "exit_code": 5},
        )
    )

    assert result[2]["F-001"] is None
    assert result[3]["status"] == "NOT_COLLECTED"
    assert result[1][0]["status"] == "NOT_RUN"
    assert "only for Python changes" in result[4][0]


def test_verified_fix_requires_its_relevant_test_to_pass():
    retest = {
        "verified_fixes": [{
            "finding_id": "F-001",
            "implementation_status": "IMPLEMENTED",
        }],
    }

    result = workflow._validate_retest_accountability(
        retest,
        [FIX],
        {"status": "ERROR"},
        {"F-001": {"status": "FAILED"}},
    )

    assert result["verified_fixes"] == []
    assert result["unverified_fixes"][0]["verification_status"] == "UNVERIFIED"


def test_per_finding_pass_can_verify_when_another_test_is_incomplete():
    retest = {
        "verified_fixes": [{
            "finding_id": "F-001",
            "implementation_status": "IMPLEMENTED",
        }],
    }

    result = workflow._validate_retest_accountability(
        retest,
        [FIX],
        {"status": "ERROR"},
        {"F-001": {"status": "PASSED"}},
    )

    assert result["verified_fixes"][0]["verification_status"] == "VERIFIED"


def test_existing_suite_must_pass_before_verification():
    retest = {
        "verified_fixes": [{
            "finding_id": "F-001",
            "implementation_status": "IMPLEMENTED",
        }],
    }

    result = workflow._validate_retest_accountability(
        retest,
        [FIX],
        {"status": "NOT_COLLECTED"},
    )

    assert result["verified_fixes"] == []
    assert result["unverified_fixes"][0]["verification_status"] == "UNVERIFIED"


def test_skipped_only_suite_cannot_verify_a_fix():
    test_results = workflow._normalise_test_results({
        "pytest": {
            "status": "PASSED",
            "started": True,
            "returncode": 0,
            "collected": 2,
            "passed": 0,
            "failed": 0,
            "skipped": 2,
            "errors": [],
        },
    })
    retest = {
        "verified_fixes": [{
            "finding_id": "F-001",
            "implementation_status": "IMPLEMENTED",
        }],
    }

    result = workflow._validate_retest_accountability(
        retest,
        [FIX],
        test_results,
    )

    assert test_results["status"] == "SKIPPED"
    assert result["verified_fixes"] == []
    assert result["unverified_fixes"][0]["verification_status"] == "UNVERIFIED"


def test_generation_is_limited_to_repositories_without_collected_tests():
    no_tests = {"status": "NOT_COLLECTED"}

    assert workflow._should_generate_regression_tests(
        no_tests,
        no_tests,
        [FIX],
    )
    assert not workflow._should_generate_regression_tests(
        {"status": "PASSED"},
        no_tests,
        [FIX],
    )
    assert not workflow._should_generate_regression_tests(
        no_tests,
        {"status": "ERROR"},
        [FIX],
    )
    assert not workflow._should_generate_regression_tests(
        no_tests,
        no_tests,
        [],
    )
