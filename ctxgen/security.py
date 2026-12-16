import re

REDACTED = "***REDACTED***"

PLACEHOLDERS = {
    "",
    "none",
    "null",
    "true",
    "false",
    "changeme",
    "your_key_here",
    "example",
    "todo",
    "xxx",
    "placeholder",
    REDACTED.lower(),
}

DIRECT_SECRET_PATTERNS: list[re.Pattern[str]] = [
    # Private key PEM blocks
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    # AWS Access Key
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    # GitHub tokens
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    # OpenAI / generic sk- keys
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    # Telegram Bot tokens
    re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"),
    # JWT tokens
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
]

# Quoted key-value assignments in code / JSON / TOML / YAML: key = "secret" or "key": "secret"
QUOTED_KV_SECRET_PATTERN = re.compile(
    r"""(?i)(?P<prefix>["']?[A-Z0-9_.-]*(?:secret|token|password|passwd|api_?key|private_?key|access_?key|auth_?key)[A-Z0-9_.-]*["']?\s*[:=]\s*)(?P<quote>["'])(?P<val>[^"'\\\n]{8,})(?P=quote)"""
)

# Unquoted UPPER_CASE assignments in .env-style lines
ENV_SECRET_PATTERN = re.compile(
    r"""(?m)^(?P<prefix>(?:export\s+)?[A-Z][A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|PASSWD|API_?KEY|PRIVATE_?KEY|ACCESS_?KEY|AUTH_?KEY)[A-Z0-9_]*\s*=\s*)(?P<val>[^\s#"']{8,})$"""
)


def _looks_like_non_secret(val: str) -> bool:
    """Filter out placeholders, strings with spaces, variable references, and code expressions."""
    low = val.lower().strip()
    if low in PLACEHOLDERS or len(val) < 8:
        return True
    if low.startswith(("your_", "changeme", "example_", "placeholder_")):
        return True
    if any(ch.isspace() for ch in val):
        return True
    if val.startswith(("$", "${", "os.", "env.", "config.", "settings.", "self.", "http://", "https://")):
        return True
    if any(ch in val for ch in ("(", ")", "[", "]", "{", "}")):
        return True
    return False


def redact_secrets(text: str) -> tuple[str, int]:
    """Mask detected secrets with ***REDACTED*** and return (redacted_text, replacement_count)."""
    if not text:
        return text, 0

    count = 0
    result = text

    for pattern in DIRECT_SECRET_PATTERNS:
        result, n = pattern.subn(REDACTED, result)
        count += n

    def _replace_quoted(match: re.Match[str]) -> str:
        nonlocal count
        val = match.group("val")
        if _looks_like_non_secret(val):
            return match.group(0)
        count += 1
        quote = match.group("quote")
        return f"{match.group('prefix')}{quote}{REDACTED}{quote}"

    def _replace_env(match: re.Match[str]) -> str:
        nonlocal count
        val = match.group("val")
        if _looks_like_non_secret(val):
            return match.group(0)
        count += 1
        return f"{match.group('prefix')}{REDACTED}"

    result = QUOTED_KV_SECRET_PATTERN.sub(_replace_quoted, result)
    result = ENV_SECRET_PATTERN.sub(_replace_env, result)
    return result, count