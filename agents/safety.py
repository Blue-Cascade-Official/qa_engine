import re
from pathlib import Path

MAX_SCAN_FILE_BYTES = 1_000_000
MAX_SCAN_FILES = 3000

SENSITIVE_NAMES = {
    ".env", ".env.local", ".env.production", ".env.development",
    "secrets.json", "credentials.json", "id_rsa", "id_ed25519",
    "known_hosts", "keystore.jks"
}

SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keystore"}

_PATTERNS = [
    (re.compile(r'(?im)^(\s*(?:[A-Z0-9_.-]*(?:API_KEY|SECRET|PASSWORD|TOKEN|ACCESS_KEY|PRIVATE_KEY|CLIENT_SECRET))[A-Z0-9_.-]*\s*[:=]\s*)["\']?[^"\'\r\n]+["\']?'), r'\1[REDACTED]'),
    (re.compile(r'(?i)(authorization\s*:\s*bearer\s+)[A-Za-z0-9._~+/=-]+'), r'\1[REDACTED]'),
    (re.compile(r'(?i)\bsk-[A-Za-z0-9_-]{12,}\b'), '[REDACTED_OPENAI_KEY]'),
    (re.compile(r'\bgh[pousr]_[A-Za-z0-9_]{20,}\b'), '[REDACTED_GITHUB_TOKEN]'),
    (re.compile(r'\bAKIA[0-9A-Z]{16}\b'), '[REDACTED_AWS_KEY]'),
    (re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----'), '[REDACTED_PRIVATE_KEY]'),
]

def is_sensitive_file(path: Path) -> bool:
    name = path.name.lower()
    return (
        name in SENSITIVE_NAMES
        or name.startswith(".env.")
        or path.suffix.lower() in SENSITIVE_SUFFIXES
    )

def redact_secrets(text: str) -> str:
    result = text
    for pattern, replacement in _PATTERNS:
        result = pattern.sub(replacement, result)
    return result
