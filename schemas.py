
from typing import Literal, Optional

from pydantic import BaseModel, Field


class RunRequest(BaseModel):
    source_type: Literal["github", "local"] = "github"

    repository_url: Optional[str] = None
    local_path: Optional[str] = None

    branch: str = Field(
        default="main",
        min_length=1,
        max_length=200
    )


class ApprovalRequest(BaseModel):
    approved: bool
    comment: str = ""
