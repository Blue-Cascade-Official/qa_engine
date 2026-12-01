import sqlite3, json
from datetime import datetime, timezone
from .config import DB_PATH

def now():
    return datetime.now(timezone.utc).isoformat()

def connect():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    with connect() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS workflows (
          id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          source_type TEXT NOT NULL, source TEXT NOT NULL, branch TEXT,
          workspace TEXT NOT NULL, status TEXT NOT NULL, stage TEXT NOT NULL,
          attempts INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL DEFAULT '{}'
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id TEXT NOT NULL,
          created_at TEXT NOT NULL, event_type TEXT NOT NULL, message TEXT NOT NULL,
          payload TEXT NOT NULL DEFAULT '{}'
        )''')

def create_workflow(row):
    with connect() as c:
        c.execute("INSERT INTO workflows(id,created_at,updated_at,source_type,source,branch,workspace,status,stage,attempts,data) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
          (row["id"],now(),now(),row["source_type"],row["source"],row.get("branch"),row["workspace"],"created","created",0,"{}"))
    event(row["id"], "created", "Workflow created and repository copied.")

def get_workflow(wid):
    with connect() as c:
        r=c.execute("SELECT * FROM workflows WHERE id=?",(wid,)).fetchone()
    if not r: return None
    d=dict(r); d["data"]=json.loads(d["data"]); return d

def update(wid, **fields):
    allowed={"status","stage","attempts","data"}
    sets=[]; vals=[]
    for k,v in fields.items():
        if k not in allowed: continue
        sets.append(f"{k}=?"); vals.append(json.dumps(v) if k=="data" else v)
    sets.append("updated_at=?"); vals.append(now()); vals.append(wid)
    with connect() as c: c.execute(f"UPDATE workflows SET {','.join(sets)} WHERE id=?",vals)

def event(wid, typ, msg, payload=None):
    with connect() as c:
        c.execute("INSERT INTO events(workflow_id,created_at,event_type,message,payload) VALUES(?,?,?,?,?)",
                  (wid,now(),typ,msg,json.dumps(payload or {},default=str)))

def events(wid):
    with connect() as c:
        return [dict(x) for x in c.execute("SELECT * FROM events WHERE workflow_id=? ORDER BY id",(wid,))]
def list_workflows():
    with connect() as c:
        return [dict(x) for x in c.execute("SELECT id,created_at,updated_at,source_type,source,status,stage,attempts FROM workflows ORDER BY created_at DESC")]
