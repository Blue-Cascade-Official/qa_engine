
import os
import re
import io
import stat
import uuid
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import httpx

from config import WORKSPACE_DIR, MAX_REPO_MB


MAX_FILES = 3000
MAX_FILE_SIZE = 2 * 1024 * 1024
MAX_EXTRACTED_SIZE = 100 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100


def parse_github_url(url):
    match = re.fullmatch(
        r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?",
        url.strip()
    )

    if not match:
        raise ValueError(
            "Enter a GitHub repository URL, for example "
            "https://github.com/owner/repo"
        )

    owner, repo = match.groups()

    if owner in {".", ".."} or repo in {".", ".."}:
        raise ValueError("Invalid GitHub repository URL.")

    return owner, repo


def validate_workflow_id(wid):
    try:
        return str(uuid.UUID(str(wid)))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Invalid workflow ID.")


def download_archive(client, url):
    chunks = []
    total = 0
    limit = MAX_REPO_MB * 1024 * 1024

    with client.stream("GET", url) as response:
        response.raise_for_status()

        content_length = response.headers.get("content-length")

        if content_length and int(content_length) > limit:
            raise ValueError("Repository archive exceeds configured size limit.")

        for chunk in response.iter_bytes():
            total += len(chunk)

            if total > limit:
                raise ValueError("Repository archive exceeds configured size limit.")

            chunks.append(chunk)

    return b"".join(chunks)


def safe_zip_path(filename):
    if not filename or "\x00" in filename or "\\" in filename:
        return None

    if filename.startswith("/"):
        return None

    path = PurePosixPath(filename)

    if path.is_absolute() or ".." in path.parts:
        return None

    if not path.parts:
        return None

    # Reject Windows drive-style paths.
    if ":" in path.parts[0]:
        return None

    # GitHub archives contain one top-level directory.
    parts = path.parts[1:]

    if not parts:
        return None

    if any(
        part in {".", "..", ""}
        for part in parts
    ):
        return None

    if any(
        part in {
            ".git",
            "node_modules",
            ".venv",
            "venv",
            "__pycache__"
        }
        for part in parts
    ):
        return None

    return parts


def extract_repository(archive_data, destination):
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)

    extracted_total = 0
    extracted_files = 0

    with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
        infos = archive.infolist()

        if len(infos) > MAX_FILES:
            raise ValueError("Repository contains too many archive entries.")

        for info in infos:
            parts = safe_zip_path(info.filename)

            if parts is None:
                continue

            if info.flag_bits & 0x1:
                raise ValueError("Encrypted ZIP entries are not supported.")

            # Reject symbolic links and special filesystem entries.
            unix_mode = (info.external_attr >> 16) & 0xFFFF
            file_type = stat.S_IFMT(unix_mode)

            if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
                continue

            if info.is_dir():
                target = destination.joinpath(*parts).resolve()

                if destination not in target.parents:
                    continue

                target.mkdir(parents=True, exist_ok=True)
                continue

            if info.file_size > MAX_FILE_SIZE:
                continue

            if info.file_size < 0:
                raise ValueError("Invalid archive file size.")

            if info.file_size > 0:
                if info.compress_size == 0:
                    raise ValueError("Invalid compressed archive entry.")

                ratio = info.file_size / info.compress_size

                if ratio > MAX_COMPRESSION_RATIO:
                    raise ValueError("Suspicious ZIP compression ratio.")

            extracted_total += info.file_size
            extracted_files += 1

            if extracted_total > MAX_EXTRACTED_SIZE:
                raise ValueError("Expanded repository exceeds 100 MB.")

            if extracted_files > MAX_FILES:
                raise ValueError("Repository contains too many files.")

            target = destination.joinpath(*parts).resolve()

            if destination not in target.parents:
                continue

            target.parent.mkdir(parents=True, exist_ok=True)

            written = 0

            with archive.open(info) as source:
                with open(target, "xb") as output:
                    while True:
                        chunk = source.read(64 * 1024)

                        if not chunk:
                            break

                        written += len(chunk)

                        if written > MAX_FILE_SIZE:
                            raise ValueError("Extracted file exceeds size limit.")

                        output.write(chunk)

            if written != info.file_size:
                raise ValueError("Archive entry size mismatch.")


def download_repository(url, wid, branch=None):
    owner, repo = parse_github_url(url)
    wid = validate_workflow_id(wid)

    if branch is not None:
        branch = branch.strip()

        if not branch or len(branch) > 250:
            raise ValueError("Invalid branch name.")

        if "\x00" in branch:
            raise ValueError("Invalid branch name.")

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "NEXUS-QA"
    }

    token = os.getenv("GITHUB_TOKEN")

    if token:
        headers["Authorization"] = f"Bearer {token}"

    base_url = f"https://api.github.com/repos/{owner}/{repo}"

    destination = (WORKSPACE_DIR / wid).resolve()
    workspace_root = WORKSPACE_DIR.resolve()

    if workspace_root not in destination.parents:
        raise ValueError("Invalid workspace destination.")

    with httpx.Client(
        timeout=45,
        follow_redirects=True,
        headers=headers
    ) as client:

        metadata_response = client.get(base_url)
        metadata_response.raise_for_status()

        default_branch = metadata_response.json().get(
            "default_branch",
            "main"
        )

        ref = branch or default_branch

        archive_url = (
            f"{base_url}/zipball/{quote(ref, safe='')}"
        )

        archive_data = download_archive(client, archive_url)

    # Remove only this workflow's existing workspace.
    if destination.exists():
        shutil.rmtree(destination)

    destination.mkdir(parents=True, exist_ok=True)

    try:
        extract_repository(archive_data, destination)
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise

    return str(destination), ref
