from agents.base import BaseAgent

class FixPlanningAgent(BaseAgent):
    name = "fix_planning"
    prompt_file = "fix_planning.txt"
    model_env = "OPENAI_MODEL_FIX"