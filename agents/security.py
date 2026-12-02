from agents.base import BaseAgent


class SecurityAgent(BaseAgent):
    name = "security"
    prompt_file = "security.txt"
    model_env = "OPENAI_MODEL_SECURITY"

    REQUIRED_TOP_LEVEL_KEYS = {
        "summary",
        "findings",
        "tools",
        "limitations",
    }

    REQUIRED_FINDING_KEYS = {
        "id",
        "severity",
        "title",
        "file",
        "line",
        "evidence",
        "impact",
        "recommendation",
    }

    REQUIRED_TOOL_KEYS = {
        "name",
        "status",
        "result",
    }

    VALID_SEVERITIES = {
        "Critical",
        "High",
        "Medium",
        "Low",
    }

    VALID_STATUSES = {
        "completed",
        "failed",
        "skipped",
        "unavailable",
    }

    def validate_response(self, data, scanner_results=None):
        """
        Validate the security analysis response.

        This method validates structure and consistency.
        It does not independently prove that findings are correct.
        """

        if not isinstance(data, dict):
            raise ValueError(
                "Security Agent response must be a JSON object."
            )

        missing_keys = self.REQUIRED_TOP_LEVEL_KEYS - set(data)

        if missing_keys:
            raise ValueError(
                f"Security Agent response is missing keys: "
                f"{sorted(missing_keys)}"
            )

        if not isinstance(data["summary"], str):
            raise ValueError("Security summary must be a string.")

        if not isinstance(data["findings"], list):
            raise ValueError("Security findings must be a list.")

        if not isinstance(data["tools"], list):
            raise ValueError("Security tools must be a list.")

        if not isinstance(data["limitations"], list):
            raise ValueError("Security limitations must be a list.")

        finding_ids = set()

        for index, finding in enumerate(data["findings"]):
            if not isinstance(finding, dict):
                raise ValueError(
                    f"Finding at index {index} must be an object."
                )

            missing = self.REQUIRED_FINDING_KEYS - set(finding)

            if missing:
                raise ValueError(
                    f"Finding {index} is missing keys: {sorted(missing)}"
                )

            if finding["severity"] not in self.VALID_SEVERITIES:
                raise ValueError(
                    f"Finding {index} has invalid severity."
                )

            if not isinstance(finding["id"], str) or not finding["id"]:
                raise ValueError(
                    f"Finding {index} has an invalid ID."
                )

            if finding["id"] in finding_ids:
                raise ValueError(
                    f"Duplicate security finding ID: {finding['id']}"
                )

            finding_ids.add(finding["id"])

            for field in (
                "title",
                "evidence",
                "impact",
                "recommendation",
            ):
                if not isinstance(finding[field], str) or not finding[field].strip():
                    raise ValueError(
                        f"Finding {index} has an invalid {field}."
                    )

            if finding["file"] is not None and not isinstance(
                finding["file"], str
            ):
                raise ValueError(
                    f"Finding {index} has an invalid file."
                )

            if finding["line"] is not None and (
                not isinstance(finding["line"], int)
                or isinstance(finding["line"], bool)
                or finding["line"] < 1
            ):
                raise ValueError(
                    f"Finding {index} has an invalid line number."
                )

        tool_names = set()

        for index, tool in enumerate(data["tools"]):
            if not isinstance(tool, dict):
                raise ValueError(
                    f"Tool at index {index} must be an object."
                )

            missing = self.REQUIRED_TOOL_KEYS - set(tool)

            if missing:
                raise ValueError(
                    f"Tool {index} is missing keys: {sorted(missing)}"
                )

            if not isinstance(tool["name"], str) or not tool["name"]:
                raise ValueError(
                    f"Tool {index} has an invalid name."
                )

            if tool["status"] not in self.VALID_STATUSES:
                raise ValueError(
                    f"Tool {index} has an invalid status."
                )

            if not isinstance(tool["result"], str):
                raise ValueError(
                    f"Tool {index} has an invalid result."
                )

            normalized_name = tool["name"].lower()

            if normalized_name in tool_names:
                raise ValueError(
                    f"Duplicate scanner entry: {tool['name']}"
                )

            tool_names.add(normalized_name)

        if not all(
            isinstance(item, str)
            for item in data["limitations"]
        ):
            raise ValueError(
                "Every limitation must be a string."
            )

        if scanner_results is not None:
            if not isinstance(scanner_results, dict):
                raise ValueError(
                    "Supplied scanner results must be an object."
                )

            for scanner_name in scanner_results:
                if scanner_name.lower() not in tool_names:
                    raise ValueError(
                        f"Scanner '{scanner_name}' is missing "
                        "from the Security Agent tools output."
                    )

        return data