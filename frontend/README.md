# TAIC Smart Tools Frontend

React/TypeScript single-page application for the assistant chat, knowledge
search, and admin console. FastAPI serves the compiled SPA from `/`.

## Local development

Start the backend dev server, then run Vite separately:

```bash
# terminal 1
uv run working_files/dev.py

# terminal 2
cd frontend
VITE_API_TARGET=http://localhost:7860 npm run dev
```

Open `http://localhost:5173/chat`. Vite proxies `/api` and `/documentation` to
the FastAPI server.

`uv run working_files/dev.py` installs dependencies when missing and rebuilds
the production build only when frontend sources changed, then runs FastAPI's
built-in `fastapi dev` server in one command.

## Production build

```bash
npm ci
npm run build
```

The Docker image builds the SPA in a Node stage and copies `frontend/dist` into
the Python runtime image. FastAPI serves those assets at `/` and falls back to
`index.html` for client-side routes.

## API reference

The frontend API reference is generated with TypeDoc and committed under
`docs/api/frontend/`:

```bash
npm run docs:api
```

Run it after adding or changing exported functions, components, classes, or
types. Source comments use TSDoc so they appear in the generated Markdown.

The `frontend-api-docs` pre-commit hook regenerates the reference when
`frontend/src` or `typedoc.json` changes, and CI fails if the committed output
is stale.

## End-to-end tests

```bash
npm run test:e2e
```

Playwright starts a local mock server and exercises the chat, search, admin,
and editing flows in Chromium.
