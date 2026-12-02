from pydantic import BaseModel, HttpUrl, Field
class WorkflowCreate(BaseModel):
    repository_url: HttpUrl
class FixDecision(BaseModel):
    fix_id: str
    approved: bool
    rationale: str = ""
class ApprovalRequest(BaseModel):
    decisions: list[FixDecision] = Field(min_length=1)
