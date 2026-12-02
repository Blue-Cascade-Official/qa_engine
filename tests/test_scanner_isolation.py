from pathlib import Path
from types import SimpleNamespace

import tools.docker_runner as docker_runner
import tools.scanners as scanners


def test_pytest_runs_only_through_isolated_docker_runner(
    tmp_path,
    monkeypatch,
):
    calls = []

    def fake_run_in_docker(workspace, command, timeout):
        calls.append((workspace, command, timeout))
        return SimpleNamespace(
            command=["docker", "run", "--network", "none"],
            returncode=0,
            stdout="2 passed in 0.1s",
            stderr="",
            timed_out=False,
        )

    monkeypatch.setattr(scanners, "run_in_docker", fake_run_in_docker)

    result = scanners._run_pytest(tmp_path)

    assert result["status"] == "PASSED"
    assert result["command"].startswith("docker run")
    assert len(calls) == 1
    assert calls[0][0] == tmp_path
    assert calls[0][1][:4] == ["python", "-m", "pytest", "-q"]


def test_pytest_can_run_only_the_requested_regression_test(
    tmp_path,
    monkeypatch,
):
    captured = {}

    def fake_run_in_docker(workspace, command, timeout):
        captured["command"] = command
        return SimpleNamespace(
            command=["docker", "run", "--network", "none"],
            returncode=0,
            stdout="1 passed in 0.1s",
            stderr="",
            timed_out=False,
        )

    monkeypatch.setattr(scanners, "run_in_docker", fake_run_in_docker)

    result = scanners.scan(
        tmp_path,
        tools=["pytest"],
        pytest_paths=[".qa_engine_regression/test_fix.py"],
    )

    assert result["pytest"]["status"] == "PASSED"
    assert captured["command"][-1] == (
        ".qa_engine_regression/test_fix.py"
    )


def test_pytest_skipped_only_results_are_not_reported_as_passed():
    status = scanners._classify_pytest_result(
        0,
        {
            "collected": 2,
            "passed": 0,
            "failed": 0,
            "skipped": 2,
            "errors": 0,
            "collection_errors": 0,
        },
        "2 skipped",
        "",
    )

    assert status == "SKIPPED"


def test_pytest_does_not_fall_back_to_host_when_docker_is_unavailable(
    tmp_path,
    monkeypatch,
):
    def fail_to_start(*args, **kwargs):
        raise FileNotFoundError("docker executable missing")

    monkeypatch.setattr(scanners, "run_in_docker", fail_to_start)

    result = scanners._run_pytest(tmp_path)

    assert result["status"] == "ERROR"
    assert result["started"] is False
    assert "docker executable missing" in result["stderr"]


def test_semgrep_uses_venv_executable_with_explicit_security_config(
    tmp_path,
    monkeypatch,
):
    scripts = tmp_path / ("Scripts" if scanners.os.name == "nt" else "bin")
    scripts.mkdir()
    executable_name = (
        "semgrep.exe" if scanners.os.name == "nt" else "semgrep"
    )
    executable = scripts / executable_name
    executable.touch()
    monkeypatch.setattr(
        scanners.sys,
        "executable",
        str(scripts / ("python.exe" if scanners.os.name == "nt" else "python")),
    )
    monkeypatch.setattr(scanners.shutil, "which", lambda name: None)
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        return SimpleNamespace(
            returncode=0,
            stdout='{"results":[]}',
            stderr="",
        )

    monkeypatch.setattr(scanners.subprocess, "run", fake_run)

    result = scanners._run_semgrep(tmp_path)

    assert result["status"] == "COMPLETED"
    assert captured["command"][0] == str(executable)
    assert captured["command"][captured["command"].index("--config") + 1] == "p/security-audit"
    assert "--metrics=off" in captured["command"]


def test_docker_runner_disables_network_and_mounts_source_read_only(
    tmp_path,
    monkeypatch,
):
    captured = {}
    monkeypatch.setenv("OPENAI_API_KEY", "host-secret-value")
    monkeypatch.setenv("GITHUB_TOKEN", "host-secret-value")

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return SimpleNamespace(
            returncode=0,
            stdout="",
            stderr="",
        )

    monkeypatch.setattr(docker_runner.subprocess, "run", fake_run)

    result = docker_runner.run_in_docker(
        tmp_path,
        ["python", "-m", "pytest"],
    )

    assert "--network" in captured["command"]
    assert captured["command"][captured["command"].index("--network") + 1] == "none"
    assert f"{Path(tmp_path).resolve()}:/repo:ro" in captured["command"]
    assert "--read-only" in captured["command"]
    assert "--user" in captured["command"]
    assert "host-secret-value" not in captured["command"]
    assert not any(
        "OPENAI_API_KEY" in argument or "GITHUB_TOKEN" in argument
        for argument in captured["command"]
    )
    assert result.command[0:2] == ["docker", "run"]
