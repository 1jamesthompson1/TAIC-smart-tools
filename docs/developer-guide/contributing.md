# Contributing

See [Getting Started](getting-started.md) for setup instructions.

## Workflow

1. Create feature branch: `git checkout -b feature/your-name`
2. Make changes, add tests, update docs, and commit with conventional messages (`feat:`, `fix:`, `docs:`, etc.)
3. Test: `uv run pytest && uv run pre-commit run --all-files`
4. Create PR with a conventional title matching the change type
5. Squash-and-merge after review

## Releasing

Releases are **not** bumped on PRs. When `main` is ready, manually run:

1. GitHub **Actions → Release → Run workflow** on `main`.
2. `python-semantic-release` calculates the next version from conventional
   commits since the last tag, updates `pyproject.toml`, `uv.lock`, and
   `CHANGELOG.md`, commits `chore(release): <version>`, pushes tag
   `v<version>`, and creates the GitHub Release.

Use `feat:` for a minor bump, `fix:` for a patch bump, and `!:` or a
`BREAKING CHANGE:` footer for a major bump.

## Documentation

Documentation is built with **Zensical** using the existing
MkDocs-compatible `mkdocs.yml`.

```bash
# Run the app dev server (builds SPA if needed, auto-reload)
uv run working_files/dev.py

# Preview docs only (live reload)
uv run zensical serve

# Build static site
uv run zensical build
```

**Writing docs:**
- User guides: `docs/user-guide/`  
- Developer guides: `docs/developer-guide/`  
- API reference: auto-generated from docstrings  
- Use [Google-style docstrings](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings) for all public APIs  
- Add [Mermaid diagrams](https://mermaid.js.org/) for visualizations  
- Use callout boxes (see below) for notes and warnings  
- Update `mkdocs.yml` nav when adding pages  

**Docstring example ([Google style](https://sphinxcontrib-napoleon.readthedocs.io/en/latest/example_google.html)):**
```python
def search(query: str, max_results: int = 10) -> list[Document]:
    """Search for documents matching the query.

    Args:
        query: The search query string.
        max_results: Maximum number of results to return.

    Returns:
        List of matching Document objects.
    """
```

**Mermaid diagrams ([syntax reference](https://mermaid.js.org/intro/)):**
````markdown
```mermaid
graph LR
    User --> Assistant
    Assistant --> Search
    Search --> Database
```
````

**Callout boxes ([Material-compatible syntax](https://squidfunk.github.io/mkdocs-material/reference/admonitions/)):**
```markdown
!!! note
    This is a note callout.

!!! warning
    This is a warning callout.

!!! tip
    This is a tip callout.

!!! example "Custom Title"
    This callout has a custom title.
```

## Continuous Integration (CI) Pipeline

**Version management:** Semantic versioning via conventional commits  
- `feat:` → New features (minor bump)
- `fix:` → Bug fixes (patch bump)
- `!:` or `BREAKING CHANGE:` → Breaking changes (major bump)
- Versions are not bumped on PRs. Releases are created manually with the **Release** GitHub Actions workflow.

**CI (GitHub Actions):**  
- Runs on all PRs and pushes to `main`  
- PR titles are checked for conventional commit format
- Linting: Ruff checks code style  
- Testing: pytest with mocks and real services  
- Releases: manually trigger **Actions → Release → Run workflow** on `main`; `python-semantic-release` updates `pyproject.toml`, `uv.lock`, and `CHANGELOG.md`, commits the release, tags it, and creates the GitHub Release  

**Required GitHub secrets:**  
All test configuration is stored as repository secrets and injected into the
CI job. Authentication uses OIDC to the `id-taicsmarttools-test` identity, so
there is no `.env` download and no storage or model key. See the Required
GitHub Secrets table in the README for the full list.

## Testing a Deployment Before Merging (TAIC specific)

You can deploy any branch to any slot before merging. The available slots are
`dev`, `beta`, `staging`, and `production` — the `slot` parameter selects which
one, and `branch` selects the branch to deploy:

```bash
# Run the sync pipeline (re-syncs shared environments)
az pipelines run --name "sync"

# Deploy the current branch to the dev slot
az pipelines run --name "deploy" --parameters branch="$(git branch --show-current)" slot=dev

# Deploy the current branch to the beta slot
az pipelines run --name "deploy" --parameters branch="$(git branch --show-current)" slot=beta
```

**What version is shown on the login page and home page:**

- **Staging and production:** the version number from `pyproject.toml` (e.g. `0.8.1`), linked to the matching GitHub release. This is updated when a release is manually run via **Actions → Release**; PRs do not change the version.
- **dev / beta:** the branch name and commit hash only (e.g. `clean-up-vector-db-download-path-9f3ab12c`), linked to that commit on GitHub, so each test deployment is uniquely identifiable without consuming a version number.
- **Non-production environments:** the footer also links to the live production app at `https://ask.taic.org.nz` as **production app here**.

The branch/commit label comes from the `GIT_BRANCH` and `GIT_COMMIT` app settings, which the deploy pipeline sets as **slot-specific settings** — they stay with the slot and never move to production during a slot swap.

Security checks use the `APP_ENV` app setting. Set it as a slot-specific setting so a swap cannot move `dev` into production. `dev`, `beta`, `staging`, and `production` all enforce production safeguards (secure cookies, required `SESSION_SECRET_KEY`, and refusal of `NO_LOGIN`/`NO_LOGS`). `local`, `test`, `testing`, and `ci` are non-production and are refused when the process is running on Azure. If `APP_ENV` is missing or unrecognised the app refuses to start.

Conversations and search history created on dev/beta slots store the display version (branch/commit label), so they are uniquely attributable to a test deployment. Staging and production store the plain semver. When a conversation stored on dev/beta is loaded elsewhere, the non-semver stored version always produces a warning (never a hard error).


