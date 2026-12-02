"""Azure AI platform integration: authentication, clients, and telemetry.

This module owns the app-wide Azure integrations:

- Microsoft Entra authentication for Azure OpenAI.
- The OpenAI SDK client used by search and title generation.
- OpenTelemetry → Azure Monitor Application Insights tracing.

Microsoft Agent Framework emits native spans for agent, model, and tool
activity, so no framework-specific tracing bridge is required.
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import TYPE_CHECKING

import openai
from agent_framework.observability import create_resource, enable_instrumentation
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from azure.monitor.opentelemetry import configure_azure_monitor

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

_COGNITIVE_SERVICES_SCOPE = "https://cognitiveservices.azure.com/.default"
_OBSERVABILITY_STATE: dict[str, bool] = {"configured": False, "enabled": False}


@lru_cache(maxsize=1)
def get_credential() -> DefaultAzureCredential:
    """Return the process-wide non-interactive Azure credential.

    Returns:
        DefaultAzureCredential: Credential shared by storage, search, OpenAI,
            and telemetry clients.
    """
    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


@lru_cache(maxsize=1)
def _get_token_provider() -> Callable[[], str]:
    """Return a callable that supplies Azure OpenAI bearer tokens.

    Returns:
        Callable[[], str]: Token provider backed by the shared credential.
    """
    return get_bearer_token_provider(
        get_credential(),
        _COGNITIVE_SERVICES_SCOPE,
    )


def get_openai_client(endpoint: str | None = None) -> openai.OpenAI:
    """Return an Azure OpenAI client authenticated with Microsoft Entra ID.

    Args:
        endpoint: Azure OpenAI endpoint, including /openai/v1/ when applicable.

    Returns:
        openai.OpenAI: Client for chat, responses, and embeddings.
    """
    client_kwargs: dict[str, object] = {"api_key": _get_token_provider()}
    if endpoint:
        client_kwargs["base_url"] = endpoint
    return openai.OpenAI(**client_kwargs)


def _env_flag(name: str, *, default: bool = False) -> bool:
    """Read a boolean environment variable.

    Args:
        name: Environment variable name.
        default: Value to use when the variable is unset.

    Returns:
        bool: Parsed boolean value.
    """
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def traces_enabled() -> bool:
    """Return whether Azure Monitor trace export is active.

    Returns:
        bool: True when traces are being exported to Application Insights.
    """
    return _OBSERVABILITY_STATE["enabled"]


def setup_observability() -> bool:
    """Configure OpenTelemetry, Azure Monitor export, and MAF instrumentation.

    This is idempotent. It must be called before the FastAPI app is created
    when Application Insights HTTP/request spans are wanted.

    Returns:
        bool: True when Azure Monitor trace export is active.
    """
    if _OBSERVABILITY_STATE["configured"]:
        return _OBSERVABILITY_STATE["enabled"]

    _OBSERVABILITY_STATE["configured"] = True
    logging.getLogger("azure.monitor.opentelemetry.exporter").setLevel(
        logging.WARNING,
    )

    os.environ.setdefault("OTEL_SERVICE_NAME", "taic-smart-assistant")
    os.environ.setdefault(
        "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT",
        "true",
    )

    if _env_flag("OTEL_SDK_DISABLED"):
        logger.info("OpenTelemetry is disabled by OTEL_SDK_DISABLED")
        return False

    connection_string = os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "").strip()
    if not connection_string:
        logger.warning(
            "APPLICATIONINSIGHTS_CONNECTION_STRING is not set; "
            "agent traces will not be exported",
        )
        return False

    try:
        configure_azure_monitor(
            connection_string=connection_string,
            resource=create_resource(),
            enable_live_metrics=True,
        )
        enable_instrumentation(enable_sensitive_data=True)
    except Exception:
        logger.exception(
            "Failed to configure Azure Monitor; agent traces are disabled",
        )
        return False

    _OBSERVABILITY_STATE["enabled"] = True
    logger.info("Azure Monitor observability enabled (full content capture)")
    return True
