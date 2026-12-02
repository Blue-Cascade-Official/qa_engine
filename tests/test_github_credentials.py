import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

import tools.github as github


def test_askpass_helper_supplies_github_credentials(tmp_path, monkeypatch):
    token = "github-token-secret-789"
    monkeypatch.setenv("QA_GIT_TOKEN", token)
    askpass = github._create_askpass_helper(tmp_path)

    def ask(prompt):
        command = [str(askpass), prompt]
        if os.name == "nt":
            command = ["cmd.exe", "/c", *command]
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    assert ask("Username for 'https://github.com':") == "x-access-token"
    assert ask("Password for 'https://github.com':") == token


def test_clone_uses_askpass_without_putting_token_in_git_arguments(
    tmp_path,
    monkeypatch,
):
    token = "github-token-with-special-characters-123"
    monkeypatch.setenv("GITHUB_TOKEN", token)
    monkeypatch.setattr(github, "get_git_executable", lambda: "git")
    calls = []
    askpass_contents = []

    def fake_run_git(git_exe, args, cwd=None, env=None):
        calls.append((args, cwd, dict(env)))
        askpass_path = env.get("GIT_ASKPASS")
        if askpass_path:
            askpass_contents.append(
                Path(askpass_path).read_text(encoding="utf-8")
            )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(github, "run_git", fake_run_git)

    result = github.clone_repository(
        "https://github.com/acme/private-repo",
        tmp_path / "workspace",
    )

    assert result == (tmp_path / "workspace").resolve()
    assert len(calls) == 2
    assert all(token not in " ".join(call[0]) for call in calls)
    assert all("GITHUB_TOKEN" not in call[2] for call in calls)
    assert calls[0][2]["QA_GIT_TOKEN"] == token
    assert "QA_GIT_TOKEN" not in calls[1][2]
    assert token not in "".join(askpass_contents)


def test_git_errors_redact_tokens_and_credential_urls(monkeypatch):
    token = "github-token-secret-123"
    monkeypatch.setattr(
        github.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=1,
            stdout=f"failed with {token}",
            stderr="remote https://x-access-token:github-token-secret-123@github.com/acme/repo",
        ),
    )

    with pytest.raises(RuntimeError) as error:
        github.run_git(
            "git",
            ["clone", f"https://x-access-token:{token}@github.com/acme/repo"],
            env={"QA_GIT_TOKEN": token},
        )

    assert token not in str(error.value)
    assert "https://[REDACTED]@github.com" in str(error.value)


def test_git_timeout_redacts_tokens_from_captured_output(monkeypatch):
    token = "github-token-secret-456"

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(
            args[0],
            180,
            output=token.encode(),
            stderr=token.encode(),
        )

    monkeypatch.setattr(github.subprocess, "run", timeout)

    with pytest.raises(RuntimeError) as error:
        github.run_git(
            "git",
            ["clone", "https://github.com/acme/private-repo"],
            env={"QA_GIT_TOKEN": token},
        )

    assert token not in str(error.value)
