from ..llm import ask
from .prompts import load
from ..util import repo_context
def run(path, scan):
    return ask("SECURITY",load("security"),"Review the repository summary and deterministic scan results. Do not claim a vulnerability without evidence.\nSCAN:\n"+scan+"\nREPOSITORY:\n"+repo_context(path))
