# Application and HTTP API

This page covers the FastAPI composition root, the SPA JSON/AG-UI API, and the
admin JSON API.

## `app.py` — composition root

`app.py` builds the single FastAPI process used in development and production.
It is documented here rather than generated with `mkdocstrings` because
importing it during a documentation build would initialize Azure Storage and
the vector database.

Responsibilities:

- Load `.env` without overriding platform-injected configuration.
- Validate production safeguards (`APP_ENV`, `DEV`, `NO_LOGIN`, `NO_LOGS`,
  `SESSION_SECRET_KEY`).
- Configure OpenTelemetry and Azure Monitor.
- Create Azure Table/Blob clients and the conversation/search stores.
- Configure Microsoft Entra OAuth and signed session cookies.
- Create the shared `Searcher` and `Assistant`.
- Mount `backend.web_api`, `backend.admin.api`, static files, documentation,
  the compiled SPA, and legacy redirects.
- Serve the SPA shell for client-side routes and protect `/admin` before the
  shell is returned.

Key routes owned directly by `app.py`:

| Route | Purpose |
| --- | --- |
| `/login` | Start the Entra OAuth flow |
| `/auth` | OAuth callback; stores the user claims in the session |
| `/logout` | Clear the session |
| `/admin`, `/admin/{path}` | SPA shell for authorized admins only |
| `/documentation` | Generated documentation site |
| `/{full_path}` | SPA assets and client-route fallback with path-containment checks |

## `backend.web_api`

::: backend.web_api
    options:
      heading_level: 2

## `backend.admin.api`

::: backend.admin.api
    options:
      heading_level: 2
