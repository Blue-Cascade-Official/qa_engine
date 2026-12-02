import os
import json
import re
from pathlib import Path

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage

load_dotenv()


class BaseAgent:
    name = "base"
    prompt_file = ""
    model_env = ""

    def __init__(self):
        prompt_path = (
            Path(__file__).resolve().parents[1]
            / "prompts"
            / self.prompt_file
        )

        if not prompt_path.exists():
            raise FileNotFoundError(
                f"Prompt file not found: {prompt_path}"
            )

        self.prompt = prompt_path.read_text(encoding="utf-8")

        self.model_name = os.getenv(
            self.model_env,
            os.getenv("OPENAI_MODEL", "gpt-5-mini")
        )

        api_key = os.getenv("OPENAI_API_KEY")

        if not api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is not configured."
            )

        self.llm = ChatOpenAI(
            model=self.model_name,
            api_key=api_key,
            max_completion_tokens=16000,
            temperature=0,
            model_kwargs={
                "response_format": {
                    "type": "json_object"
                }
            }
        )

    def _extract_json(self, content: str) -> dict:
        if not content:
            raise ValueError(
                "The LLM returned an empty response."
            )

        content = content.strip()

        content = re.sub(
            r"^```(?:json)?\s*",
            "",
            content,
            flags=re.IGNORECASE
        )

        content = re.sub(
            r"\s*```$",
            "",
            content
        )

        try:
            result = json.loads(content)

            if isinstance(result, dict):
                return result

        except json.JSONDecodeError:
            pass

        decoder = json.JSONDecoder()

        for index, character in enumerate(content):
            if character != "{":
                continue

            try:
                result, _ = decoder.raw_decode(
                    content[index:]
                )

                if isinstance(result, dict):
                    return result

            except json.JSONDecodeError:
                continue

        raise ValueError(
            "Could not extract a complete JSON object."
        )

    def _response_text(self, response) -> str:
        content = response.content

        if isinstance(content, str):
            return content

        if isinstance(content, list):
            parts = []

            for block in content:
                if isinstance(block, str):
                    parts.append(block)

                elif isinstance(block, dict):
                    text = block.get("text")

                    if text:
                        parts.append(text)

            return "\n".join(parts)

        return str(content)

    def _validate_result(
        self,
        result: dict,
        payload: dict
    ) -> dict:
        """
        Run subclass-specific response validation when available.

        Agents without validate_response() retain the normal
        BaseAgent behavior.
        """

        validator = getattr(
            self,
            "validate_response",
            None
        )

        if not callable(validator):
            return result

        scanner_results = None

        if isinstance(payload, dict):
            scanner_results = payload.get(
                "scanner_results"
            )

        validated = validator(
            result,
            scanner_results=scanner_results
        )

        if not isinstance(validated, dict):
            raise ValueError(
                f"{self.name} validation did not return a dictionary."
            )

        return validated

    async def run(self, payload: dict) -> dict:
        payload_text = json.dumps(
            payload,
            ensure_ascii=False,
            default=str
        )

        system_prompt = (
            self.prompt
            + "\n\nIMPORTANT OUTPUT RULES:\n"
            "1. Return exactly one valid JSON object.\n"
            "2. Do not use Markdown code fences.\n"
            "3. Do not include explanations outside JSON.\n"
            "4. Include every required field from the requested schema.\n"
            "5. Never leave strings, arrays, or objects incomplete.\n"
            "6. Keep the response concise but preserve important details.\n"
            "7. Do not invent findings, files, or code changes.\n"
        )

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=payload_text)
        ]

        response = await self.llm.ainvoke(messages)
        content = self._response_text(response)

        try:
            result = self._extract_json(content)

            return self._validate_result(
                result,
                payload
            )

        except ValueError as first_error:
            print(
                f"\n{self.name}: Invalid JSON or response structure. "
                "Attempting one recovery request..."
            )

        retry_messages = [
            SystemMessage(
                content=(
                    "You are a JSON response recovery assistant. "
                    "Return exactly one complete, valid JSON object. "
                    "Use the original task's required structure. "
                    "Do not use Markdown or explanations. "
                    "Preserve the original information. "
                    "Do not invent missing information. "
                    "Follow all required field names and value types."
                )
            ),
            HumanMessage(
                content=(
                    "Regenerate the response as a complete valid "
                    "JSON object that satisfies the original task.\n\n"
                    f"Original task:\n{payload_text[:12000]}\n\n"
                    f"Previous response:\n{content[:12000]}"
                )
            )
        ]

        retry_response = await self.llm.ainvoke(
            retry_messages
        )

        retry_content = self._response_text(
            retry_response
        )

        try:
            result = self._extract_json(
                retry_content
            )

            result = self._validate_result(
                result,
                payload
            )

            print(
                f"\n{self.name}: JSON and response validation "
                "successfully recovered."
            )

            return result

        except ValueError as recovery_error:
            raise ValueError(
                f"{self.name} returned an invalid response "
                "after two attempts.\n"
                f"Original error: {first_error}\n"
                f"Recovery error: {recovery_error}\n"
                f"First response: {content[:1500]}\n"
                f"Retry response: {retry_content[:1500]}"
            ) from recovery_error