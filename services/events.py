
from datetime import datetime, timezone

from sqlalchemy import select

from database.session import AsyncSessionLocal
from database.models import WorkflowEvent, Workflow


async def emit(
    workflow_id,
    stage,
    message,
    level="info",
    payload=None
):
    async with AsyncSessionLocal() as s:
        event = WorkflowEvent(
            workflow_id=workflow_id,
            stage=stage,
            message=message,
            level=level,
            payload=payload or {}
        )

        s.add(event)

        wf = await s.get(Workflow, workflow_id)

        if wf:
            wf.current_stage = stage
            wf.updated_at = datetime.now(timezone.utc)

        await s.commit()


async def get_events(workflow_id, after=0):
    async with AsyncSessionLocal() as s:
        rows = (
            await s.scalars(
                select(WorkflowEvent)
                .where(
                    WorkflowEvent.workflow_id == workflow_id,
                    WorkflowEvent.id > after
                )
                .order_by(WorkflowEvent.id)
            )
        ).all()

        return [
            {
                "id": r.id,
                "stage": r.stage,
                "level": r.level,
                "message": r.message,
                "payload": r.payload,
                "created_at": r.created_at.isoformat()
            }
            for r in rows
        ]
