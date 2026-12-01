# TAIC Admin Frontend

React/TypeScript admin console served by FastAPI at `/admin`.

## Local development

Start the backend dev server, then run Vite separately:

```bash
# terminal 1
uv run working_files/dev.py
```

Open `http://localhost:7860/admin`.

`uv run working_files/dev.py` installs dependencies when needed and runs the
production build automatically before starting FastAPI.

## Production build

```bash
npm ci
npm run build
```

The FastAPI image copies `frontend/dist` from a Node build stage and serves it
from `/admin`. Vite uses `base: "/admin/"`; keep that path in sync with the
FastAPI mount if the admin moves.
