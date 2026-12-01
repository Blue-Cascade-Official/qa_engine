from ..llm import ask
from .prompts import load
from ..util import repo_context
def run(path, findings):
    return ask("TEST",load("test"),"Recommend tests and, where appropriate, generate test files as unified diff patches. Also return a proposed test command as a JSON argument array. Do not apply changes. Findings:\n"+findings+"\n"+repo_context(path))
