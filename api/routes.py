
import asyncio
import uuid
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse, HTMLResponse
from sqlalchemy import select

from database.session import AsyncSessionLocal
from database.models import Workflow, Approval, CodeChange
from schemas.api import WorkflowCreate, ApprovalRequest
from services.workflow import execute_workflow, resume_workflow
from services.events import get_events

router = APIRouter()
tasks = {}
SSE_HEARTBEAT_INTERVAL = 15


@router.post("/workflows")
async def start_workflow(body: WorkflowCreate):
    wid = str(uuid.uuid4())

    async with AsyncSessionLocal() as s:
        s.add(
            Workflow(
                id=wid,
                repository_url=str(body.repository_url),
                status="running"
            )
        )
        await s.commit()

    tasks[wid] = asyncio.create_task(
        execute_workflow(wid, str(body.repository_url))
    )

    return {
        "workflow_id": wid,
        "status": "running",
    }


@router.get("/workflows/{workflow_id}")
async def workflow_status(
    workflow_id: str,
):
    async with AsyncSessionLocal() as s:
        wf = await s.get(Workflow, workflow_id)

        if not wf:
            raise HTTPException(404, "Workflow not found")

        return {
            "id": wf.id,
            "repository_url": wf.repository_url,
            "status": wf.status,
            "current_stage": wf.current_stage,
            "created_at": wf.created_at.isoformat(),
            "report": wf.report
        }


@router.get("/workflows/{workflow_id}/events")
async def stream_events(
    workflow_id: str,
    request: Request,
):
    try:
        initial_cursor = max(
            0,
            int(request.headers.get("last-event-id", "0")),
        )
    except ValueError:
        initial_cursor = 0

    async def stream():
        cursor = initial_cursor
        last_heartbeat = asyncio.get_running_loop().time()

        while True:
            events = await get_events(workflow_id, cursor)

            for e in events:
                cursor = e["id"]
                yield (
                    f"id: {cursor}\n"
                    f"event: workflow\n"
                    f"data: {json.dumps(e)}\n\n"
                )

            async with AsyncSessionLocal() as s:
                wf = await s.get(Workflow, workflow_id)

                if not wf or wf.status in ("completed", "failed"):
                    break

            now = asyncio.get_running_loop().time()
            if now - last_heartbeat >= SSE_HEARTBEAT_INTERVAL:
                yield ": keep-alive\n\n"
                last_heartbeat = now

            await asyncio.sleep(1)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no"
        }
    )


@router.get("/workflows/{workflow_id}/report")
async def report(
    workflow_id: str,
    format: str = "json",
):
    async with AsyncSessionLocal() as s:
        wf = await s.get(Workflow, workflow_id)

        if not wf:
            raise HTTPException(404, "Workflow not found")

        data = wf.report or {}

    if format == "html":
        body = (
            "<h1>QA ENGINE Report</h1><pre>"
            + json.dumps(data, indent=2)
                .replace("&", "&amp;")
                .replace("<", "&lt;")
            + "</pre>"
        )

        return HTMLResponse(
            body,
            headers={
                "Content-Disposition":
                f'attachment; filename="{workflow_id}.html"'
            }
        )

    return data


@router.get("/workflows/{workflow_id}/diffs")
async def diffs(
    workflow_id: str,
):
    async with AsyncSessionLocal() as s:
        rows = (
            await s.scalars(
                select(CodeChange).where(
                    CodeChange.workflow_id == workflow_id
                )
            )
        ).all()

        return [
            {
                "fix_id": r.fix_id,
                "file_path": r.file_path,
                "diff": r.diff,
                "applied": r.applied
            }
            for r in rows
        ]


@router.post("/workflows/{workflow_id}/approvals")
async def save_approvals(
    workflow_id: str,
    body: ApprovalRequest,
):
    async with AsyncSessionLocal() as s:
        wf = await s.get(Workflow, workflow_id)

        if not wf or wf.status != "awaiting_approval":
            raise HTTPException(
                409, "Workflow is not awaiting approval"
            )

        known = {
            f.get("id")
            for f in (wf.report or {}).get("fixes", [])
        }

        for d in body.decisions:
            if d.fix_id not in known:
                raise HTTPException(
                    400, f"Unknown fix id: {d.fix_id}"
                )

            old = await s.scalar(
                select(Approval).where(
                    Approval.workflow_id == workflow_id,
                    Approval.fix_id == d.fix_id
                )
            )

            if old:
                old.approved = d.approved
                old.rationale = d.rationale
            else:
                s.add(
                    Approval(
                        workflow_id=workflow_id,
                        fix_id=d.fix_id,
                        approved=d.approved,
                        rationale=d.rationale
                    )
                )

        await s.commit()

    return {"saved": len(body.decisions)}


@router.post("/workflows/{workflow_id}/resume")
async def resume(
    workflow_id: str,
):
    async with AsyncSessionLocal() as s:
        wf = await s.get(Workflow, workflow_id)

        if not wf or wf.status != "awaiting_approval":
            raise HTTPException(
                409, "Workflow is not awaiting approval"
            )

        known = {
            f.get("id")
            for f in (wf.report or {}).get("fixes", [])
        }

        approvals = (
            await s.scalars(
                select(Approval).where(
                    Approval.workflow_id == workflow_id
                )
            )
        ).all()

        decided = {a.fix_id for a in approvals}

        if known - decided:
            raise HTTPException(
                400,
                "Every proposed fix must be approved or rejected before resuming"
            )

        wf.status = "running"
        await s.commit()

    tasks[workflow_id] = asyncio.create_task(
        resume_workflow(workflow_id)
    )

    return {"status": "resumed"}
