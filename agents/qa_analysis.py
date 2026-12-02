from agents.base import BaseAgent

class QAAnalysisAgent(BaseAgent):
    name = "qa_analysis"
    prompt_file = "qa_analysis.txt"
    model_env = "OPENAI_MODEL_QA"