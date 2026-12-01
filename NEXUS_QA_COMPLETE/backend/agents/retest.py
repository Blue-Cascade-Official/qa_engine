from ..llm import ask
from .prompts import load
def run(results, findings):
    return ask("RETEST",load("retest"),"Analyze these actual command results against the QA findings. Distinguish confirmed failures from unverified concerns.\nRESULTS:\n"+results+"\nFINDINGS:\n"+findings)
