from pathlib import Path

def safe_target(root: Path, relative: str) -> Path:
    p = Path(relative)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise ValueError("Unsafe patch path")
    target = (root / p).resolve()
    if root.resolve() not in target.parents:
        raise ValueError("Patch path escapes workspace")
    return target
