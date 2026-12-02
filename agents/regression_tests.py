from agents.base import BaseAgent


class RegressionTestAgent(BaseAgent):
    name = "regression_test_generation"
    prompt_file = "regression_tests.txt"
    model_env = "OPENAI_MODEL_RETEST"
