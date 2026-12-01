
from pathlib import Path
import json

from agents.llm_client import call_agent_llm


def run(workspace, qa):
    root = Path(workspace)
    inventory = []

    ignored = {".git", "node_modules", ".venv", "venv", "__pycache__"}

    for p in root.rglob("*"):
        if (
            p.is_file()
            and len(inventory) < 500
            and not any(part in ignored for part in p.parts)
        ):
            inventory.append(str(p.relative_to(root)))

    task = {
        "repository_files": inventory,
        "qa_findings": qa,
        "instructions": (
            "Generate useful, deterministic pytest tests based on "
            "the repository files and QA findings. Return JSON with "
            "'summary' and 'tests' array. Each test must contain "
            "'path' and 'full_content'. Use paths matching "
            "tests/nexus_generated_test_*.py. "
            "Do not overwrite existing files. "
            "Do not invent application functions or expected behavior. "
            "Generate tests only when sufficient source-code evidence "
            "is available."
        )
    }

    fallback = {
        "summary": "AI test generation unavailable.",
        "tests": [],
        "ai_note": "Fallback response"
    }

    try:
        response = call_agent_llm(
            "test",
            json.dumps(task, indent=2, default=str)
        )

        result = json.loads(response)

        if not isinstance(result, dict):
            raise ValueError("Expected a JSON object")

        result.setdefault("summary", "Test generation completed.")
        result.setdefault("tests", [])

        if not isinstance(result["tests"], list):
            raise ValueError("Tests must be a JSON array")

        result["ai_note"] = "Test Generation Agent LLM completed."

        return result

    except Exception as exc:
        fallback["ai_note"] = f"Test generation failed: {exc}"
        return fallback
