from agents.base import BaseAgent

class BuildingAgent(BaseAgent):
    name = "building"
    prompt_file = "building.txt"
    model_env = "OPENAI_MODEL_BUILD"