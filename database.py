
import sqlite3
import json

from datetime import datetime, timezone
from contextlib import closing

from config import DB_PATH


# ============================================================
# TIME
# ============================================================

def now():
    return datetime.now(timezone.utc).isoformat()


# ============================================================
# DATABASE CONNECTION
# ============================================================

def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(
        str(DB_PATH),
        timeout=30,
        check_same_thread=False,
    )

    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 30000")

    return con


# ============================================================
# SERIALIZATION
# ============================================================

def serialize(value):
    if isinstance(value, str):
        return value

    return json.dumps(
        value,
        ensure_ascii=False,
        default=str,
    )


def deserialize(value, fallback=None):
    if value is None:
        return fallback

    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


# ============================================================
# INITIALIZE DATABASE
# ============================================================

def init_db():
    with closing(connect()) as c:
        with c:
            c.execute("""
                CREATE TABLE IF NOT EXISTS workflows (
                    id TEXT PRIMARY KEY,
                    repository_url TEXT NOT NULL,
                    branch TEXT,
                    status TEXT NOT NULL,
                    state_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

            c.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workflow_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    created_at TEXT NOT NULL,

                    FOREIGN KEY(workflow_id)
                        REFERENCES workflows(id)
                        ON DELETE CASCADE
                )
            """)

            c.execute("""
                CREATE INDEX IF NOT EXISTS idx_events_workflow
                ON events(workflow_id, id)
            """)

            c.execute("""
                CREATE INDEX IF NOT EXISTS idx_workflows_status
                ON workflows(status)
            """)

            c.execute("""
                CREATE INDEX IF NOT EXISTS idx_workflows_created
                ON workflows(created_at)
            """)


# ============================================================
# CREATE WORKFLOW
# ============================================================

def create_workflow(
    wid,
    url,
    branch="main",
    source_type="github",
    local_path=None,
):
    timestamp = now()

    initial_state = {
        "source_type": source_type,
        "repository_url": (
            url if source_type == "github" else None
        ),
        "local_path": local_path,
        "branch": branch,
        "status": "queued",
    }

    with closing(connect()) as c:
        with c:
            c.execute(
                """
                INSERT INTO workflows (
                    id,
                    repository_url,
                    branch,
                    status,
                    state_json,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wid,
                    url or local_path or "",
                    branch,
                    "queued",
                    serialize(initial_state),
                    timestamp,
                    timestamp,
                ),
            )

    add_event(
        wid,
        "queued",
        "Workflow created",
        {
            "source_type": source_type,
            "repository": url or local_path,
            "branch": branch,
        },
    )


# ============================================================
# UPDATE WORKFLOW
# ============================================================

def update_workflow(wid, status, state=None):
    with closing(connect()) as c:
        with c:
            if state is None:
                cursor = c.execute(
                    """
                    UPDATE workflows
                    SET status = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (status, now(), wid),
                )

            else:
                cursor = c.execute(
                    """
                    UPDATE workflows
                    SET status = ?,
                        state_json = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        status,
                        serialize(state),
                        now(),
                        wid,
                    ),
                )

            if cursor.rowcount == 0:
                raise ValueError(
                    f"Workflow not found: {wid}"
                )


# ============================================================
# ATOMIC APPROVAL CLAIM
# ============================================================

def claim_approval(wid):
    with closing(connect()) as c:
        with c:
            cursor = c.execute(
                """
                UPDATE workflows
                SET status = 'resuming',
                    updated_at = ?
                WHERE id = ?
                  AND status = 'awaiting_approval'
                """,
                (now(), wid),
            )

            return cursor.rowcount == 1


# ============================================================
# GET ONE WORKFLOW
# ============================================================

def get_workflow(wid):
    with closing(connect()) as c:
        row = c.execute(
            """
            SELECT *
            FROM workflows
            WHERE id = ?
            """,
            (wid,),
        ).fetchone()

        if not row:
            return None

        result = dict(row)

        result["state_json"] = deserialize(
            result.get("state_json"),
            {},
        )

        return result


# ============================================================
# LIST WORKFLOWS
# ============================================================

def list_workflows():
    with closing(connect()) as c:
        rows = c.execute(
            """
            SELECT
                id,
                repository_url,
                branch,
                status,
                state_json,
                created_at,
                updated_at
            FROM workflows
            ORDER BY created_at DESC
            """
        ).fetchall()

        results = []

        for row in rows:
            item = dict(row)

            item["state_json"] = deserialize(
                item.get("state_json"),
                {},
            )

            results.append(item)

        return results


# ============================================================
# ADD WORKFLOW EVENT
# ============================================================

def add_event(wid, event, message="", detail=None):
    """
    Supports both formats:

    add_event(wid, event, detail)
    add_event(wid, event, message, detail)
    """

    if detail is None:
        payload = message
    else:
        payload = {
            "message": message,
            "detail": detail,
        }

    detail_text = serialize(payload)[:12000]

    with closing(connect()) as c:
        with c:
            c.execute(
                """
                INSERT INTO events (
                    workflow_id,
                    event,
                    detail,
                    created_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    wid,
                    event,
                    detail_text,
                    now(),
                ),
            )


# ============================================================
# GET WORKFLOW EVENTS
# ============================================================

def get_events(wid):
    with closing(connect()) as c:
        rows = c.execute(
            """
            SELECT
                id,
                workflow_id,
                event,
                detail,
                created_at
            FROM events
            WHERE workflow_id = ?
            ORDER BY id ASC
            """,
            (wid,),
        ).fetchall()

        results = []

        for row in rows:
            item = dict(row)

            item["detail"] = deserialize(
                item.get("detail"),
                item.get("detail"),
            )

            results.append(item)

        return results


# ============================================================
# WORKFLOW COUNTS
# ============================================================

def get_workflow_counts():
    with closing(connect()) as c:
        rows = c.execute(
            """
            SELECT status, COUNT(*) AS total
            FROM workflows
            GROUP BY status
            """
        ).fetchall()

        return {
            row["status"]: row["total"]
            for row in rows
        }


# ============================================================
# DELETE WORKFLOW
# ============================================================

def delete_workflow(wid):
    with closing(connect()) as c:
        with c:
            cursor = c.execute(
                """
                DELETE FROM workflows
                WHERE id = ?
                """,
                (wid,),
            )

            return cursor.rowcount == 1
