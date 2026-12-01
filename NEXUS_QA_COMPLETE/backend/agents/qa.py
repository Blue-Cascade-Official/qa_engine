from ..llm import ask
from .prompts import load
from ..util import repo_context
def run(path):
    return ask("QA",load("qa"),"Inspect this repository. Return concise findings with severity, file paths and evidence, plus a proposed prioritized fix plan.\n\n"+repo_context(path))
