import os, shutil, subprocess, zipfile, tempfile
from pathlib import Path
from .config import WORKSPACE_DIR, MAX_REPO_MB

IGNORE={".git",".venv","venv","node_modules","__pycache__",".pytest_cache","dist","build"}

def _copy_tree(src: Path, dst: Path):
    total=0
    for base, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in IGNORE]
        rel=Path(base).relative_to(src); target=dst/rel; target.mkdir(parents=True,exist_ok=True)
        for name in files:
            p=Path(base)/name
            try:
                if p.is_symlink(): continue
                size=p.stat().st_size; total += size
                if total > MAX_REPO_MB*1024*1024: raise ValueError(f"Repository exceeds {MAX_REPO_MB} MB limit")
                if size > 2*1024*1024: continue
                shutil.copy2(p,target/name)
            except OSError: continue

def prepare(source_type, source, branch, wid):
    dest=(WORKSPACE_DIR/wid).resolve()
    if dest.exists(): shutil.rmtree(dest)
    dest.mkdir(parents=True)
    if source_type=="local":
        src=Path(source).expanduser().resolve()
        if not src.is_dir(): raise ValueError("Local repository folder does not exist")
        if src == dest or dest in src.parents: raise ValueError("Invalid repository/workspace path")
        _copy_tree(src,dest)
    elif source_type=="github":
        if not source.startswith(("https://github.com/","https://www.github.com/")): raise ValueError("Only https://github.com URLs are accepted")
        token=os.getenv("GITHUB_TOKEN","")
        url=source.rstrip("/")
        if url.endswith(".git"): url=url[:-4]
        if token:
            url=url.replace("https://",f"https://{token}:x-oauth-basic@",1)
        cmd=["git","clone","--depth","1","--branch",branch or "main",url+".git",str(dest)]
        r=subprocess.run(cmd,capture_output=True,text=True,timeout=180)
        if r.returncode: raise RuntimeError((r.stderr or r.stdout)[-4000:])
        shutil.rmtree(dest/".git",ignore_errors=True)
    else: raise ValueError("source_type must be github or local")
    return str(dest)
