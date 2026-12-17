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
- Validate production safeguards (`APP_ENV`, `NO_LOGIN`, `NO_LOGS`,
  `SESSION_SECRET_KEY`, and Easy Auth `WEBSITE_AUTH_ENABLED`).
- Configure OpenTelemetry and Azure Monitor.
- Create Azure Table/Blob clients and the conversation/search stores.
- Read user identity from App Service Easy Auth headers and sign the app-side
  CSRF session cookie.
- Create the shared `Searcher` and `Assistant`.
- Mount `backend.web_api`, `backend.admin.api`, static files, documentation,
  the compiled SPA, and legacy redirects.
- Serve the SPA shell for client-side routes and protect `/admin` before the
  shell is returned.

Key routes owned directly by `app.py`:

| Route | Purpose |
| --- | --- |
| `/admin`, `/admin/{path}` | SPA shell for authorized admins only; anonymous requests redirect to `/.auth/login/aad` |
| `/tools`, `/tools/{path}` | Legacy bookmark redirect to `/chat` |
| `/documentation` | Generated documentation site |
| `/{full_path}` | SPA assets and client-route fallback with path-containment checks |

Authentication endpoints under `/.auth/` are owned by Azure App Service Easy
Auth, not FastAPI. Sign-in is `/.auth/login/aad` and sign-out is
`/.auth/logout`. Old `/login`, `/logout`, and `/login-page` paths fall through
to the SPA shell. The app trusts `X-MS-CLIENT-PRINCIPAL` only when
`WEBSITE_AUTH_ENABLED=true` and decodes both standard and claims-mapped Entra
claim names. The signed session cookie is retained only for the CSRF token.

## `backend.web_api`

::: backend.web_api
    options:
      heading_level: 2

## `backend.admin.api`

::: backend.admin.api
    options:
      heading_level: 2
