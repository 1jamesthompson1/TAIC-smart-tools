# Frontend Architecture

The admin console is a React/TypeScript single-page application under
`frontend/`. FastAPI serves the compiled build at `/admin`; the JSON API lives
under `/api/admin` on the same origin, so the frontend and backend deploy as
one container.

## Structure

- `src/App.tsx`: session bootstrap, router, and route table
- `src/api.ts`: typed `fetch` wrapper, CSRF header, and admin API helpers
- `src/components/Layout.tsx`: shared header, tabs, and footer
- `src/pages/`: overview, conversations, conversation detail, and searches
- `src/format.ts`: shared number, money, and NZD formatting
- `src/types.ts`: API response types
- `src/styles.css`: console styling

Routes are client-side paths under `/admin`:

| Route | Purpose |
| --- | --- |
| `/admin/` | Overview dashboard |
| `/admin/conversations` | Search, filter, and manage conversations |
| `/admin/conversations/:username/:id` | Conversation transcript and traces |
| `/admin/searches` | Knowledge-search review |

## Session and API

On load the SPA calls `/api/admin/session`. A `401` redirects the browser to
`/login`; otherwise the session response supplies the admin identity, app
version, environment, and CSRF token. Mutating requests send the token in the
`X-CSRF-Token` header. All requests use `credentials: "include"` so the
existing server-side session cookie is reused.

The backend remains the source of truth for admin authorization. Hiding a
route in the SPA is not a security boundary.

## Build and development

`npm run build` runs the TypeScript compiler in no-emit mode and then Vite,
writing assets to `frontend/dist`. FastAPI serves those assets and falls back
to `index.html` for client-side routes. If `frontend/dist` is absent, `/admin`
returns a build instruction page instead of the SPA.

For frontend-only development, `npm run dev` starts Vite on port 5173 and
proxies `/api`, `/login`, `/logout`, and `/auth` to the FastAPI server. Set
`VITE_API_TARGET` when the backend is not on `http://localhost:7860`. The
normal local workflow (`uv run working_files/dev.py`) builds the frontend and
serves everything through FastAPI instead.

The Docker build compiles the frontend in a separate stage and copies
`frontend/dist` into the runtime image. CI also runs the frontend build so
TypeScript errors fail the pipeline.
