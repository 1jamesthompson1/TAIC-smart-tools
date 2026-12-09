"""Main FastAPI application for TAIC Smart Tools.

Serves the unified React SPA, the SPA JSON/AG-UI API, the admin API, and
Microsoft Entra authentication from one FastAPI process.

The app is built by :func:`create_app`. Storage, the vector database, and the
assistant are initialized inside the FastAPI lifespan so importing the module
never performs network I/O.
"""

import asyncio
import logging
import os
import subprocess  # noqa: S404
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import dotenv
import uvicorn
from authlib.integrations.starlette_client import OAuth, OAuthError
from azure.data.tables import TableServiceClient
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from starlette.config import Config
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.staticfiles import StaticFiles
from starlette.status import HTTP_302_FOUND
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from backend import assistant, searching, storage
from backend.admin import api as admin_api
from backend.admin.service import UserIdentityError, current_admin, dev_email
from backend.azure_ai import setup_observability
from backend.version import (
    is_dev_mode,
    is_production,
    validate_environment,
)
from backend.web_api import NoStoreApiMiddleware, mount_web_api

# Structured logging: INFO for our code, WARNING for noisy deps.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
logging.getLogger("uvicorn.error").setLevel(logging.INFO)
logging.getLogger("azure.core.pipeline.policies.http_logging_policy").setLevel(
    logging.WARNING,
)
logging.getLogger("azure.core").setLevel(logging.WARNING)
logging.getLogger("azure.storage").setLevel(logging.WARNING)
logging.getLogger("azure.data.tables").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpx2").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
# AG-UI logs one INFO line per streamed event and warns for every client
# message it intentionally drops when snapshot persistence is active.
logging.getLogger("agent_framework").setLevel(logging.WARNING)
logging.getLogger("agent_framework_ag_ui._endpoint").setLevel(logging.WARNING)
logging.getLogger("agent_framework_ag_ui._run_common").setLevel(logging.ERROR)
logging.getLogger("backend.searching").setLevel(logging.INFO)
logging.getLogger("backend.assistant_tools").setLevel(logging.INFO)
logging.getLogger("backend.assistant").setLevel(logging.INFO)

# Never let a local .env override configuration injected by the platform.
dotenv.load_dotenv(override=False)
_log = logging.getLogger(__name__)

# Sessions expire after three days. Admin role or account changes are not
# revalidated during the session, so keep this window short.
SESSION_MAX_AGE_SECONDS = 3 * 24 * 60 * 60

FRONTEND_DIST = Path(__file__).parent / "frontend" / "dist"
SPA_INDEX = FRONTEND_DIST / "index.html"

_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https:; "
        "font-src 'self' data:; "
        "connect-src 'self'; "
        "frame-src 'self' data: blob:; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


@dataclass
class AppServices:
    """Long-lived services created once during application startup."""

    searching: searching.Searcher
    assistant: assistant.Assistant
    conversation_store: storage.ConversationMetadataStore
    knowledge_search_store: storage.KnowledgeSearchMetadataStore


def _startup_retry(description: str, operation):
    """Run startup infrastructure setup with bounded retries.

    Args:
        description: Human-readable operation name.
        operation: Zero-argument callable to execute.

    Returns:
        The operation result.
    """
    try:
        attempts = int(os.getenv("STARTUP_RETRY_ATTEMPTS", "5"))
    except ValueError:
        attempts = 5
    try:
        base_delay = float(os.getenv("STARTUP_RETRY_BASE_SECONDS", "2"))
    except ValueError:
        base_delay = 2.0
    retrying = retry(
        retry=retry_if_exception_type(Exception),
        stop=stop_after_attempt(max(1, attempts)),
        wait=wait_exponential_jitter(multiplier=base_delay, max=30),
        before_sleep=before_sleep_log(_log, logging.WARNING),
        reraise=True,
    )(operation)
    try:
        return retrying()
    except Exception as exc:
        msg = f"{description} failed after {max(1, attempts)} attempt(s): {exc}"
        raise RuntimeError(msg) from exc


def validate_runtime_config() -> None:
    """Enforce production safety settings before the app starts.

    APP_ENV must be explicitly set to a recognised value. Missing or unknown
    values, local/test environments on Azure, DEV in a deployed environment,
    and production without a stable SESSION_SECRET_KEY all refuse startup.

    Raises:
        RuntimeError: If a production safeguard or DEV switch rule is violated.
    """
    environment = validate_environment()
    production = is_production()
    dev_mode = is_dev_mode()
    _log.info(
        "Runtime environment: %s (production safeguards: %s)",
        environment,
        "enabled" if production else "disabled",
    )

    if production:
        if dev_mode:
            msg = (
                f"DEV=true is not allowed in the {environment} environment. "
                "Refusing to start with development mode enabled."
            )
            raise RuntimeError(msg)
        if not os.getenv("SESSION_SECRET_KEY"):
            msg = (
                "SESSION_SECRET_KEY must be set in deployed environments. "
                f"Refusing to start in the {environment} environment without it."
            )
            raise RuntimeError(msg)

    if dev_mode:
        if os.getenv("NO_LOGIN", "false").strip().lower() == "true":
            try:
                dev_email()
            except UserIdentityError as exc:
                raise RuntimeError(str(exc)) from exc
        _log.warning(
            "DEV=true: development mode enabled (NO_LOGIN/NO_LOGS may be active). "
            "Never use this in production.",
        )
        return

    enabled = [
        name
        for name in ("NO_LOGIN", "NO_LOGS")
        if os.getenv(name, "false").strip().lower() == "true"
    ]
    if enabled:
        msg = (
            f"{', '.join(enabled)} can only be enabled when DEV=true. "
            "Refusing to start with development features enabled."
        )
        raise RuntimeError(msg)


def build_docs_if_missing() -> None:
    """Build the documentation site when it has not been generated yet."""
    if (Path("site") / "index.html").is_file():
        return
    _log.info("Building documentation site")
    try:
        subprocess.run(
            [sys.executable, "-m", "zensical", "build"],
            check=False,
            timeout=120,
        )
    except Exception:  # noqa: BLE001
        _log.exception("Failed to build the documentation site")


def _initialize_services() -> AppServices:  # noqa: PLR0914
    """Connect to Azure Storage and the vector database, then build services.

    Returns:
        AppServices: Initialized long-lived services.
    """
    # Azure Storage is Microsoft Entra / managed-identity only.
    storage.warn_if_shared_key_configured()
    _log.info("Initializing Azure Storage connection (managed identity)")
    client = TableServiceClient(
        endpoint=storage.get_table_endpoint(),
        credential=storage.get_storage_credential(),
    )
    blob_target = storage.build_blob_service_client()

    required_names = {
        "KNOWLEDGE_SEARCH_LOGS_TABLE_NAME": os.getenv(
            "KNOWLEDGE_SEARCH_LOGS_TABLE_NAME",
        ),
        "CONVERSATION_METADATA_TABLE_NAME": os.getenv(
            "CONVERSATION_METADATA_TABLE_NAME",
        ),
        "CONVERSATION_CONTAINER_NAME": os.getenv("CONVERSATION_CONTAINER_NAME"),
    }
    missing_vars = [name for name, value in required_names.items() if not value]
    if missing_vars:
        msg = f"Missing environment variables: {', '.join(missing_vars)}"
        raise ValueError(msg)

    knowledgesearchlogs_table_name = required_names["KNOWLEDGE_SEARCH_LOGS_TABLE_NAME"]
    conversation_metadata_table_name = required_names[
        "CONVERSATION_METADATA_TABLE_NAME"
    ]
    conversation_container_name = required_names["CONVERSATION_CONTAINER_NAME"]
    knowledge_search_container_name = os.getenv(
        "KNOWLEDGE_SEARCH_CONTAINER_NAME",
        "knowledgesearchlogs",
    )

    knowledgesearchlogs = _startup_retry(
        "create knowledge-search table",
        lambda: client.create_table_if_not_exists(
            table_name=knowledgesearchlogs_table_name,
        ),
    )
    chatlogs = _startup_retry(
        "create conversation metadata table",
        lambda: client.create_table_if_not_exists(
            table_name=conversation_metadata_table_name,
        ),
    )

    conversation_blob_store = _startup_retry(
        "initialize conversation blob storage",
        lambda: storage.ConversationBlobStore(
            blob_target,
            conversation_container_name,
        ),
    )
    knowledge_search_blob_store = _startup_retry(
        "initialize knowledge-search blob storage",
        lambda: storage.KnowledgeSearchBlobStore(
            blob_target,
            knowledge_search_container_name,
        ),
    )
    conversation_store = storage.ConversationMetadataStore(
        chatlogs,
        conversation_blob_store,
    )
    knowledge_search_store = storage.KnowledgeSearchMetadataStore(
        knowledgesearchlogs,
        knowledge_search_blob_store,
    )
    _log.info("All storage systems initialized")

    searching_instance = _startup_retry(
        "open vector database",
        lambda: searching.Searcher(
            db_uri=os.getenv("VECTORDB_PATH"),
            table_name=os.getenv("VECTORDB_TABLE_NAME"),
        ),
    )
    assistant_instance = assistant.Assistant(
        openai_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
        model=os.getenv("OPENAI_MODEL"),
        searcher=searching_instance,
    )
    return AppServices(
        searching=searching_instance,
        assistant=assistant_instance,
        conversation_store=conversation_store,
        knowledge_search_store=knowledge_search_store,
    )


def _build_oauth() -> OAuth:
    """Register the Microsoft Entra OAuth client.

    Returns:
        OAuth: Configured Authlib client.
    """
    client_id = os.getenv("CLIENT_ID")
    client_secret = os.getenv("CLIENT_SECRET")
    tenant_id = os.getenv("TENANT_ID")
    starlette_config = Config(
        environ={
            "AZURE_CLIENT_ID": client_id,
            "AZURE_CLIENT_SECRET": client_secret,
        },
    )
    oauth = OAuth(starlette_config)
    oauth.register(
        name="azure",
        client_id=client_id,
        client_secret=client_secret,
        server_metadata_url=f"https://login.microsoftonline.com/{tenant_id}/v2.0/.well-known/openid-configuration",
        authorize_url=f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/authorize",
        authorize_params=None,
        access_token_url=f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token",
        access_token_params=None,
        refresh_token_url=None,
        redirect_uri="/auth",
        client_kwargs={"scope": "openid profile email"},
    )
    return oauth


def _serve_spa() -> Response:
    """Return the SPA shell or a build-instruction page."""
    if SPA_INDEX.is_file():
        return FileResponse(SPA_INDEX, headers=_SECURITY_HEADERS)
    return HTMLResponse(
        "The frontend has not been built. Run `npm install && npm run build` in frontend/.",
        status_code=503,
        headers={
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _register_auth_routes(app: FastAPI, oauth: OAuth) -> None:
    """Register login, callback, and logout routes.

    Args:
        app: FastAPI application.
        oauth: Configured Entra OAuth client.
    """

    @app.get("/logout")
    def logout(request: Request):
        """Log out the current user by clearing the session."""
        request.session.clear()
        return RedirectResponse(url="/")

    @app.get("/login")
    async def login(request: Request):
        """Initiate Azure AD OAuth login flow."""
        if (
            "localhost" not in (request.url.hostname or "")
            and "https" not in request.url.scheme
        ):
            redirect_uri = (
                "https://" + request.url.hostname + request.url_for("auth").path
            )
        else:
            redirect_uri = request.url_for("auth")
        return await oauth.azure.authorize_redirect(request, redirect_uri)

    @app.get("/auth")
    async def auth(request: Request):
        """Handle the Azure AD OAuth callback and store the user in the session."""
        try:
            token = await oauth.azure.authorize_access_token(request)
            user = await oauth.azure.parse_id_token(
                token,
                token["userinfo"]["nonce"],
            )
        except (OAuthError, KeyError, TypeError):
            return RedirectResponse(url="/")
        request.session.clear()
        request.session["user"] = user
        return RedirectResponse(url="/")


def _register_probe_routes(app: FastAPI) -> None:
    """Register liveness and readiness probes.

    Args:
        app: FastAPI application.
    """

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        """Return liveness for container and platform probes."""
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    def readyz(request: Request) -> dict[str, str]:
        """Return readiness once services are initialized."""
        if getattr(request.app.state, "services", None) is None:
            raise HTTPException(status_code=503, detail="Not ready")
        return {"status": "ready"}


def _mount_spa_routes(app: FastAPI) -> None:
    """Mount SPA assets and client routes. Must be called after all APIs.

    Args:
        app: FastAPI application.
    """
    if (FRONTEND_DIST / "assets").is_dir():
        app.mount(
            "/assets",
            StaticFiles(directory=FRONTEND_DIST / "assets"),
            name="spa-assets",
        )

    @app.get("/login-page", include_in_schema=False)
    def login_page_legacy():
        """Redirect the old Gradio login URL to the SPA login flow."""
        return RedirectResponse(url="/login", status_code=HTTP_302_FOUND)

    @app.get("/tools", include_in_schema=False)
    @app.get("/tools/{path:path}", include_in_schema=False)
    def tools_legacy(path: str = ""):  # noqa: ARG001
        """Redirect the old Gradio tools URL to the SPA assistant."""
        return RedirectResponse(url="/chat", status_code=HTTP_302_FOUND)

    @app.get("/admin", include_in_schema=False, response_model=None)
    @app.get("/admin/{path:path}", include_in_schema=False, response_model=None)
    def admin_spa(request: Request, path: str = ""):  # noqa: ARG001
        """Serve the SPA shell to allowlisted admins only."""
        if current_admin(request) is None:
            target = "/chat" if request.session.get("user") else "/login"
            return RedirectResponse(url=target)
        return _serve_spa()

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_catch_all(full_path: str):
        """Serve the SPA for all non-API client routes."""
        if full_path.startswith(("api/", "documentation/", "assets/")):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = (FRONTEND_DIST / full_path).resolve()
        try:
            candidate.relative_to(FRONTEND_DIST.resolve())
        except ValueError:
            return _serve_spa()
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return _serve_spa()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize services and mount routes before the app serves traffic.

    Args:
        app: FastAPI application.

    Yields:
        None: Control while the application is serving.
    """
    build_docs_if_missing()
    site_path = Path("site")
    site_path.mkdir(exist_ok=True)
    app.mount(
        "/documentation",
        StaticFiles(directory=site_path, html=True),
        name="documentation",
    )

    services = await asyncio.to_thread(_initialize_services)
    app.state.services = services

    mount_web_api(
        app,
        assistant=services.assistant,
        searching=services.searching,
        conversation_store=services.conversation_store,
        knowledge_search_store=services.knowledge_search_store,
    )
    admin_api.mount_admin_api(
        app,
        conversation_store=services.conversation_store,
        knowledge_search_store=services.knowledge_search_store,
    )
    _mount_spa_routes(app)
    _log.info("Application startup complete")
    try:
        yield
    finally:
        app.state.services = None


def create_app() -> FastAPI:
    """Build the FastAPI application without performing network I/O.

    Returns:
        FastAPI: Configured application. Services are initialized when the
        lifespan starts.
    """
    validate_runtime_config()
    setup_observability()

    app = FastAPI(lifespan=lifespan)
    # Same-origin only. This also stops permissive CORS middleware from
    # reflecting arbitrary origins with credentials.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    app.add_middleware(NoStoreApiMiddleware)

    session_secret_key = os.getenv("SESSION_SECRET_KEY")
    if not session_secret_key:
        session_secret_key = os.urandom(24).hex()
        _log.warning(
            "SESSION_SECRET_KEY is not set; using a random key for this "
            "non-production run. Sessions will reset when the app restarts.",
        )
    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret_key,
        max_age=SESSION_MAX_AGE_SECONDS,
        same_site="lax",
        https_only=is_production(),
    )

    _register_auth_routes(app, _build_oauth())
    _register_probe_routes(app)
    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(app)
