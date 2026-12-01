import uuid, json, re, difflib, shutil
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from . import db
from .config import WORKSPACE_DIR
from .repository import prepare
from .agents import qa, fix, build, testgen, retest, security
from .runner import run_command
from .util import security_scan
from .graph import workflow_graph

app=FastAPI(title="NEXUS QA",version="1.0.0")
STATIC=Path(__file__).resolve().parent/"static"
app.mount("/static",StaticFiles(directory=STATIC),name="static")
@app.on_event("startup")
def startup(): db.init_db()

class CreateRequest(BaseModel):
    source_type:str
    source:str
    branch:str|None="main"
class Approval(BaseModel):
    approved:bool
class CommandApproval(BaseModel):
    command:list[str]
class RetryRequest(BaseModel):
    approved:bool
def wf(wid):
    x=db.get_workflow(wid)
    if not x: raise HTTPException(404,"Workflow not found")
    return x
def save_data(w, **kw):
    d=w["data"]; d.update(kw); db.update(w["id"],data=d)
def stage(w, s, msg, status="waiting"):
    db.update(w["id"],stage=s,status=status); db.event(w["id"],s,msg)
def require(w, key):
    if not w["data"].get(key): raise HTTPException(409,f"Prerequisite missing: {key}")

@app.get("/",response_class=HTMLResponse)
def home(): return (STATIC/"index.html").read_text(encoding="utf-8")
@app.get("/api/health")
def health(): return {"ok":True,"langgraph_available":workflow_graph is not None}
@app.post("/api/workflows")
def create(req:CreateRequest):
    wid=str(uuid.uuid4())
    try: workspace=prepare(req.source_type,req.source,req.branch,wid)
    except Exception as e: shutil.rmtree(WORKSPACE_DIR/wid,ignore_errors=True); raise HTTPException(400,str(e))
    db.create_workflow({"id":wid,"source_type":req.source_type,"source":req.source,"branch":req.branch,"workspace":workspace})
    return wf(wid)
@app.get("/api/workflows")
def all_workflows(): return db.list_workflows()
@app.get("/api/workflows/{wid}")
def get(wid):
    w=wf(wid); w["events"]=db.events(wid); return w
@app.post("/api/workflows/{wid}/run-qa")
def run_qa(wid):
    w=wf(wid)
    try:
        result=qa.run(w["workspace"]); proposal=fix.run(w["workspace"],result)
    except Exception as e: db.event(wid,"agent_error",str(e)); raise HTTPException(500,str(e))
    save_data(w,qa_findings=result,fix_proposal=proposal,fix_approved=None)
    stage(w,"fix_approval","QA and Fix agents completed. Review proposed changes.")
    return {"qa_findings":result,"fix_proposal":proposal}
@app.post("/api/workflows/{wid}/approve-fix")
def approve_fix(wid,req:Approval):
    w=wf(wid); require(w,"fix_proposal")
    save_data(w,fix_approved=req.approved)
    if req.approved:
        patch=w["data"]["fix_proposal"]
        save_data(w,approved_patch_text=patch)
        stage(w,"patch_review","Fix proposal approved. Patch application requires a structured diff review.")
        return {"message":"Approval recorded. Review the diff and apply it through the patch endpoint.","patch":patch}
    stage(w,"fix_rejected","Fix proposal rejected. No files changed.","rejected")
    return {"message":"Fix rejected; no files changed."}
@app.post("/api/workflows/{wid}/apply-fix")
def apply_fix(wid):
    w=wf(wid); require(w,"fix_approved")
    if w["data"]["fix_approved"] is not True: raise HTTPException(409,"Fix not approved")
    patch=w["data"].get("approved_patch_text","")
    # LLM output is never blindly applied. Only standard unified diffs are accepted.
    if not patch.startswith("--- "): raise HTTPException(400,"Proposal is not a parseable unified diff. No files changed.")
    root=Path(w["workspace"]).resolve()
    lines=patch.splitlines()
    i=0; applied=[]
    while i<len(lines):
        if not lines[i].startswith("--- "): i+=1; continue
        if i+1>=len(lines) or not lines[i+1].startswith("+++ "): raise HTTPException(400,"Malformed diff")
        old=lines[i][4:].split("\t")[0]; new=lines[i+1][4:].split("\t")[0]
        rel=new if new!=" /dev/null" else old
        rel=rel.removeprefix("b/").removeprefix("a/")
        if rel.startswith("/") or ".." in Path(rel).parts: raise HTTPException(400,"Unsafe patch path")
        target=(root/rel).resolve()
        if root not in target.parents: raise HTTPException(400,"Patch escapes workspace")
        # Applying arbitrary unified diffs correctly requires a patch engine; refuse rather than corrupt source.
        raise HTTPException(501,"Patch application engine is not enabled in this build. Review and apply the approved diff manually.")
    return {"applied":applied}
@app.post("/api/workflows/{wid}/run-build")
def run_build(wid, req:CommandApproval):
    w=wf(wid)
    if w["data"].get("fix_approved") is False: raise HTTPException(409,"Fix was rejected")
    try: result=run_command(w["workspace"],req.command)
    except Exception as e: raise HTTPException(400,str(e))
    save_data(w,build_result=result,build_command=req.command)
    stage(w,"build_complete" if result["returncode"]==0 else "build_failed","Build command finished.", "completed" if result["returncode"]==0 else "failed")
    return result
@app.post("/api/workflows/{wid}/generate-tests")
def generate_tests(wid):
    w=wf(wid)
    if not w["data"].get("build_result") or w["data"]["build_result"].get("returncode")!=0: raise HTTPException(409,"A successful build is required first")
    try: proposal=testgen.run(w["workspace"],w["data"].get("qa_findings",""))
    except Exception as e: raise HTTPException(500,str(e))
    save_data(w,test_proposal=proposal,test_approved=None)
    stage(w,"test_approval","Test generation completed. Review the proposed tests.")
    return {"test_proposal":proposal}
@app.post("/api/workflows/{wid}/approve-tests")
def approve_tests(wid,req:Approval):
    w=wf(wid); require(w,"test_proposal")
    save_data(w,test_approved=req.approved)
    stage(w,"tests_approved" if req.approved else "tests_rejected","Test approval decision recorded.", "waiting" if req.approved else "rejected")
    return {"approved":req.approved}
@app.post("/api/workflows/{wid}/run-tests")
def run_tests(wid,req:CommandApproval):
    w=wf(wid)
    if w["data"].get("test_approved") is not True: raise HTTPException(409,"Tests require human approval")
    try: result=run_command(w["workspace"],req.command)
    except Exception as e: raise HTTPException(400,str(e))
    analysis=retest.run(json.dumps(result),w["data"].get("qa_findings",""))
    save_data(w,test_result=result,retest_analysis=analysis,test_command=req.command)
    if result["returncode"]==0:
        stage(w,"retest_passed","Approved tests passed.")
    else:
        stage(w,"retest_failed","Tests failed. Human may authorize a repair attempt.","failed")
    return {"execution":result,"analysis":analysis}
@app.post("/api/workflows/{wid}/retry-fix")
def retry_fix(wid,req:RetryRequest):
    w=wf(wid)
    if not req.approved: raise HTTPException(400,"Explicit approval is required")
    if w["attempts"]>=3: raise HTTPException(409,"Maximum of three repair attempts reached")
    if not w["data"].get("test_result") or w["data"]["test_result"].get("returncode")==0: raise HTTPException(409,"A failed test run is required")
    attempts=w["attempts"]+1; db.update(wid,attempts=attempts)
    try: proposal=fix.run(w["workspace"],w["data"].get("retest_analysis",""))
    except Exception as e: raise HTTPException(500,str(e))
    save_data(w,fix_proposal=proposal,fix_approved=None,repair_attempt=attempts)
    stage(w,"fix_approval",f"Repair attempt {attempts}/3 proposed. Human approval required.")
    return {"attempt":attempts,"proposal":proposal}
@app.post("/api/workflows/{wid}/run-security")
def run_security(wid):
    w=wf(wid)
    if not w["data"].get("test_result"): raise HTTPException(409,"Retesting must run before security review")
    scan=security_scan(w["workspace"])
    try: ai=security.run(w["workspace"],json.dumps(scan))
    except Exception as e: ai=f"AI security review unavailable: {e}"
    save_data(w,security_scan=scan,security_analysis=ai)
    stage(w,"complete","Security review completed. Final report is ready.","completed")
    return {"scan":scan,"analysis":ai}
@app.get("/api/workflows/{wid}/report")
def report(wid):
    w=wf(wid); return {"workflow_id":wid,"status":w["status"],"stage":w["stage"],"attempts":w["attempts"],"source":w["source"],"commit":w["data"].get("commit"),"evidence":w["data"],"events":db.events(wid)}
@app.get("/api/workflows/{wid}/report/download")
def download_report(wid):
    w=wf(wid); p=Path(w["workspace"])/"nexus-final-report.json"
    p.write_text(json.dumps(report(wid),indent=2,default=str),encoding="utf-8")
    return FileResponse(p,filename="nexus-final-report.json",media_type="application/json")
