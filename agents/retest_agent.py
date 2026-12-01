
from pathlib import Path
import json

from agents.llm_client import call_agent_llm


def run(workspace, qa=None, previous_results=None):
    root = Path(workspace).resolve()

    # Inspection-only mode.
    # Repository commands must not execute until a safe sandbox
    # has been configured and explicitly enabled.

    results = []

    execution_status = "blocked"

    task = {
        "repository": str(root),
        "qa_findings": qa or {},
        "previous_results": previous_results or {},
        "execution_results": results,
        "overall_execution_status": execution_status,
        "instructions": (
            "No repository commands or tests were executed. "
            "Analyze the available QA findings and previous results. "
            "Do not claim that fixes are verified or tests passed. "
            "Identify unresolved defects, potential regressions, "
            "and recommended verification steps. "
            "Return JSON with summary, verified_fixes, failed_tests, "
            "remaining_issues, regression_risks, and recommendations."
        )
    }

    analysis = {
        "summary": "Automated retesting was not performed.",
        "verified_fixes": [],
        "failed_tests": [],
        "remaining_issues": [],
        "regression_risks": [],
        "recommendations": [
            "Configure an isolated execution environment before running tests."
        ]
    }

    try:
        response = call_agent_llm(
            "retest",
            json.dumps(task, indent=2, default=str)
        )

        parsed = json.loads(response)

        if not isinstance(parsed, dict):
            raise ValueError("Expected a JSON object.")

        analysis.update(parsed)

    except Exception as exc:
        ai_note = f"Retesting Agent analysis unavailable: {exc}"
    else:
        ai_note = "Inspection-only retesting analysis completed."

    return {
        "status": "blocked",
        "execution_performed": False,
        "execution_mode": "inspection_only",
        "results": results,
        "analysis": analysis,
        "ai_note": ai_note
    }
