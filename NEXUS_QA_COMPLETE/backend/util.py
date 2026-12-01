import os, re
from pathlib import Path
from .config import MAX_OUTPUT_CHARS
SENSITIVE=re.compile(r'(?i)(api[_-]?key|secret|password|token)\s*[:=]\s*([\"\']?)[^\s\"\']+')
SKIP={".git",".venv","venv","node_modules","__pycache__","dist","build"}
def redact(s): return SENSITIVE.sub(lambda m:m.group(1)+"=<REDACTED>",s)
def repo_context(path, max_files=80):
    root=Path(path); chunks=[]; count=0
    for base,dirs,files in os.walk(root):
        dirs[:]=[d for d in dirs if d not in SKIP]
        for f in files:
            p=Path(base)/f
            try:
                if p.stat().st_size>30000: continue
                text=p.read_text(encoding="utf-8",errors="ignore")
                if not text.strip(): continue
                chunks.append(f"\\n### {p.relative_to(root)}\\n"+redact(text[:5000]))
                count+=1
                if count>=max_files: break
            except OSError: pass
        if count>=max_files: break
    return ("".join(chunks) or "No readable source files found.")[:MAX_OUTPUT_CHARS]
def security_scan(path):
    root=Path(path); findings=[]
    secret_re=re.compile(r'(?i)(api[_-]?key|secret|password|token)\s*[:=]\s*[\"\'][^\"\']{8,}[\"\']')
    dangerous=["eval(","exec(","subprocess.Popen(","shell=True","pickle.loads("]
    for base,dirs,files in os.walk(root):
        dirs[:]=[d for d in dirs if d not in SKIP]
        for name in files:
            p=Path(base)/name
            try:
                if p.stat().st_size>200000: continue
                txt=p.read_text(encoding="utf-8",errors="ignore")
                for i,line in enumerate(txt.splitlines(),1):
                    if secret_re.search(line): findings.append({"severity":"high","file":str(p.relative_to(root)),"line":i,"type":"possible_secret","evidence":"Potential hard-coded credential (value redacted)."})
                    for pattern in dangerous:
                        if pattern in line: findings.append({"severity":"medium","file":str(p.relative_to(root)),"line":i,"type":"dangerous_pattern","evidence":f"Contains {pattern}"})
            except OSError: pass
    return findings
