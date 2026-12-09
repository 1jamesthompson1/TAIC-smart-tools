# TAIC Smart Tools Frontend

## Modules

| Module | Description |
| ------ | ------ |
| [api](api/index.md) | Typed browser API helpers for the TAIC SPA. |
| [App](App/index.md) | Application shell: loads the session, configures the router, and guards admin routes. Server-side authorization remains authoritative. |
| [components/ActivityStepCard](components/ActivityStepCard/index.md) | - |
| [components/AdminLayout](components/AdminLayout/index.md) | Shared shell and section navigation for the admin console. |
| [components/AssistantThread](components/AssistantThread/index.md) | Assistant chat thread built on assistant-ui primitives. |
| [components/ConfirmDialog](components/ConfirmDialog/index.md) | Accessible confirmation dialog used before destructive actions. |
| [components/Layout](components/Layout/index.md) | Shared top navigation, development banner, and footer for the SPA. |
| [components/Spinner](components/Spinner/index.md) | Loading indicators and skeleton placeholders used across the SPA. |
| [format](format/index.md) | Shared number, money, and text formatting helpers for the SPA. |
| [fuzzy](fuzzy/index.md) | Fuzzy matching used by the conversation sidebar. |
| [main](main/index.md) | Browser entry point: mounts the React application into `#root`. |
| [pages/Chat](pages/Chat/index.md) | Assistant chat page: conversation sidebar, AG-UI runtime, and PDF export. |
| [pages/ConversationDetail](pages/ConversationDetail/index.md) | Admin detail view for one conversation, its traces, and cost. |
| [pages/Conversations](pages/Conversations/index.md) | Admin conversation browser with filters and pagination. |
| [pages/Dashboard](pages/Dashboard/index.md) | Admin overview dashboard for usage, cost, and recent conversations. |
| [pages/Search](pages/Search/index.md) | Knowledge-search page with filters, result table, and saved searches. |
| [pages/Searches](pages/Searches/index.md) | Admin knowledge-search log browser with filters and pagination. |
| [types](types/index.md) | Shared API response and transcript types for the TAIC SPA. |
