# Getting Started

This guide will help you set up a local development environment for TAIC Smart Tools.

## Prerequisites

- Linux or WSL (Windows Subsystem for Linux)
- Python 3.11 or 3.12
- Git
- Node.js 22+ and npm (for the SPA frontend)
- Azure CLI
- AzCopy

## Installation

### 1. Clone the Repository

```bash
git clone https://github.com/1jamesthompson1/TAIC-smart-tools
cd TAIC-smart-tools
```

### 2. Install uv

```bash
curl -Ls https://astral.sh/uv/install.sh | sh
```

### 3. Install Dependencies

```bash
# Install project dependencies
uv sync --dev

# Setup pre-commit hooks
uv run pre-commit install
```

### 4. Download Vector Database

The vector database contains embeddings for all documents and is required for search functionality.

```bash
# Install required tools
# Follow: https://learn.microsoft.com/en-us/azure/storage/common/storage-use-azcopy-v10?tabs=apt
# Follow: https://learn.microsoft.com/en-us/cli/azure/install-azure-cli

# Login to Azure
az login

# Download the database
uv run python working_files/download_vector_db.py
```

### 5. Configure Environment

!!! tip
    TAIC employees: see wiki which explains how to get relevant Azure secrets and the right `.env` file.

```bash
# Copy the example environment file
cp .env.example .env

# Edit .env with your credentials
```

Local development must declare `APP_ENV=local` (the example does). The current
environment classification treats `local`, `dev`, `development`, `beta`,
`test`, `testing`, and `ci` as non-production. Every other value, including
`staging`, `production`, and an unrecognised value, enforces production
safeguards: `DEV=true` is refused, `NO_LOGIN`/`NO_LOGS` are refused, and
`SESSION_SECRET_KEY` is required. On deployed App Service slots, set `APP_ENV`
as a slot-specific app setting so a slot swap cannot move a development setting
into production. Never enable `DEV`, `NO_LOGIN`, or `NO_LOGS` on a shared or
externally reachable deployment.

You then need to login to Azure CLI with `az login` and ensure you have appropriate access to the resources needed.

### 6. SPA Frontend

`uv run working_files/dev.py` installs frontend dependencies when needed and
builds the SPA automatically before starting FastAPI. To build it manually
or for production:

```bash
cd frontend
npm ci
npm run build
cd ..
```

FastAPI serves the compiled SPA from `frontend/dist`. For frontend hot
reload, run Vite separately and point it at the dev server:

```bash
cd frontend
VITE_API_TARGET=http://localhost:7860 npm run dev
```

Open `http://localhost:5173/chat` during frontend development.

### 7. Run the Application

```bash
uv run working_files/dev.py
```

This will start both the webapp and the documentation server with live reload. It automatically uses the next free port if 7860 is already in use, and prints the selected URL. To start from a different port, use `uv run working_files/dev.py --port 7861`.

### 8. Access the Application

Use the URL printed by the dev server (normally `http://localhost:7860`).

- Assistant: printed URL + `/chat`
- Knowledge search: printed URL + `/search`
- Documentation: printed URL + `/documentation`
- Admin console: printed URL + `/admin` (requires a built `frontend/dist` and the `TAIC.Admin` app role)
- Local app version: `local-<branch>-<commit>` (set by `APP_ENV=local`)

#### Admin access via Entra app role

Grant admin access by assigning the `TAIC.Admin` app role to users or a
security group:

1. **App registration** → your app → **App roles**. Confirm an enabled role
   with value `TAIC.Admin` exists (the current app uses display name `ADMIN`).
   If you want to assign a group, include `Groups` in its allowed member types.
2. **Enterprise applications** → your app → **Users and groups** → **Add
   user/group** → choose the `TAIC.Admin` role. Assign a security group rather
   than individual users where possible.
3. Users must sign out and back in so the new `roles` claim is included in their
   token. The role value is fixed at `TAIC.Admin`; there is no environment
   override and no email allowlist.

Local `DEV=true` + `NO_LOGIN=true` runs require `DEV_EMAIL` (for example
`smart-tools-dev@taic.org.nz`); startup fails if it is missing or invalid.
These runs do not receive an Entra token, so they cannot open `/admin`. Use a
real OIDC login with an assigned role to test the admin console locally.

## Development Workflow

### Creating a Feature Branch

```bash
# Create a new branch
git checkout -b feature/your-feature-name
```

### Making Changes

1. Make your code changes
2. Run tests: `uv run pytest`
3. Format code: `uv run pre-commit run --all-files`
4. Commit with descriptive messages

### Creating a Pull Request

1. Push your branch to GitHub
2. Create a pull request with prefix:
   - `major:` for breaking changes
   - `minor:` for new features
   - `patch:` for bug fixes
3. Use squash-and-merge when merging

## Project Structure

The repository is split into a Python backend, a React/TypeScript SPA, and
supporting documentation, test, and maintenance directories.

```text
TAIC_smart_assistant/
├── app.py                      # FastAPI composition root: auth, storage, APIs, SPA
├── backend/                    # Python application package
│   ├── admin/                  # Admin console API and data helpers
│   │   ├── api.py              # /api/admin routes
│   │   ├── auth.py             # Session identity, admin role, and CSRF helpers
│   │   ├── dashboard.py        # Dashboard stats, filtering, pagination, trace usage
│   │   ├── service.py          # Admin data helpers and shared server utilities
│   │   ├── telemetry.py        # Application Insights trace and usage queries
│   │   └── transcript.py       # Transcript grouping for the admin view
│   ├── agui_store.py           # AG-UI thread snapshots backed by Azure Blob Storage
│   ├── assistant.py            # Assistant prompts, model client, and agent setup
│   ├── assistant_tools.py      # Tools exposed to the assistant
│   ├── azure_ai.py             # Azure OpenAI auth, clients, and observability
│   ├── conversation.py         # Conversation history and persistence adapters
│   ├── conversation_titles.py  # Short conversation-title generation
│   ├── result_analysis.py      # Aggregations used by analyze_results
│   ├── searching.py            # LanceDB search and embeddings
│   ├── storage.py              # Azure Blob/Table storage stores
│   ├── transcript_pdf.py       # Conversation transcript PDF rendering
│   ├── usage.py                # Canonical token-usage values
│   ├── version.py              # App version and environment resolution
│   └── web_api.py              # /api routes and the AG-UI assistant endpoint
├── frontend/                   # React/TypeScript SPA
│   ├── e2e/                    # Playwright end-to-end tests and mock server
│   ├── src/
│   │   ├── components/         # Shared layout, chat thread, dialogs, spinners
│   │   ├── pages/              # Chat, search, and admin pages
│   │   ├── App.tsx             # Session bootstrap, router, and admin guard
│   │   ├── api.ts              # Typed fetch wrapper and CSRF handling
│   │   ├── format.ts           # Number, money, and text formatting
│   │   ├── fuzzy.ts            # Sidebar fuzzy matching
│   │   ├── main.tsx            # React entry point
│   │   ├── styles.css          # Shared application styling
│   │   └── types.ts            # API and transcript TypeScript types
│   ├── public/                 # Static assets copied by Vite (favicon)
│   ├── index.html              # Vite HTML entry point
│   ├── package.json            # Frontend scripts and dependencies
│   ├── playwright.config.ts    # End-to-end test configuration
│   ├── tsconfig.json           # TypeScript configuration
│   ├── typedoc.json            # Frontend API-reference generation
│   └── vite.config.ts          # Dev server and backend proxy
├── docs/                       # Documentation source (user, developer, API)
├── evals/                      # Promptfoo evaluation providers and cases
├── skills/                     # Markdown investigator skills read by the assistant
├── tests/                      # Pytest suite
├── workbench/                  # Experimental notebooks and migration scripts
├── working_files/              # Local development and vector-DB utilities
├── vectordb/                   # Local vector database (generated, gitignored)
├── Dockerfile                  # Multi-stage SPA + Python runtime image
├── mkdocs.yml                  # Documentation navigation and Zensical settings
├── pyproject.toml              # Python dependencies and tool configuration
├── startup.sh                  # Container entrypoint: vector DB download, uvicorn
└── uv.lock                     # Locked Python dependency graph
```

Generated directories such as `frontend/dist/` (compiled SPA), `site/`
(compiled documentation), `.venv/`, and `vectordb/` are not committed.

## Running Tests

The test suite warns when a configured conversation/search container or table
name does not start with `test`. Always point `.env` (or the shell
environment) at test-prefixed resources before running `uv run pytest`: the app
connects to storage at import time, so a production configuration can let tests
read or write real data. Real-service integration tests additionally require
`TEST_USE_REAL_SERVICES=true`.

```bash
# Run all tests
uv run pytest

# Run with coverage
uv run pytest --cov=backend --cov-report=html

# Run specific test file
uv run pytest tests/test_assistant.py
```
## Common Tasks

### Updating Dependencies

```bash
uv sync --upgrade
```

### Adding a New Dependency

```bash
uv add package-name
# or for dev dependencies
uv add --dev package-name
```

### Debugging

The application uses Python's standard logging. Set log levels in your code:

```python
import logging
logging.basicConfig(level=logging.DEBUG)
```

## Troubleshooting

**Module import errors?**

Ensure you're using the uv environment:

```bash
uv run python your_script.py
```

**Azure authentication issues?**

Check your `.env` file and ensure all Azure credentials are correct.

**Port already in use?**

Change the port in the uvicorn command:

```bash
uv run uvicorn app:app --host localhost --port 8000
```

## Next Steps

- Read the [Architecture Guide](architecture.md)
- Review the [API Reference](../api/index.md)
- Check the [Contributing Guidelines](contributing.md)
