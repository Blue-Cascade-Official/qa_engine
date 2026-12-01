import subprocess, os, json, shlex
from pathlib import Path
from .config import COMMAND_TIMEOUT, MAX_OUTPUT_CHARS
# Deliberately narrow allowlist. Arguments are validated and no shell is used.
ALLOWED={
 "python": {"-m compileall .","-m pytest","-m pytest -q"},
 "py": {"-m compileall .","-m pytest","-m pytest -q"},
 "npm": {"run build","test","run"},
 "dotnet": {"build","test"},
 "mvn": {"package","test"},
 "gradle": {"build","test"},
 "cargo": {"build","test"},
}
def validate_command(command):
    if not isinstance(command,list) or not command or not all(isinstance(x,str) for x in command): raise ValueError("Command must be a non-empty JSON string array")
    exe=Path(command[0]).name.lower()
    if exe not in ALLOWED: raise ValueError("Executable is not allowlisted")
    tail=" ".join(command[1:])
    if tail not in ALLOWED[exe]: raise ValueError("Command arguments are not allowlisted")
    return command
def run_command(workspace, command):
    cmd=validate_command(command)
    cwd=Path(workspace).resolve()
    if not cwd.is_dir(): raise ValueError("Workspace missing")
    env={"PATH":os.environ.get("PATH",""),"SYSTEMROOT":os.environ.get("SYSTEMROOT",""),"WINDIR":os.environ.get("WINDIR",""),"HOME":str(cwd),"CI":"1"}
    try:
        p=subprocess.run(cmd,cwd=cwd,env=env,capture_output=True,text=True,timeout=COMMAND_TIMEOUT,shell=False)
        return {"command":cmd,"returncode":p.returncode,"stdout":p.stdout[-MAX_OUTPUT_CHARS:],"stderr":p.stderr[-MAX_OUTPUT_CHARS:],"timed_out":False}
    except subprocess.TimeoutExpired as e:
        return {"command":cmd,"returncode":None,"stdout":str(e.stdout or "")[-MAX_OUTPUT_CHARS:],"stderr":str(e.stderr or "")[-MAX_OUTPUT_CHARS:],"timed_out":True}
