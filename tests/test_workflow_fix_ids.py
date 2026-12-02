from types import SimpleNamespace

import pytest

import services.workflow as workflow


def _build_output(fix_ids, finding_ids):
    return {
        "patches": [{
            "fix_ids": fix_ids,
            "finding_ids": finding_ids,
            "file": "app.py",
            "patch": "",
            "updated_content": "updated content\n",
        }],
    }


def test_comma_containing_approved_fix_id_passes_exact_validation():
    approved_fixes = [{
        "id": "F-001,F-005",
        "finding_ids": ["F-001", "F-005"],
    }]

    normalized = workflow._normalise_build_patches(
        _build_output(
            [" F-001,F-005 "],
            [" F-001 ", "F-005"],
        ),
        approved_fixes,
    )

    assert normalized[0]["fix_ids"] == ["F-001,F-005"]
    assert normalized[0]["finding_ids"] == ["F-001", "F-005"]


def test_unknown_fix_id_is_rejected():
    approved_fixes = [{
        "id": "F-001,F-005",
        "finding_ids": ["F-001", "F-005"],
    }]

    with pytest.raises(
        ValueError,
        match="Building Agent returned unapproved fix IDs: UNKNOWN",
    ):
        workflow._normalise_build_patches(
            _build_output(
                ["UNKNOWN"],
                ["F-001", "F-005"],
            ),
            approved_fixes,
        )


def test_finding_ids_still_split_and_trim_as_before():
    assert workflow._split_ids([" F-001, F-005 ", "F-001"]) == [
        "F-001",
        "F-005",
    ]


def test_apply_approved_fixes_checks_comma_containing_id_exactly(
    tmp_path,
    monkeypatch,
):
    (tmp_path / "app.py").write_text(
        "original content\n",
        encoding="utf-8",
    )
    subprocess_calls = []

    def fake_run(*args, **kwargs):
        subprocess_calls.append(kwargs)
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(workflow.subprocess, "run", fake_run)

    changes = workflow.apply_approved_fixes(
        tmp_path,
        [{
            "fix_ids": [" F-001,F-005 "],
            "files": [{
                "path": "app.py",
                "updated_content": "updated content\n",
            }],
        }],
        {"F-001,F-005": True},
    )

    assert changes[0]["fix_ids"] == ["F-001,F-005"]
    assert len(subprocess_calls) == 2


def test_final_report_counts_comma_containing_fix_id_once():
    final_report = workflow._build_final_report({
        "changes": [{
            "fix_ids": ["F-001,F-005"],
        }],
        "approval_summary": {
            "approved": 1,
        },
    })

    assert final_report["building_summary"]["implemented"] == 1
