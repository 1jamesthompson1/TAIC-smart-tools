# Architecture

High-level overview of TAIC Smart Tools architecture.

## Components

### Frontend
- **React/TypeScript admin SPA**: Admin console served by FastAPI at `/admin`
- **Gradio UI**: Current chat and knowledge-search interfaces at `/tools`
- **FastAPI**: Backend API, admin JSON API, and routing layer

### Backend Modules

#### Assistant (`backend/assistant.py`)
Manages AI conversations using Azure OpenAI and Microsoft Agent Framework. Key classes:

- `ConversationHistory`: Typed conversation history, model/persistence adapters,
  and the streaming display mutations (reasoning cards, tool cards, final text)
- `AssistantPrompts`: System prompt generation
- `Assistant`: Runs one Agent Framework executor per user turn. Agent Framework
  owns the model/tool loop; the application passes plain Python functions as
  tools. `Assistant.run_turn()` yields the updated `ConversationHistory` as the
  stream progresses.
- `AssistantTurn` (`backend/assistant_turn.py`): Owns one MAF run, maps stream
  updates into `ConversationHistory` mutations, and creates the `taic.turn`
  trace span. Token usage and trace IDs stay in Application Insights; they are
  not copied into the conversation blob.

Reasoning and tool cards are nested under one per-turn “Working” card using
Gradio `metadata.id` / `parent_id`. Consecutive reasoning items share a single
reasoning card; a tool call or the final answer closes that card. The parent
card stays open while the turn is running and collapses when the final answer
starts.

#### Azure AI (`backend/azure_ai.py`)
Owns the app-wide Azure integrations: Microsoft Entra authentication for Azure
OpenAI, the OpenAI SDK client, and OpenTelemetry → Azure Monitor Application
Insights tracing.

Tracing details:

- Agent Framework emits native agent, model, and tool spans.
- The trace root span is named after the deployment environment
  (`dev`, `beta`, `staging`, `production`, or `local`) and carries
  `deployment.environment` and `service.version`.
- A child `taic.turn` span groups one user turn, including reasoning, model
  calls, and tool calls. It carries the GenAI attributes, including
  `gen_ai.conversation.id`.
- Child spans share the root `operation_Id`, so turns from one conversation can
  be joined without any process-global state.
- Delegated analysis creates an `invoke_agent TAIC delegated analyst` child
  span under the `delegate_analysis` tool span. Each nested tool call gets an
  `execute_tool <name>` span, and the analyst model call gets a `chat <model>`
  span with its token usage. Because admin costs are calculated from `chat`
  spans, delegated analysis is included in per-turn and per-conversation cost.
- The agent ID is attached to the `invoke_agent` span, so traces can be
  registered as an external agent in Microsoft Foundry.
- Prompt, model output, and tool content capture is always enabled, so the
  full conversation is available in traces for debugging and audit.

#### Assistant tools (`backend/assistant_tools.py`)
Plain Python functions the assistant can call. Their names, descriptions, and
schemas are inferred from `Annotated` parameters and docstrings by Agent
Framework; there are no hand-written JSON schema definitions, tool classes, or
factory wrappers. The full tool instructions and examples live in the function
docstrings, so they are sent to the model as the tool descriptions. The
`search` and `analyze_results` tools share one `SearchQuery` model, and the tool
registry is defined once in `assistant_tools.TOOLS`.

Per-turn dependencies (searcher, username, conversation ID, and
delegated-analysis client/model) live in a `ToolRuntime` held in a
`ContextVar`. `Assistant.run_turn()` sets the
runtime for that request; ContextVars are task-local, so concurrent users do not
share state. Delegated tool calls copy the same runtime into their worker
threads.

Statistical aggregation lives in `backend/result_analysis.py`. The
`ResultAnalysis` class validates filters, groups, and aggregates a result frame
without exposing those helpers as tool modules.

Tools the assistant can call:

- `search`: Knowledge base search
- `search_report_text`: Full-text report search
- `read_report`: Read a report by report or agency ID
- `analyze_results`: Statistics over an embedded search
- `delegate_analysis`: Delegate tool calls and analysis to a separate model call; the nested analyst receives a compact TAIC/report-context prompt from `AssistantPrompts.delegate_system_prompt()`
- `read_skill`: Load an investigator skill
- `documentation`: Internal docs access

#### Gradio UI (`backend/gradio_ui.py`)
Gradio presentation layer, separated from the FastAPI composition root in
`app.py`. It contains the assistant and knowledge-search handlers, shared
theme/footer helpers, the Blocks layout, and mounting for the tool and login
pages. A small internal service container gives handlers access to the shared
`Searcher`, `Assistant`, and storage clients.

`app.py` remains the composition root: it loads configuration, sets up auth
and Azure Storage, creates the long-lived `Searcher` and `Assistant`, then
passes them to `mount_ui()`.

#### Admin console (`frontend/` + `backend/admin/api.py`)
A React/TypeScript SPA served by FastAPI at `/admin`, backed by the JSON API
under `/api/admin`. Server-side data helpers live in
`backend/admin/service.py`; there is no Jinja admin in the application. The
console is available only to signed-in users who have the fixed Entra app role
value `TAIC.Admin`. Role values come from the signed OIDC `roles` claim; there
is no email allowlist.

- **Overview**: conversation, message, user, search, error, token, and API-cost
  totals, plus recent conversations and errors.
- **Conversations**: search/filter across all users, inspect a conversation
  transcript with collapsible reasoning and tool calls, view trace IDs, token
  usage and list-price cost, download raw JSON, soft-delete/restore, or
  permanently purge.
- **Searches**: review knowledge searches and surface failures.
All mutating API routes require the session CSRF token from
`/api/admin/session`. Admin views and mutations are written to the application
log with the admin identity and target record. FastAPI serves the compiled SPA
from `frontend/dist`; during frontend development, Vite serves the SPA and
proxies `/api`, `/login`, and `/logout` back to FastAPI.

`backend/admin/telemetry.py` queries Application Insights by
`gen_ai.conversation.id`. Conversation detail shows each `taic.turn` trace,
its span ID, and token usage summed from the `chat` spans inside that turn,
including delegated-analysis chats. Costs are calculated per model call, so
long-context pricing is applied to each request rather than to an aggregated
turn. The same module turns those
provider token counts into list-price cost using the public GPT-6 Luna rates.
The admin UI displays NZD using the indicative `NZD_PER_USD` conversion
(default `1.84`) and also shows the underlying USD list price. Nothing is
written back to the conversation blob or Table Storage; telemetry is the
source of truth.

The querying identity needs **Monitoring Reader** on the Application Insights
resource (locally, the `az login` user; in production, the app's managed
identity). The connection string must contain `ApplicationId`. Query results
are cached briefly in process memory. App Insights retention limits how far
back the admin console can look; export to a longer-retention destination if
cost history must be kept beyond that window. A 403 from the query API means
the token was issued successfully but the identity lacks that role; the admin
console reports the token's object/app ID and the configured
`AZURE_CLIENT_ID` to make the missing assignment obvious.

Token counts are represented by `backend/usage.py:TokenUsage`; the admin
telemetry, dashboard, and assistant spans all use that single type.

#### Searching (`backend/searching.py`)
Vector-based semantic search with LanceDB. Key classes:

- `Searcher`: Main search interface
- `AzureAITextEmbeddingFunction`: Text to embeddings
- `SearchParams`: Search configuration
- `GraphMaker`: Analytics visualizations

#### Storage (`backend/storage.py`)
Data persistence using Azure Storage:

- **Blob Storage**: Conversation/search content
- **Table Storage**: Conversation and search metadata, indexes, and
  user-message counts. Token usage, cost, traces, and application exceptions
  are not persisted here; they come from Application Insights.

Conversation blobs use the same canonical fields as `ChatEntry` in memory
(`role`, `content`, `metadata`, `model_items`, `display_suffix`, `kind`). `to_gradio()`
is the single conversion path to Gradio display messages. Legacy `display`/`ai` blobs remain readable but are rewritten in the canonical shape
on the next save. Each turn adds a display-only duration suffix such as
`⏱️ Completed in 12.3s` to the final assistant message; the suffix is not sent
back to the model.

#### Version (`backend/version.py`)
Version management and compatibility checking. The environment is declared
only with `APP_ENV`; values `local`, `dev`, `beta`, and `test` are
non-production, while `staging`, `production`, missing, and unrecognised
values all behave as production. Production refuses `DEV=true` and requires
`SESSION_SECRET_KEY`. Local development uses `APP_ENV=local` and is displayed
as `local`, or `local-<branch>-<commit>` when `working_files/dev.py` supplies
git metadata. Deployed dev/beta slots display the branch/commit label;
staging and production display the plain semver. The admin usage overview can
filter by this stored app version and shows a per-version conversation/user
breakdown.

## Technology Stack

- **Python 3.11-3.12**: Backend runtime
- **FastAPI**: JSON API and application server
- **React + TypeScript + Vite**: Admin frontend
- **Gradio**: Transitional chat/search UI
- **Microsoft Agent Framework**: Agent loop, tool execution, and streaming
- **Azure OpenAI**: Language model (Can be any AI model on Azure AI foundry)
- **Azure Monitor Application Insights**: Agent traces and observability
- **LanceDB**: Vector database
- **Azure Storage**: Data persistence
- **OAuth 2.0**: Authentication via Azure AD

## Deployment

- One Docker image containing the Python backend, compiled React admin, Gradio
  UI, and documentation site
- FastAPI serves `/api`, `/admin`, `/tools`, and `/documentation` from one
  origin; see [Frontend Architecture](frontend-architecture.md)
- Environment-based configuration  
- Azure-hosted services
