from pathlib import Path
from agents.safety import is_sensitive_file, redact_secrets

def test_env_files_are_sensitive():
    assert is_sensitive_file(Path(".env"))
    assert is_sensitive_file(Path(".env.production"))

def test_private_key_files_are_sensitive():
    assert is_sensitive_file(Path("server.pem"))
    assert is_sensitive_file(Path("id_rsa"))

def test_common_secrets_are_redacted():
    sample = 'OPENAI_API_KEY=sk-abcdefghijklmnop\nGITHUB_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz123456'
    redacted = redact_secrets(sample)
    assert "sk-abcdefghijklmnop" not in redacted
    assert "ghp_abcdefghijklmnopqrstuvwxyz123456" not in redacted
    assert "[REDACTED]" in redacted or "[REDACTED_OPENAI_KEY]" in redacted

def test_bearer_token_is_redacted():
    redacted = redact_secrets("Authorization: Bearer abcdefghijklmnop")
    assert "abcdefghijklmnop" not in redacted
