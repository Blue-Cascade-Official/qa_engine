
from pathlib import Path
import json

from agents.llm_client import call_agent_llm


def run(workspace, qa, previous_results):
    root = Path(workspace)
    snippets = []

    findings = qa.get("findings", [])

    for finding in findings[:20]:
        rel = finding.get("file")

        if not rel:
            continue

        try:
            p = (root / rel).resolve()

            # Only inspect files inside the repository.
            if root.resolve() not in p.parents:
                continue

            if not p.is_file():
                continue

            snippets.append({
                "path": rel,
                "content": p.read_text(
                    encoding="utf-8",
                    errors="replace"
                )[:12000]
            })

        except Exception:
            continue

    fallback = {
        "summary": "No safe automatic patch could be proposed.",
        "changes": [],
        "ai_note": "Fix Agent AI unavailable."
    }

    task = {
        "qa_findings": qa,
        "previous_test_results": previous_results,
        "source_files": snippets,
        "instructions": (
            "Analyze every supplied QA finding. "
            "Identify its root cause before proposing a correction. "
            "Generate minimal, safe fixes supported by source evidence. "
            "Return JSON with summary and changes array. "
            "Each change must contain path and full_content. "
            "Only modify supplied existing files. "
            "Do not invent missing code or introduce unnecessary dependencies. "
            "If no verified issue can safely be fixed, return an empty "
            "changes array and explain why. "
            "Do not execute code or commands. "
            "All proposed changes require human approval."
        )
    }

    try:
        response = call_agent_llm(
            "fix",
            json.dumps(task, indent=2, default=str)
        )

        result = json.loads(response)

        if not isinstance(result, dict):
            raise ValueError("Expected a JSON object")

        changes = result.get("changes", [])

        if not isinstance(changes, list):
            raise ValueError("Changes must be a JSON array")

        # Validate proposed paths before passing them to the workflow.
        for change in changes:
            if not isinstance(change, dict):
                raise ValueError("Invalid change object")

            rel = change.get("path")
            content = change.get("full_content")

            if not isinstance(rel, str) or not isinstance(content, str):
                raise ValueError("Each change needs path and full_content")

            proposed_path = Path(rel)

            if proposed_path.is_absolute() or ".." in proposed_path.parts:
                raise ValueError(f"Unsafe patch path: {rel}")

            target = (root / proposed_path).resolve()

            if root.resolve() not in target.parents:
                raise ValueError(f"Patch escapes workspace: {rel}")

            if not target.is_file():
                raise ValueError(f"Cannot modify a nonexistent file: {rel}")

        result.setdefault("summary", "Fix analysis completed.")
        result["ai_note"] = "Fix Agent LLM analysis completed."

        return result

    except Exception as exc:
        fallback["ai_note"] = f"Fix Agent failed: {exc}"
        return fallback
