import json
from types import SimpleNamespace

import tools.scanners as scanners


def test_gitleaks_report_redacts_secret_match_and_raw_values():
    report = [{
        "Secret": "secret-value",
        "Match": "line with secret-value",
        "Raw": "raw secret-value",
        "RuleID": "github-token",
        "File": "src/app.py",
        "Details": {"secret": "nested-secret"},
    }]

    redacted = scanners._redact_gitleaks_data(report)

    assert redacted[0]["Secret"] == "[REDACTED]"
    assert redacted[0]["Match"] == "[REDACTED]"
    assert redacted[0]["Raw"] == "[REDACTED]"
    assert redacted[0]["Details"]["secret"] == "[REDACTED]"
    assert redacted[0]["RuleID"] == "github-token"
    assert redacted[0]["File"] == "src/app.py"


def test_gitleaks_raw_report_and_process_output_are_not_persisted(
    tmp_path,
    monkeypatch,
):
    secret = "secret-value-for-regression-test"
    report_path = tmp_path / "gitleaks.json"
    report_path.write_text(
        json.dumps([{
            "Secret": secret,
            "Match": f"line containing {secret}",
            "RuleID": "test-rule",
        }]),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        scanners.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=1,
            stdout=secret,
            stderr=secret,
        ),
    )

    result = scanners._run_json_scanner(
        "gitleaks",
        ["gitleaks", "dir"],
        tmp_path,
        expected_returncodes=(0, 1),
        report_file=report_path,
    )

    assert result["status"] == "COMPLETED"
    assert secret not in json.dumps(result)
    assert result["stdout"] == ""
    assert result["stderr"] == ""
    assert result["findings"][0]["Secret"] == "[REDACTED]"
    assert result["findings"][0]["Match"] == "[REDACTED]"
