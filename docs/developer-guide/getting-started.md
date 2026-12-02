# Getting Started

This guide will help you set up a local development environment for TAIC Smart Tools.

## Prerequisites

- Linux or WSL (Windows Subsystem for Linux)
- Python 3.11 or 3.12
- Git
- Node.js 22+ and npm (for the admin frontend)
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

Local development must declare `APP_ENV=local` (the example does). Security
checks treat `staging`, `production`, unknown, and unset environments as
production: those deployments refuse `DEV=true` and refuse to start without
`SESSION_SECRET_KEY`. On deployed App Service slots, set `APP_ENV` as a
slot-specific app setting (`dev`, `beta`, `staging`, or `production`). There
is no fallback: if `APP_ENV` is missing, the app treats the deployment as
production.

You then need to login to Azure CLI with `az login` and ensure you have appropriate access to the resources needed.

### 6. Admin Frontend

`uv run working_files/dev.py` installs frontend dependencies when needed and
builds the admin SPA automatically before starting FastAPI. To build it manually
or for production:

```bash
cd frontend
npm ci
npm run build
cd ..
```

FastAPI serves the compiled admin SPA from `frontend/dist`. For frontend hot
reload, run Vite separately and point it at the dev server:

```bash
cd frontend
VITE_API_TARGET=http://localhost:7860 npm run dev
```

Open `http://localhost:5173/admin` during frontend development.

### 7. Run the Application

```bash
uv run working_files/dev.py
```

This will start both the webapp and the mkdocs documentation server with live reload. It automatically uses the next free port if 7860 is already in use, and prints the selected URL. To start from a different port, use `uv run working_files/dev.py --port 7861`.

### 8. Access the Application

Use the URL printed by the dev server (normally `http://localhost:7860`).

- Main interface: printed URL
- Tools interface: printed URL + `/tools`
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

```
TAIC_smart_assistant/
├── app.py                 # Main FastAPI/Gradio application
├── backend/               # Core backend modules
│   ├── assistant.py       # AI assistant logic
│   ├── assistant_tools.py # Tools for the assistant
│   ├── searching.py       # Search functionality
│   ├── storage.py         # Azure storage interfaces
│   └── version.py         # Version management
├── static/                # Static web assets
├── tests/                 # Test suite
├── working_files/         # Development utilities
└── workbench/            # Experimental work
```

## Running Tests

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
