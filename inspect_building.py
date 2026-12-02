
import asyncio
import json

from sqlalchemy import select
from database.session import AsyncSessionLocal
from database.models import AgentExecution

async def main():
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(AgentExecution).where(
                AgentExecution.id == 39
            )
        )

        execution = result.scalar_one_or_none()

        if execution is None:
            print("Execution 39 not found")
            return

        print("AGENT:", execution.agent)
        print("STATUS:", execution.status)
        print("OUTPUT:")
        print(json.dumps(
            execution.output,
            indent=2,
            ensure_ascii=False,
            default=str
        ))

asyncio.run(main())
