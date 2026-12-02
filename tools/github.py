
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def _redact_git_text(value, env):
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    text = str(value or "")
    environment = env if env is not None else os.environ

    for name in ("GITHUB_TOKEN", "QA_GIT_TOKEN"):
        secret = environment.get(name)
        if secret:
            text = text.replace(secret, "[REDACTED]")

    return re.sub(
        r"(https://)[^/@\s]+@",
        r"\1[REDACTED]@",
        text,
        flags=re.IGNORECASE,
    )


def _create_askpass_helper(directory: Path):
    helper = directory / "askpass.py"
    if os.name == "nt":
        helper.write_text(
            "import os\n"
            "import sys\n"
            "prompt = sys.argv[1].lower() if len(sys.argv) > 1 else ''\n"
            "if 'username' in prompt:\n"
            "    print('x-access-token')\n"
            "else:\n"
            "    print(os.environ['QA_GIT_TOKEN'])\n",
            encoding="utf-8",
        )
        launcher = directory / "askpass.cmd"
        launcher.write_text(
            "@echo off\r\n"
            f'"{sys.executable}" "{helper}" "%~1"\r\n',
            encoding="utf-8",
        )
        return launcher

    helper.write_text(
        f"#!{sys.executable}\n"
        "import os\n"
        "import sys\n"
        "prompt = sys.argv[1].lower() if len(sys.argv) > 1 else ''\n"
        "if 'username' in prompt:\n"
        "    print('x-access-token')\n"
        "else:\n"
        "    print(os.environ['QA_GIT_TOKEN'])\n",
        encoding="utf-8",
    )
    helper.chmod(0o700)
    return helper


def validate_github_url(url: str) -> str:
    if not re.fullmatch(
        r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/?",
        url
    ):
        raise ValueError(
            "Only standard https://github.com/owner/repo URLs are accepted"
        )

    return url.rstrip("/")


def get_git_executable():
    git_exe = shutil.which("git")

    if not git_exe:
        fallback = Path(r"C:\Program Files\Git\cmd\git.exe")

        if fallback.exists():
            git_exe = str(fallback)

    if not git_exe:
        raise FileNotFoundError(
            "Git executable not found. Install Git for Windows."
        )

    return git_exe


def run_git(git_exe, args, cwd=None, env=None):
    try:
        result = subprocess.run(
            [git_exe, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(
            f"Git command timed out: "
            f"{_redact_git_text(' '.join(args), env)}\n"
            f"STDOUT: {_redact_git_text(error.stdout, env)}\n"
            f"STDERR: {_redact_git_text(error.stderr, env)}"
        ) from error

    if result.returncode != 0:
        raise RuntimeError(
            f"Git command failed: {_redact_git_text(' '.join(args), env)}\n"
            f"Exit code: {result.returncode}\n"
            f"STDOUT: {_redact_git_text(result.stdout, env)}\n"
            f"STDERR: {_redact_git_text(result.stderr, env)}"
        )

    return result


def clone_repository(url: str, destination: Path) -> Path:
    url = validate_github_url(url)
    git_exe = get_git_executable()

    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)

    if destination.exists():
        raise FileExistsError(
            f"Workspace already exists: {destination}"
        )

    env = os.environ.copy()
    token = env.pop("GITHUB_TOKEN", None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    clone_url = url

    try:
        if token:
            env["QA_GIT_TOKEN"] = token
            env["GIT_ASKPASS_REQUIRE"] = "force"

            with tempfile.TemporaryDirectory(
                prefix="qa_git_askpass_"
            ) as temporary_directory:
                askpass = _create_askpass_helper(
                    Path(temporary_directory)
                )
                env["GIT_ASKPASS"] = str(askpass)
                _clone_and_restore_remote(
                    git_exe,
                    clone_url,
                    destination,
                    env,
                )
        else:
            _clone_and_restore_remote(
                git_exe,
                clone_url,
                destination,
                env,
            )

        # Branch creation is intentionally deferred.
        # Git cloning and QA analysis do not require a new branch.

        return destination

    except Exception:
        if destination.exists():
            shutil.rmtree(destination, ignore_errors=True)

        raise


def _clone_and_restore_remote(git_exe, url, destination, env):
    run_git(
        git_exe,
        [
            "clone",
            "--depth",
            "1",
            url,
            str(destination)
        ],
        env=env
    )

    env.pop("QA_GIT_TOKEN", None)
    env.pop("GIT_ASKPASS", None)
    env.pop("GIT_ASKPASS_REQUIRE", None)

    run_git(
        git_exe,
        [
            "remote",
            "set-url",
            "origin",
            url
        ],
        cwd=destination,
        env=env
    )
