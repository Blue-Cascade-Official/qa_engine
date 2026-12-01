
from pathlib import Path
import json

from agents.llm_client import call_agent_llm
from agents.safety import is_sensitive_file, redact_secrets, MAX_SCAN_FILE_BYTES, MAX_SCAN_FILES


IGNORED_DIRS = {
    ".git", "node_modules", ".venv", "venv",
    "__pycache__", ".pytest_cache", "dist", "build"
}


def run(workspace):
    root = Path(workspace)
    files = []
    findings = []
    source_context = []

    for p in root.rglob("*"):
        if len(files) >= MAX_SCAN_FILES:
            break
        if not p.is_file() or p.is_symlink() or is_sensitive_file(p):
            continue
        try:
            if p.stat().st_size > MAX_SCAN_FILE_BYTES:
                continue
        except OSError:
            continue

        if any(part in IGNORED_DIRS for part in p.parts):
            continue

        relative_path = str(p.relative_to(root))
        files.append(relative_path)

        # Inspect Python files for basic static issues.
        if p.suffix.lower() == ".py":
            try:
                text = p.read_text(
                    encoding="utf-8",
                    errors="replace"
                )

                if "eval(" in text or "exec(" in text:
                    findings.append({
                        "severity": "high",
                        "file": relative_path,
                        "issue": "Dynamic code execution pattern"
                    })

                if "TODO" in text or "FIXME" in text:
                    findings.append({
                        "severity": "low",
                        "file": relative_path,
                        "issue": "TODO/FIXME marker"
                    })

                try:
                    compile(text, relative_path, "exec")
                except SyntaxError as e:
                    findings.append({
                        "severity": "high",
                        "file": relative_path,
                        "issue": f"Python syntax error: {e}",
                        "line": e.lineno
                    })

                # Supply source code to the LLM, not just filenames.
                if len(source_context) < 100:
                    source_context.append({
                        "file": relative_path,
                        "content": redact_secrets(text[:15000])
                    })

            except Exception as e:
                findings.append({
                    "severity": "medium",
                    "file": relative_path,
                    "issue": f"Could not inspect file: {e}"
                })

        elif p.suffix.lower() in {
            ".js", ".ts", ".jsx", ".tsx",
            ".html", ".css", ".sql",
            ".json", ".yaml", ".yml",
            ".toml", ".ini"
        }:
            if len(source_context) < 100:
                try:
                    text = p.read_text(
                        encoding="utf-8",
                        errors="replace"
                    )
                    source_context.append({
                        "file": relative_path,
                        "content": redact_secrets(text[:10000])
                    })
                except Exception:
                    pass

    fallback = {
        "repository_health": "Needs Review",
        "summary": f"Inspected {len(files)} files.",
        "findings": findings,
        "risk": "high" if any(
            x["severity"] == "high" for x in findings
        ) else "medium" if findings else "unknown",
        "ai_note": "AI analysis unavailable."
    }

    task = {
        "repository_inventory": files[:500],
        "source_code": source_context,
        "static_findings": findings,
        "instructions": (
            "Perform a thorough repository QA analysis. "
            "Use actual source-code evidence. "
            "Identify confirmed defects and potential risks separately. "
            "Include file paths, line numbers, severity, evidence, "
            "and recommendations. Do not claim tests were executed. "
            "Do not report a file as fully analyzed if its contents "
            "were not provided."
        )
    }

    try:
        response = call_agent_llm(
            "qa",
            json.dumps(task, indent=2, default=str)
        )

        result = json.loads(response)

        if not isinstance(result, dict):
            raise ValueError("Expected a JSON object")

        result.setdefault("findings", findings)
        result.setdefault("summary", "QA analysis completed.")
        result["files_analyzed"] = len(files)
        result["ai_note"] = "QA Agent LLM analysis completed."

        return result

    except Exception as exc:
        fallback["ai_note"] = f"QA Agent failed: {exc}"
        return fallback
