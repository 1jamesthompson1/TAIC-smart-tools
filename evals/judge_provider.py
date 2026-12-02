"""Promptfoo grading provider backed by the app's Azure OpenAI client.

Use this as the ``llm-rubric`` provider so evals use the same Entra ID
authentication as the app rather than a separate Azure API key.
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env", override=False)
os.environ.setdefault("OTEL_SDK_DISABLED", "true")


@lru_cache(maxsize=1)
def _get_client() -> Any:
    """Build the Azure OpenAI client once per process.

    Returns:
        openai.OpenAI: Client using the app's Entra ID authentication.
    """
    try:
        from backend.azure_ai import get_openai_client  # noqa: PLC0415
    except ImportError:
        # Older branches use capitalized module names.
        from backend.AzureAI import get_openai_client  # noqa: PLC0415

    return get_openai_client(os.getenv("AZURE_OPENAI_ENDPOINT"))


def call_api(prompt: str, options: dict, context: dict) -> dict[str, str]:  # noqa: ARG001
    """Send a grading prompt to Azure OpenAI.

    Args:
        prompt: Grading prompt from Promptfoo.
        options: Provider options (unused).
        context: Promptfoo test context (unused).

    Returns:
        dict: ``output`` grading text.
    """
    model = os.getenv("EVAL_JUDGE_MODEL") or os.getenv("OPENAI_MODEL")
    response = _get_client().responses.create(
        model=model,
        input=prompt,
        store=False,
    )
    return {"output": response.output_text}
