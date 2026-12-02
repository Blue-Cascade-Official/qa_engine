import os
import subprocess
from pathlib import Path
from dataclasses import dataclass


@dataclass
class RunResult:
    command: list[str]
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False


def run_in_docker(workspace: Path, command: list[str], timeout: int | None = None) -> RunResult:
    timeout = timeout or int(os.getenv("MAX_CONTAINER_SECONDS", "300"))
    image = os.getenv("DOCKER_IMAGE", "qa-engine-runner:latest")
    args = [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--user",
        "10001:10001",
        "--pids-limit",
        "128",
        "--memory",
        os.getenv("MAX_MEMORY", "1g"),
        "--cpus",
        os.getenv("MAX_CPUS", "1.0"),
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=256m,uid=10001,gid=10001",
        "-e",
        "HOME=/tmp",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "PYTEST_ADDOPTS=-p no:cacheprovider",
        "-v",
        f"{workspace.resolve()}:/repo:ro",
        "-w",
        "/repo",
        image,
        *command,
    ]

    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return RunResult(
            args,
            result.returncode,
            (result.stdout or "")[-30000:],
            (result.stderr or "")[-30000:],
        )
    except subprocess.TimeoutExpired as e:
        stdout = e.stdout or ""
        stderr = e.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        return RunResult(
            args,
            None,
            stdout[-30000:],
            stderr[-30000:],
            True,
        )
