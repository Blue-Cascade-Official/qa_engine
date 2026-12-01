
import json
import uuid
import logging

from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from database import (
    init_db,
    create_workflow,
    get_workflow,
    list_workflows,
    get_events,
    claim_approval,
    delete_workflow,
)

from schemas import RunRequest, ApprovalRequest

from graph import (
    start_workflow,
    resume_workflow,
    workflow_snapshot,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("nexus_qa")

app = FastAPI(
    title="NEXUS QA",
    description="AI-powered software quality assurance platform",
    version="2.3.0",
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
INDEX_FILE = STATIC_DIR / "index.html"

STATIC_DIR.mkdir(parents=True, exist_ok=True)

app.mount(
    "/static",
    StaticFiles(directory=str(STATIC_DIR)),
    name="static",
)


@app.on_event("startup")
def startup():
    init_db()
    logger.info("NEXUS QA started successfully.")


@app.get("/", response_class=HTMLResponse)
def dashboard():
    if not INDEX_FILE.is_file():
        raise HTTPException(
            status_code=404,
            detail="Dashboard index.html was not found.",
        )

    return HTMLResponse(
        INDEX_FILE.read_text(encoding="utf-8")
    )


@app.get("/api/health")
def health():
    return {
        "success": True,
        "status": "online",
        "application": "NEXUS QA",
        "version": app.version,
        "repository_support": ["github", "local"],
        "dashboard_exists": INDEX_FILE.is_file(),
    }


def validate_repository(req: RunRequest):

    if req.source_type == "github":

        if not req.repository_url:
            raise HTTPException(
                status_code=400,
                detail="GitHub repository URL is required.",
            )

        try:
            parsed = urlparse(req.repository_url.strip())
            port = parsed.port
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Invalid GitHub repository URL.",
            )

        if (
            parsed.scheme not in ("http", "https")
            or parsed.hostname not in ("github.com", "www.github.com")
            or parsed.username
            or parsed.password
            or port not in (None, 80, 443)
            or parsed.query
            or parsed.fragment
        ):
            raise HTTPException(
                status_code=400,
                detail="Invalid GitHub repository URL.",
            )

        parts = [
            part for part in parsed.path.strip("/").split("/") if part
        ]

        if len(parts) != 2:
            raise HTTPException(
                status_code=400,
                detail="URL must contain owner and repository.",
            )

        owner, repository = parts

        if repository.endswith(".git"):
            repository = repository[:-4]

        if not owner or not repository:
            raise HTTPException(
                status_code=400,
                detail="Invalid GitHub repository URL.",
            )

        return f"https://github.com/{owner}/{repository}.git"

    if req.source_type == "local":

        if not req.local_path:
            raise HTTPException(
                status_code=400,
                detail="Local repository path is required.",
            )

        try:
            local_path = Path(req.local_path).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            raise HTTPException(
                status_code=400,
                detail="The specified local folder does not exist.",
            )

        if not local_path.is_dir():
            raise HTTPException(
                status_code=400,
                detail="The selected path is not a directory.",
            )

        return str(local_path)

    raise HTTPException(
        status_code=400,
        detail="Unsupported repository source type.",
    )


@app.post("/api/workflows")
def create(req: RunRequest, background: BackgroundTasks):

    repository_ref = validate_repository(req)
    workflow_id = str(uuid.uuid4())

    source_type = req.source_type
    local_path = repository_ref if source_type == "local" else None
    github_url = repository_ref if source_type == "github" else None

    try:
        create_workflow(
            workflow_id,
            github_url or local_path,
            req.branch,
            source_type=source_type,
            local_path=local_path,
        )

        background.add_task(
            start_workflow,
            workflow_id,
            repository_ref,
            req.branch,
            source_type,
        )

    except Exception:
        logger.exception("Could not create workflow.")
        raise HTTPException(
            status_code=500,
            detail="Could not create workflow. Check server logs.",
        )

    return {
        "success": True,
        "message": "Workflow created successfully.",
        "workflow_id": workflow_id,
        "status": "queued",
        "source_type": source_type,
        "repository": repository_ref,
        "branch": req.branch,
    }


@app.get("/api/workflows")
def workflows():

    try:
        rows = list_workflows()
        return {
            "success": True,
            "total": len(rows),
            "workflows": rows,
        }

    except Exception:
        logger.exception("Could not list workflows.")
        raise HTTPException(
            status_code=500,
            detail="Could not load workflows.",
        )


@app.get("/api/workflows/{workflow_id}")
def workflow_details(workflow_id: str):

    workflow = get_workflow(workflow_id)

    if not workflow:
        raise HTTPException(
            status_code=404,
            detail="Workflow not found.",
        )

    try:
        snapshot = workflow_snapshot(workflow_id)

        return {
            "success": True,
            "workflow": workflow,
            "snapshot": snapshot,
            "events": get_events(workflow_id),
        }

    except Exception:
        logger.exception("Could not load workflow details.")
        raise HTTPException(
            status_code=500,
            detail="Could not load workflow details.",
        )


@app.post("/api/workflows/{workflow_id}/approval")
def approval(
    workflow_id: str,
    req: ApprovalRequest,
    background: BackgroundTasks,
):

    workflow = get_workflow(workflow_id)

    if not workflow:
        raise HTTPException(
            status_code=404,
            detail="Workflow not found.",
        )

    if workflow["status"] != "awaiting_approval":
        raise HTTPException(
            status_code=409,
            detail=f"Workflow is not waiting for approval. Current status: {workflow['status']}",
        )

    try:
        snapshot = workflow_snapshot(workflow_id)
    except Exception:
        logger.exception("Could not inspect approval state.")
        raise HTTPException(
            status_code=500,
            detail="Could not inspect approval state.",
        )

    if not snapshot.get("next"):
        raise HTTPException(
            status_code=409,
            detail="No pending approval checkpoint was found.",
        )

    if not claim_approval(workflow_id):
        raise HTTPException(
            status_code=409,
            detail="Approval has already been submitted.",
        )

    background.add_task(
        resume_workflow,
        workflow_id,
        req.approved,
        req.comment,
    )

    return {
        "success": True,
        "workflow_id": workflow_id,
        "approved": req.approved,
        "status": "resuming",
        "message": "Approval accepted." if req.approved else "Rejection accepted.",
    }


@app.get("/api/workflows/{workflow_id}/events")
def workflow_events(workflow_id: str):

    if not get_workflow(workflow_id):
        raise HTTPException(
            status_code=404,
            detail="Workflow not found.",
        )

    return {
        "success": True,
        "workflow_id": workflow_id,
        "events": get_events(workflow_id),
    }


@app.get("/api/workflows/{workflow_id}/report")
def workflow_report(workflow_id: str):

    workflow = get_workflow(workflow_id)

    if not workflow:
        raise HTTPException(
            status_code=404,
            detail="Workflow not found.",
        )

    state = workflow.get("state_json", {})

    if isinstance(state, str):
        try:
            state = json.loads(state)
        except json.JSONDecodeError:
            state = {}

    if not isinstance(state, dict):
        state = {}

    report = state.get("report")

    if not report:
        raise HTTPException(
            status_code=404,
            detail="Workflow report is not available yet.",
        )

    return {
        "success": True,
        "workflow_id": workflow_id,
        "report": report,
    }


@app.delete("/api/workflows/{workflow_id}")
def delete_workflow_endpoint(workflow_id: str):

    if not get_workflow(workflow_id):
        raise HTTPException(
            status_code=404,
            detail="Workflow not found.",
        )

    try:
        delete_workflow(workflow_id)
    except Exception:
        logger.exception("Could not delete workflow.")
        raise HTTPException(
            status_code=500,
            detail="Could not delete workflow.",
        )

    return {
        "success": True,
        "workflow_id": workflow_id,
        "message": "Workflow deleted.",
    }