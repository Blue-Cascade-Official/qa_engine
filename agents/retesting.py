from agents.base import BaseAgent

class RetestingAgent(BaseAgent):
    name = "retesting"
    prompt_file = "retesting.txt"
    model_env = "OPENAI_MODEL_RETEST"