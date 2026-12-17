# API Reference

This section documents every Python module in `backend/` (plus the `app.py`
composition root) and every TypeScript module under `frontend/src/`.

Backend pages are generated from Python docstrings by `mkdocstrings`. Frontend
pages are generated from TypeScript declarations and TSDoc/JSDoc comments by
TypeDoc and `typedoc-plugin-markdown`.

## Backend modules

| Page | Modules |
| --- | --- |
| [Application and HTTP API](application.md) | `app.py`, `backend.web_api`, `backend.admin.api` |
| [Assistant and Tools](assistant.md) | `backend.assistant`, `backend.assistant_tools`, `backend.conversation_titles`, `backend.result_analysis` |
| [Conversations and AG-UI](conversations.md) | `backend.conversation`, `backend.agui_store`, `backend.transcript_pdf` |
| [Searching](searching.md) | `backend.searching` |
| [Storage](storage.md) | `backend.storage` |
| [Admin Console](admin.md) | `backend.admin.auth`, `backend.admin.service`, `backend.admin.dashboard`, `backend.admin.transcript`, `backend.admin.telemetry` |
| [Platform Utilities](utilities.md) | `backend.azure_ai`, `backend.usage`, `backend.version` |
| [Frontend](frontend/index.md) | All TypeScript/TSX modules under `frontend/src` |

## Package entry points

::: backend
    options:
      heading_level: 3

::: backend.admin
    options:
      heading_level: 3

## Using this reference

Each backend page includes classes, functions, type hints, and docstrings.
Frontend pages include exported functions, React components, classes, and
interfaces with their TypeScript signatures and TSDoc comments.

## How generation works

Zensical builds the site from the Markdown files in `docs/`; it does not
discover Python modules or create API pages by itself. `mkdocstrings` is a
documentation plugin supported by Zensical that expands a directive in an
existing page:

```markdown
::: backend.admin.auth
    options:
      heading_level: 2
```

The directive is the only hand-written part for backend modules: the signature,
docstring, members, and source rendering are generated at build time. The page
file and its `mkdocs.yml` navigation entry are still explicit so the reference
can be grouped and ordered deliberately.

The frontend reference is different: TypeDoc is a generator, so `npm run
docs:api` writes the Markdown files under `docs/api/frontend/` directly.

## Regenerating the frontend reference

The frontend API reference is committed under `docs/api/frontend/`. Regenerate
it after changing frontend exports or comments:

```bash
cd frontend
npm run docs:api
```

## Contributing

When adding new code:

- Use type hints in Python and explicit TypeScript types.
- Write clear, descriptive docstrings or TSDoc comments.
- Include examples where they clarify behaviour.
- Follow Google-style docstrings for Python.
- Add new backend modules to the appropriate page in this section.

See the [Contributing Guide](../developer-guide/contributing.md) for more
details.
