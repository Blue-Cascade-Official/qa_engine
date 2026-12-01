import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("NEXUS_DATA_DIR", BASE_DIR / "data")).resolve()
WORKSPACE_DIR = Path(os.getenv("NEXUS_WORKSPACE_DIR", BASE_DIR / "workspaces")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "nexus.sqlite3"
MAX_REPO_MB = int(os.getenv("MAX_REPO_MB", "100"))
COMMAND_TIMEOUT = int(os.getenv("COMMAND_TIMEOUT_SECONDS", "300"))
MAX_OUTPUT_CHARS = int(os.getenv("MAX_OUTPUT_CHARS", "30000"))
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
