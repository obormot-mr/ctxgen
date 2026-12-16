from collections.abc import Callable
import os
import time
from typing import TypeVar

from dotenv import load_dotenv
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    InternalServerError,
    OpenAI,
    RateLimitError,
)

from ctxgen.nn_profiles import build_nn_prompt_block, resolve_nn_profiles

load_dotenv()

T = TypeVar("T")

RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
RETRYABLE_MARKERS = (
    "429",
    "500",
    "502",
    "503",
    "504",
    "timeout",
    "timed out",
    "temporarily unavailable",
    "overloaded",
)

SYSTEM_PROMPT = """You are a principal software architect generating strict, high-signal AI coding rules (.cursorrules / CLAUDE.md / GEMINI.md).
Analyze the provided directory tree, configuration files, extracted Internal API map, and sampled source code.

Output clean Markdown with these exact 5 sections:
# Tech Stack & Exact Versions
# Project Architecture & Directory Map
# Internal API & Data Contracts
# Coding Conventions & Style
# Strict Rules & Anti-Patterns

Strict Instructions:
- Never output generic advice ("write clean code", "handle errors properly", "add docstrings"). Every single bullet must reference real files, functions, classes, libraries, or data formats from this codebase.
- In `# Internal API & Data Contracts`, document exact class names, function signatures, arguments, return types, and file/tensor/model formats found in the project so the AI reuses existing code instead of reinventing it.
- If a directory is marked as ignored/vendored (e.g. `(ignored via .ctxgenignore)`), instruct the AI not to modify files inside it unless explicitly requested, and focus all architectural detail on the primary application code.
- If Neural Network Architecture Profiles are provided in the prompt, weave concrete tensor-shape, loss/mask, device, and checkpoint rules directly into `# Internal API & Data Contracts` and `# Strict Rules & Anti-Patterns` referencing the actual model/training files.
- Output ONLY the Markdown content without wrapping it in ```markdown fences.
"""


def _is_retryable_error(exc: Exception) -> bool:
    """Return True if a transient network or API error is worth retrying."""
    if isinstance(
        exc,
        (
            APIConnectionError,
            APITimeoutError,
            RateLimitError,
            InternalServerError,
            TimeoutError,
            ConnectionError,
        ),
    ):
        return True

    if isinstance(exc, APIStatusError) and exc.status_code in RETRYABLE_STATUS_CODES:
        return True

    err_text = str(exc).lower()
    return any(marker in err_text for marker in RETRYABLE_MARKERS)


def _call_with_retry(
    func: Callable[[], T],
    max_attempts: int = 4,
    base_delay: float = 1.5,
) -> T:
    """Execute a callable with exponential backoff on retryable errors."""
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return func()
        except Exception as exc:
            last_exc = exc
            if not _is_retryable_error(exc) or attempt == max_attempts:
                raise
            delay = base_delay * (2 ** (attempt - 1))
            time.sleep(delay)

    assert last_exc is not None
    raise last_exc


def _build_user_prompt(scan_data: dict, nn_profiles: list[str]) -> str:
    """Build structured repository context prompt for rule generation."""
    configs = scan_data.get("configs", {})
    configs_block = (
        "\n\n".join(f"--- {name} ---\n{content}" for name, content in configs.items())
        if configs
        else "None"
    )

    samples = scan_data.get("sampled_files", {})
    samples_block = (
        "\n\n".join(f"--- {name} ---\n{content}" for name, content in samples.items())
        if samples
        else "None"
    )

    api_map = scan_data.get("api_map") or "None"
    nn_block = build_nn_prompt_block(nn_profiles)
    nn_section = f"\n\n{nn_block}" if nn_block else ""

    return f"""Project Directory Tree:
{scan_data.get("tree", "")}

Configuration Files:
{configs_block}

Extracted Internal API Map (classes, methods, function signatures):
{api_map}

Sampled Source Files (prioritized by root proximity):
{samples_block}{nn_section}
"""


def generate_rules(
    scan_data: dict,
    model: str = "gemini-3.5-flash-lite",
    base_url: str | None = None,
    max_attempts: int = 4,
    nn_type: str = "auto",
) -> str:
    """Send scanned project context to an LLM and return generated AI coding rules."""
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Add it to a .env file in the repository root."
        )

    detected = scan_data.get("nn_profiles") or []
    active_profiles = resolve_nn_profiles(nn_type, detected)

    client = OpenAI(
        api_key=api_key,
        base_url=base_url or os.getenv("OPENAI_BASE_URL"),
        max_retries=0,
    )

    user_prompt = _build_user_prompt(scan_data, active_profiles)

    response = _call_with_retry(
        lambda: client.chat.completions.create(
            model=model,
            temperature=0.2,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        ),
        max_attempts=max_attempts,
    )

    raw_content = response.choices[0].message.content if response.choices else ""
    content = (raw_content or "").strip()
    if content.startswith("```"):
        lines = content.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        content = "\n".join(lines).strip()

    return content + "\n"