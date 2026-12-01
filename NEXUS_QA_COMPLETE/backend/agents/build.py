from ..llm import ask
from .prompts import load
from ..util import repo_context
def run(path):
    return ask("BUILD",load("build"),"Identify the likely build command from project files. Return JSON with command as an array of strings, explanation, and risks. Only choose from python -m compileall ., npm run build, npm run, dotnet build, mvn package, gradle build, or cargo build when project evidence supports it.\n"+repo_context(path))
