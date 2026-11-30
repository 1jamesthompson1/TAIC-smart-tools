# Architecture

High-level overview of TAIC Smart Tools architecture.

## Components

### Frontend
- **Gradio UI**: User interface with chat and search interfaces
- **FastAPI**: Backend API and routing layer

### Backend Modules

#### Assistant (`backend/Assistant.py`)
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
  trace span.

Reasoning and tool cards are nested under one per-turn “Working” card using
Gradio `metadata.id` / `parent_id`. Consecutive reasoning items share a single
reasoning card; a tool call or the final answer closes that card. The parent
card stays open while the turn is running and collapses when the final answer
starts.

#### Azure AI (`backend/AzureAI.py`)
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
- The agent ID is attached to the `invoke_agent` span, so traces can be
  registered as an external agent in Microsoft Foundry.
- Prompt, model output, and tool content capture is always enabled, so the
  full conversation is available in traces for debugging and audit.

#### AssistantTools (`backend/AssistantTools.py`)
Plain Python functions the assistant can call. Their names, descriptions, and
schemas are inferred from `Annotated` parameters and docstrings by Agent
Framework; there are no hand-written JSON schema definitions, tool classes, or
factory wrappers. The full tool instructions and examples live in the function
docstrings, so they are sent to the model as the tool descriptions.

Per-turn dependencies (searcher, username, and delegated-analysis client/model)
live in a `ToolRuntime` held in a `ContextVar`. `Assistant.run_turn()` sets the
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

#### Searching (`backend/Searching.py`)
Vector-based semantic search with LanceDB. Key classes:

- `Searcher`: Main search interface
- `AzureAITextEmbeddingFunction`: Text to embeddings
- `SearchParams`: Search configuration
- `GraphMaker`: Analytics visualizations

#### Storage (`backend/Storage.py`)
Data persistence using Azure Storage:

- **Blob Storage**: Conversation/search content
- **Table Storage**: Metadata and indexes

Conversation blobs use the same canonical fields as `ChatEntry` in memory
(`role`, `content`, `metadata`, `model_items`, `display_suffix`). `to_gradio()`
is the single conversion path to Gradio display messages. Legacy flat and
`display`/`ai` blobs remain readable but are rewritten in the canonical shape
on the next save. Each turn adds a display-only duration suffix such as
`⏱️ Completed in 12.3s` to the final assistant message; the suffix is not sent
back to the model.

#### Version (`backend/Version.py`)
Version management and compatibility checking.

## Technology Stack

- **Python 3.11-3.12**: Runtime
- **Gradio + FastAPI**: UI and API framework
- **Microsoft Agent Framework**: Agent loop, tool execution, and streaming
- **Azure OpenAI**: Language model (Can be any AI model on Azure AI foundry)
- **Azure Monitor Application Insights**: Agent traces and observability
- **LanceDB**: Vector database
- **Azure Storage**: Data persistence
- **OAuth 2.0**: Authentication via Azure AD

## Deployment

- Dockerized application
- Environment-based configuration  
- Azure-hosted services
