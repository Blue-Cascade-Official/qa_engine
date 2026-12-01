
from pathlib import Path
import json

from agents.llm_client import call_agent_llm
from agents.safety import is_sensitive_file, redact_secrets, MAX_SCAN_FILE_BYTES, MAX_SCAN_FILES


PATTERNS = {
    "private key": "-----BEGIN PRIVATE KEY-----",
    "hardcoded AWS key": "AKIA",
    "disabled TLS": "verify=False",
    "shell injection risk": "shell=True",
    "SQL injection risk": "execute(",
    "unsafe deserialization": "pickle.loads(",
    "dynamic code execution": "eval(",
}


IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
}


def run(workspace):
    root = Path(workspace).resolve()
    findings = []
    inventory = []
    source_context = []

    for p in root.rglob("*"):
        if len(inventory) >= MAX_SCAN_FILES:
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

        try:
            if p.stat().st_size > 1_000_000:
                continue

            relative_path = str(p.relative_to(root))

            text = p.read_text(
                encoding="utf-8",
                errors="ignore"
            )

            inventory.append(relative_path)

            for label, needle in PATTERNS.items():
                if needle in text:
                    findings.append({
                        "severity": (
                            "high"
                            if label in {
                                "private key",
                                "hardcoded AWS key"
                            }
                            else "medium"
                        ),
                        "file": relative_path,
                        "issue": label,
                        "evidence": needle
                    })

            # Provide source context for deeper AI review.
            if len(source_context) < 100:
                source_context.append({
                    "file": relative_path,
                    "content": redact_secrets(text[:10000])
                })

        except Exception:
            continue

    task = {
        "repository_files": inventory[:500],
        "static_security_findings": findings,
        "source_code": source_context,
        "instructions": (
            "Perform an evidence-based application security review. "
            "Analyze the supplied code for security weaknesses. "
            "Validate pattern-scan findings against actual context. "
            "Identify confirmed vulnerabilities separately from "
            "potential risks. Include severity, confidence, affected "
            "file, evidence, impact, and remediation. "
            "Do not expose secret values. Sensitive files are excluded and source context is redacted before model submission. "
            "Do not claim that penetration testing or dependency "
            "scanning was performed. "
            "Return JSON with summary, findings, overall_risk, "
            "recommendations, and unverified_areas."
        )
    }

    fallback = {
        "summary": (
            f"Basic security scan found {len(findings)} potential issues."
        ),
        "findings": findings,
        "overall_risk": "unknown",
        "recommendations": [],
        "unverified_areas": [
            "Dynamic security testing",
            "Dependency vulnerability scanning",
            "Secret history scanning",
            "Penetration testing"
        ]
    }

    try:
        response = call_agent_llm(
            "security",
            json.dumps(task, indent=2, default=str)
        )

        result = json.loads(response)

        if not isinstance(result, dict):
            raise ValueError("Expected a JSON object")

        result.setdefault("findings", findings)
        result.setdefault("summary", "Security analysis completed.")

        result["files_scanned"] = len(inventory)
        result["limitations"] = (
            "Static and AI-assisted analysis is not a substitute "
            "for comprehensive SAST, dependency scanning, or "
            "authorized penetration testing."
        )
        result["ai_note"] = "Security Agent LLM analysis completed."

        return result

    except Exception as exc:
        fallback["ai_note"] = f"Security Agent failed: {exc}"
        return fallback
