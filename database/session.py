
import os
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from database.models import Base

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "sqlite+aiosqlite:///./qa_engine.db"
)

engine = create_async_engine(
    DATABASE_URL,
    echo=False
)

# Enable SQLite foreign key constraints
if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine.sync_engine, "connect")
    def enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    expire_on_commit=False
)

async def init_db():
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS workflow_access"))
        await conn.run_sync(Base.metadata.create_all)
