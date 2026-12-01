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
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import RedirectResponse
from starlette.staticfiles import StaticFiles
from starlette.status import HTTP_302_FOUND

from backend import Assistant, Searching, Storage
from backend.admin import api as admin_api
from backend.admin.service import UserIdentityError, user_identity
from backend.AzureAI import setup_observability
from backend.gradio_ui import is_dev_mode, mount_ui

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
logging.getLogger("backend.Searching").setLevel(logging.INFO)
logging.getLogger("backend.AssistantTools").setLevel(logging.INFO)
logging.getLogger("backend.Assistant").setLevel(logging.INFO)

# Never let a local .env override configuration injected by the platform.
dotenv.load_dotenv(override=False)

# Configure tracing before FastAPI is created so request spans are captured.
setup_observability()
_log = logging.getLogger(__name__)


def validate_runtime_config() -> None:
    """Refuse development-only switches unless DEV=true.

    Raises:
        RuntimeError: If NO_LOGIN or NO_LOGS is enabled without DEV=true.
    """
    if is_dev_mode():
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
Storage.warn_if_shared_key_configured()
_log.info(
    "[bold green]✓ Initializing Azure Storage connection (managed identity)[/bold green]",
)
client = TableServiceClient(
    endpoint=Storage.get_table_endpoint(),
    credential=Storage.get_storage_credential(),
)
blob_target = Storage.build_blob_service_client()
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
conversation_blob_store = Storage.ConversationBlobStore(
    blob_target,
    conversation_container_name,
)
knowledge_search_blob_store = Storage.KnowledgeSearchBlobStore(
    blob_target,
    knowledge_search_container_name,
)

# Initialize metadata stores
conversation_store = Storage.ConversationMetadataStore(
    chatlogs,
    conversation_blob_store,
)
knowledge_search_store = Storage.KnowledgeSearchMetadataStore(
    knowledgesearchlogs,
    knowledge_search_blob_store,
)

_log.info("[bold green]✓ All storage systems initialized[/bold green]")

app = FastAPI()

app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount(
    "/documentation",
    StaticFiles(directory="site", html=True),
    name="documentation",
)

# Azure AD OAuth settings
AZURE_CLIENT_ID = os.getenv("CLIENT_ID")
AZURE_CLIENT_SECRET = os.getenv("CLIENT_SECRET")
AZURE_TENANT_ID = os.getenv("TENANT_ID")
SECRET_KEY = os.urandom(24)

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

app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)


# Dependency to get the current user
def get_user(request: Request):
    """Get the current user's email address from the session.

    Developer no-login mode: return DEV_USERNAME and set the session. The
    identity must be a valid email; missing email claims are treated as an
    authentication error rather than falling back to a display name.

    Returns:
        str: Email address of the current user.

    Raises:
        HTTPException: If user is not authenticated (redirects to login).
    """
    if os.getenv("NO_LOGIN", "false").strip().lower() == "true":
        # Startup validation already enforces this, but keep a request-time
        # guard so a misconfigured deployment cannot silently disable auth.
        if not is_dev_mode():
            raise HTTPException(
                status_code=500,
                detail="NO_LOGIN requires DEV=true",
            )
        dev_username = os.getenv("DEV_USERNAME", "devuser")
        # Try to ensure session user is available for code paths that read it
        request.session["user"] = {
            "name": dev_username,
            "preferred_username": dev_username,
            "email": dev_username,
        }
        try:
            return user_identity(request.session["user"])
        except UserIdentityError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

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
    request.session.pop("user", None)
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
    request.session["user"] = user
    return RedirectResponse(url="/")


# =====================================================================
#
# Application services and Gradio UI
#
# =====================================================================
searching_instance = Searching.Searcher(
    db_uri=os.getenv("VECTORDB_PATH"),
    table_name=os.getenv("VECTORDB_TABLE_NAME"),
)

assistant_instance = Assistant.Assistant(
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


@app.get("/admin", include_in_schema=False)
@app.get("/admin/{path:path}", include_in_schema=False)
def admin_spa(path: str = ""):  # noqa: ARG001
    """Serve the admin SPA shell.

    Args:
        path: Client-side route path.

    Returns:
        FileResponse | HTMLResponse: SPA shell or a build-instruction page.
    """
    index = frontend_dist / "index.html"
    if index.is_file():
        return FileResponse(
            index,
            headers={"Cache-Control": "no-cache"},
        )
    return HTMLResponse(
        "The admin frontend has not been built. Run `npm install && npm run build` in frontend/.",
        status_code=503,
    )


if __name__ == "__main__":
    uvicorn.run(app)
