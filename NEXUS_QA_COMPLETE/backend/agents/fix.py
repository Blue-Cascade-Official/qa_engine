from ..llm import ask
from .prompts import load
from ..util import repo_context
def run(path, findings):
    return ask("FIX",load("fix"),"Based on these findings, propose minimal unified diff patches only. Do not claim changes were applied. Include rationale.\nFINDINGS:\n"+findings+"\nREPOSITORY:\n"+repo_context(path))
