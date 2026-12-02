from pathlib import Path

from services.workflow import _inventory


def test_inventory_skips_paths_marked_as_symlinks(tmp_path, monkeypatch):
    repository = tmp_path / "repository"
    repository.mkdir()
    linked_file = repository / "linked.py"
    linked_file.write_text("outside source", encoding="utf-8")
    original_is_symlink = Path.is_symlink

    def is_symlink(path):
        return path == linked_file or original_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)

    assert _inventory(repository) == []


def test_inventory_rejects_resolved_paths_outside_repository(
    tmp_path,
    monkeypatch,
):
    repository = tmp_path / "repository"
    repository.mkdir()
    outside_file = tmp_path / "outside.py"
    outside_file.write_text("outside source", encoding="utf-8")
    linked_file = repository / "linked.py"
    linked_file.write_text("link placeholder", encoding="utf-8")
    outside_resolved = outside_file.resolve()
    original_resolve = Path.resolve

    def resolve(path, *args, **kwargs):
        if path == linked_file:
            return outside_resolved
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)

    assert _inventory(repository) == []


def test_inventory_still_reads_regular_source_files(tmp_path):
    source = tmp_path / "app.py"
    source.write_text("safe source", encoding="utf-8")

    assert _inventory(tmp_path) == [{
        "path": "app.py",
        "content": "safe source",
    }]
