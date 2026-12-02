"""Main FastAPI/Gradio application for TAIC Smart Tools.

Provides the web interface, authentication, AI assistant, and knowledge search functionality.
"""

import logging
import os
from pathlib import Path

import dotenv
import uvicorn
from authlib.integrations.starlette_client import OAuth, OAuthError
from azure.data.tables import TableServiceClient
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from starlette.config import Config
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import RedirectResponse
from starlette.staticfiles import StaticFiles
from starlette.status import HTTP_302_FOUND

from backend import assistant, searching, storage
from backend.admin import api as admin_api
from backend.admin.service import (
    UserIdentityError,
    current_admin,
    dev_email,
    user_identity,
)
from backend.azure_ai import setup_observability
from backend.gradio_ui import is_dev_mode, mount_ui
from backend.version import get_environment, is_production

# Structured logging: INFO for our code, WARNING for noisy deps.
# Use a clear format with timestamp/level/name for prod debugging.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
# Keep access logs quiet but not silent; our search logs are at INFO.
logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
logging.getLogger("uvicorn.error").setLevel(logging.INFO)

# Suppress very noisy Azure SDK polling but keep errors visible
logging.getLogger("azure.core.pipeline.policies.http_logging_policy").setLevel(
    logging.WARNING,
)
logging.getLogger("azure.core").setLevel(logging.WARNING)
logging.getLogger("azure.storage").setLevel(logging.WARNING)
logging.getLogger("azure.data.tables").setLevel(logging.WARNING)
# Silence httpx request logs (very noisy: every Gradio/head/OpenAI call)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
# Keep LanceDB and embedding logs at INFO for diagnostics
logging.getLogger("backend.searching").setLevel(logging.INFO)
logging.getLogger("backend.assistant_tools").setLevel(logging.INFO)
logging.getLogger("backend.assistant").setLevel(logging.INFO)

# Never let a local .env override configuration injected by the platform.
dotenv.load_dotenv(override=False)

# Configure tracing before FastAPI is created so request spans are captured.
setup_observability()
_log = logging.getLogger(__name__)


def validate_runtime_config() -> None:
    """Enforce production safety settings before the app starts.

    Staging, production, and unknown environments are treated as production.
    Production refuses DEV=true and requires a stable SESSION_SECRET_KEY.
    Development-only switches also fail closed unless DEV=true.

    Raises:
        RuntimeError: If a production safeguard or DEV switch rule is violated.
    """
    environment = get_environment()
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
                "SESSION_SECRET_KEY must be set in production. "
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


validate_runtime_config()

static_path = Path(__file__).parent / "static"

# Azure Storage is Microsoft Entra / managed-identity only. Shared-key and
# connection-string authentication is intentionally not supported.
storage.warn_if_shared_key_configured()
_log.info(
    "[bold green]✓ Initializing Azure Storage connection (managed identity)[/bold green]",
)
client = TableServiceClient(
    endpoint=storage.get_table_endpoint(),
    credential=storage.get_storage_credential(),
)
blob_target = storage.build_blob_service_client()
knowledgesearchlogs_table_name = os.getenv("KNOWLEDGE_SEARCH_LOGS_TABLE_NAME")
conversation_metadata_table_name = os.getenv("CONVERSATION_METADATA_TABLE_NAME")
conversation_container_name = os.getenv("CONVERSATION_CONTAINER_NAME")
knowledge_search_container_name = os.getenv(
    "KNOWLEDGE_SEARCH_CONTAINER_NAME",
    "knowledgesearchlogs",
)

# Check all environment variables are set
if not all(
    [
        knowledgesearchlogs_table_name,
        conversation_metadata_table_name,
        conversation_container_name,
    ],
):
    missing_vars = [
        var
        for var in [
            "KNOWLEDGE_SEARCH_LOGS_TABLE_NAME",
            "CONVERSATION_METADATA_TABLE_NAME",
            "CONVERSATION_CONTAINER_NAME",
        ]
        if not locals()[var]
    ]
    msg = f"Missing environment variables: {', '.join(missing_vars)}"
    raise ValueError(msg)

# Initialize Table Storage clients
knowledgesearchlogs = client.create_table_if_not_exists(
    table_name=knowledgesearchlogs_table_name,
)
chatlogs = client.create_table_if_not_exists(
    table_name=conversation_metadata_table_name,
)

# Initialize Blob Storage clients
conversation_blob_store = storage.ConversationBlobStore(
    blob_target,
    conversation_container_name,
)
knowledge_search_blob_store = storage.KnowledgeSearchBlobStore(
    blob_target,
    knowledge_search_container_name,
)

# Initialize metadata stores
conversation_store = storage.ConversationMetadataStore(
    chatlogs,
    conversation_blob_store,
)
knowledge_search_store = storage.KnowledgeSearchMetadataStore(
    knowledgesearchlogs,
    knowledge_search_blob_store,
)

_log.info("[bold green]✓ All storage systems initialized[/bold green]")

app = FastAPI()
# Same-origin only. Adding our own CORSMiddleware also stops Gradio's parent
# CORS middleware from reflecting arbitrary origins with credentials.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=static_path), name="static")
docs_path = Path(__file__).parent / "site"
if docs_path.is_dir():
    app.mount(
        "/documentation",
        StaticFiles(directory=docs_path, html=True),
        name="documentation",
    )
else:
    _log.warning(
        "Documentation site not found at %s; /documentation will be unavailable",
        docs_path,
    )

# Azure AD OAuth settings
AZURE_CLIENT_ID = os.getenv("CLIENT_ID")
AZURE_CLIENT_SECRET = os.getenv("CLIENT_SECRET")
AZURE_TENANT_ID = os.getenv("TENANT_ID")
# Session signing key. Production deployments must provide a stable value;
# validate_runtime_config() has already refused to start without it.
SESSION_SECRET_KEY = os.getenv("SESSION_SECRET_KEY")
if not SESSION_SECRET_KEY:
    SESSION_SECRET_KEY = os.urandom(24).hex()
    _log.warning(
        "SESSION_SECRET_KEY is not set; using a random key for this "
        "non-production run. Sessions will reset when the app restarts.",
    )

config_data = {
    "AZURE_CLIENT_ID": AZURE_CLIENT_ID,
    "AZURE_CLIENT_SECRET": AZURE_CLIENT_SECRET,
}
starlette_config = Config(environ=config_data)
oauth = OAuth(starlette_config)
oauth.register(
    name="azure",
    client_id=AZURE_CLIENT_ID,
    client_secret=AZURE_CLIENT_SECRET,
    server_metadata_url=f"https://login.microsoftonline.com/{AZURE_TENANT_ID}/v2.0/.well-known/openid-configuration",
    authorize_url=f"https://login.microsoftonline.com/{AZURE_TENANT_ID}/oauth2/v2.0/authorize",
    authorize_params=None,
    access_token_url=f"https://login.microsoftonline.com/{AZURE_TENANT_ID}/oauth2/v2.0/token",
    access_token_params=None,
    refresh_token_url=None,
    redirect_uri="/auth",
    client_kwargs={"scope": "openid profile email"},
)

app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET_KEY,
    max_age=14 * 24 * 60 * 60,
    same_site="lax",
    https_only=is_production(),
)


# Dependency to get the current user
def get_user(request: Request):
    """Get the current user's email address from the session.

    Developer no-login mode: use the required DEV_EMAIL identity and set the
    session. Missing or invalid identities are treated as an authentication
    error rather than falling back to a placeholder.

    Returns:
        str: Email address of the current user.

    Raises:
        HTTPException: If user is not authenticated (redirects to login).
    """
    if os.getenv("NO_LOGIN", "false").strip().lower() == "true":
        # Startup validation already enforces this, but keep a request-time
        # guard so a misconfigured deployment cannot silently disable auth.
        if not is_dev_mode() or is_production():
            raise HTTPException(
                status_code=500,
                detail="NO_LOGIN is disabled outside non-production environments",
            )
        try:
            email = dev_email()
        except UserIdentityError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        request.session["user"] = {
            "name": email,
            "preferred_username": email,
            "email": email,
        }
        return email

    user = request.session.get("user")
    if user:
        try:
            return user_identity(user)
        except UserIdentityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
    raise HTTPException(
        status_code=HTTP_302_FOUND,
        detail="Not authenticated",
        headers={"Location": "/login-page"},
    )


@app.get("/")
def public(username: str = Depends(get_user)):
    """Redirect authenticated users to /tools, unauthenticated to login.

    Returns:
        RedirectResponse to /tools or /login-page.
    """
    if username:
        return RedirectResponse(url="/tools")
    return RedirectResponse(url="/login-page")


@app.get("/logout")
def logout(request: Request):
    """Log out the current user by clearing the session.

    Returns:
        RedirectResponse to the home page.
    """
    request.session.clear()
    return RedirectResponse(url="/")


@app.get("/login")
async def login(request: Request):
    """Initiate Azure AD OAuth login flow.

    Returns:
        RedirectResponse to Azure AD authorization endpoint.
    """
    # Forcing deployed url to use https. This is because it seems to default to using http.
    if "localhost" not in request.url.hostname and "https" not in request.url.scheme:
        redirect_uri = "https://" + request.url.hostname + request.url_for("auth").path
    else:
        redirect_uri = request.url_for("auth")
    return await oauth.azure.authorize_redirect(request, redirect_uri)


@app.get("/auth")
async def auth(request: Request):
    """Handle Azure AD OAuth callback and store user in session.

    Returns:
        RedirectResponse to the home page.
    """
    try:
        token = await oauth.azure.authorize_access_token(request)
        user = await oauth.azure.parse_id_token(token, token["userinfo"]["nonce"])
    except OAuthError:
        return RedirectResponse(url="/")
    request.session.clear()
    request.session["user"] = user
    return RedirectResponse(url="/")


# =====================================================================
#
# Application services and Gradio UI
#
# =====================================================================
searching_instance = searching.Searcher(
    db_uri=os.getenv("VECTORDB_PATH"),
    table_name=os.getenv("VECTORDB_TABLE_NAME"),
)

assistant_instance = assistant.Assistant(
    openai_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
    model=os.getenv("OPENAI_MODEL"),
    searcher=searching_instance,
)


def _auth_dependency(request: Request):
    """Authenticate Gradio requests through the FastAPI dependency.

    Returns:
        str: Username of the current user.
    """
    return get_user(request)


app = mount_ui(
    app,
    _auth_dependency,
    searching=searching_instance,
    assistant=assistant_instance,
    conversation_store=conversation_store,
    knowledge_search_store=knowledge_search_store,
    static_path=static_path,
)

app = admin_api.mount_admin_api(
    app,
    conversation_store=conversation_store,
    knowledge_search_store=knowledge_search_store,
)

# Serve the compiled React admin from the same FastAPI process. During local
# frontend development Vite proxies /api back here instead.
frontend_dist = Path(__file__).parent / "frontend" / "dist"
if (frontend_dist / "assets").is_dir():
    app.mount(
        "/admin/assets",
        StaticFiles(directory=frontend_dist / "assets"),
        name="admin-assets",
    )


@app.get("/admin", include_in_schema=False, response_model=None)
@app.get("/admin/{path:path}", include_in_schema=False, response_model=None)
def admin_spa(request: Request, path: str = ""):  # noqa: ARG001
    """Serve the admin SPA shell to allowlisted admins only.

    Args:
        request: Current request.
        path: Client-side route path.

    Returns:
        FileResponse | HTMLResponse | RedirectResponse: SPA shell, build
        instruction page, or a redirect for users without admin access.
    """
    if current_admin(request) is None:
        target = "/tools" if request.session.get("user") else "/login-page"
        return RedirectResponse(url=target)
    index = frontend_dist / "index.html"
    if index.is_file():
        return FileResponse(
            index,
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": (
                    "default-src 'self'; script-src 'self'; style-src 'self'; "
                    "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
                    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
                ),
                "X-Frame-Options": "DENY",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            },
        )
    return HTMLResponse(
        "The admin frontend has not been built. Run `npm install && npm run build` in frontend/.",
        status_code=503,
        headers={
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
        },
    )


if __name__ == "__main__":
    uvicorn.run(app)
