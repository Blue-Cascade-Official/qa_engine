import pytest
from repository import parse_github_url, safe_zip_path

def test_parse_github_url():
    assert parse_github_url("https://github.com/openai/openai-python") == ("openai", "openai-python")

def test_reject_non_github_url():
    with pytest.raises(ValueError):
        parse_github_url("https://example.com/owner/repo")

def test_zip_path_rejects_traversal():
    assert safe_zip_path("repo/../../outside.txt") is None

def test_zip_path_rejects_absolute():
    assert safe_zip_path("/repo/file.py") is None

def test_zip_path_strips_github_top_directory():
    assert safe_zip_path("owner-repo-123/src/app.py") == ("src", "app.py")
