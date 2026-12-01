
import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(
    os.getenv("NEXUS_DATA_DIR", str(BASE_DIR / "data"))
).resolve()

WORKSPACE_DIR = Path(
    os.getenv("NEXUS_WORKSPACE_DIR", str(BASE_DIR / "workspaces"))
).resolve()

DB_PATH = DATA_DIR / "nexus.sqlite3"
CHECKPOINT_PATH = DATA_DIR / "checkpoints.sqlite"

OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5.5")

MAX_FIX_ATTEMPTS = max(
    1,
    min(int(os.getenv("NEXUS_MAX_FIX_ATTEMPTS", "3")), 3)
)

DOCKER_IMAGE = os.getenv(
    "NEXUS_DOCKER_IMAGE",
    "nexus-qa-runner:latest"
)

DOCKER_TIMEOUT = int(os.getenv("NEXUS_DOCKER_TIMEOUT", "300"))

MAX_REPO_MB = int(os.getenv("NEXUS_MAX_REPO_MB", "30"))

for path in (DATA_DIR, WORKSPACE_DIR):
    path.mkdir(parents=True, exist_ok=True)
