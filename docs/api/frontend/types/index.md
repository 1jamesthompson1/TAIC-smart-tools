# types

Shared API response and transcript types for the TAIC SPA.

Backend JSON payloads are represented here so pages and components can be
typed without importing backend code.

## Interfaces

### ActivityItem

A collapsible group of reasoning and tool-call steps.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="count"></a> `count` | `number` |
| <a id="extra_names"></a> `extra_names` | `number` |
| <a id="kind"></a> `kind` | `"activity"` |
| <a id="names"></a> `names` | `string`[] |
| <a id="pending"></a> `pending` | `boolean` |
| <a id="steps"></a> `steps` | [`ActivityStep`](#activitystep)[] |

***

### ActivityStep

One reasoning or tool-call step inside an activity block.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="arguments"></a> `arguments` | `string` |
| <a id="call_id"></a> `call_id` | `string` |
| <a id="content"></a> `content` | `string` |
| <a id="kind-1"></a> `kind` | `"reasoning"` \| `"tool"` |
| <a id="name"></a> `name?` | `string` |
| <a id="output"></a> `output` | `string` |
| <a id="status"></a> `status` | `string` |
| <a id="title"></a> `title` | `string` |

***

### AppSession

Session metadata returned by `/api/session`.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="app_version"></a> `app_version` | `string` |
| <a id="app_version_url"></a> `app_version_url?` | `string` \| `null` |
| <a id="csrf_token"></a> `csrf_token` | `string` |
| <a id="data_last_updated"></a> `data_last_updated` | `string` |
| <a id="db_version"></a> `db_version` | `string` \| `number` |
| <a id="dev_mode"></a> `dev_mode` | `boolean` |
| <a id="display_name"></a> `display_name` | `string` |
| <a id="environment"></a> `environment` | `string` |
| <a id="is_admin"></a> `is_admin` | `boolean` |
| <a id="production_app_url"></a> `production_app_url?` | `string` \| `null` |
| <a id="username"></a> `username` | `string` |

***

### ChatConversationMeta

Conversation metadata shown in the chat sidebar.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="app_version-1"></a> `app_version?` | `string` |
| <a id="conversation_title"></a> `conversation_title` | `string` |
| <a id="created_at"></a> `created_at` | `string` |
| <a id="id"></a> `id` | `string` |
| <a id="last_updated"></a> `last_updated` | `string` |
| <a id="message_count"></a> `message_count` | `number` |
| <a id="user_message_count"></a> `user_message_count?` | `number` |

***

### ConversationDetail

Full admin conversation detail payload.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="conversation"></a> `conversation` | [`ConversationRow`](#conversationrow) & `object` |
| <a id="conversation_query"></a> `conversation_query` | `string` |
| <a id="cost"></a> `cost` | [`CostSummary`](#costsummary) |
| <a id="nzd_per_usd"></a> `nzd_per_usd` | `number` |
| <a id="raw_message_count"></a> `raw_message_count` | `number` |
| <a id="trace_error"></a> `trace_error` | `string` |
| <a id="trace_query"></a> `trace_query` | `string` |
| <a id="traces"></a> `traces` | [`TraceRow`](#tracerow)[] |
| <a id="transcript"></a> `transcript` | [`TranscriptItem`](#transcriptitem)[] |
| <a id="usage"></a> `usage` | `object` |
| `usage.cache_write_tokens` | `number` |
| `usage.cached_input_tokens` | `number` |
| `usage.input_tokens` | `number` |
| `usage.output_tokens` | `number` |
| `usage.reasoning_output_tokens` | `number` |
| `usage.total_tokens` | `number` |
| `usage.turns` | `number` |

***

### ConversationRow

One conversation metadata row in the admin console.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="app_version-2"></a> `app_version` | `string` |
| <a id="app_version_url-1"></a> `app_version_url?` | `string` \| `null` |
| <a id="conversation_title-1"></a> `conversation_title` | `string` |
| <a id="created_at-1"></a> `created_at` | `string` |
| <a id="db_version-1"></a> `db_version` | `string` |
| <a id="deleted"></a> `deleted` | `boolean` |
| <a id="deleted_at"></a> `deleted_at` | `string` |
| <a id="environment-1"></a> `environment?` | `string` |
| <a id="id-1"></a> `id` | `string` |
| <a id="last_error"></a> `last_error?` | `string` |
| <a id="last_error_at"></a> `last_error_at?` | `string` |
| <a id="last_run_status"></a> `last_run_status?` | `string` |
| <a id="last_updated-1"></a> `last_updated` | `string` |
| <a id="message_count-1"></a> `message_count` | `number` |
| <a id="trace_cost"></a> `trace_cost?` | `number` \| `null` |
| <a id="trace_tokens"></a> `trace_tokens?` | `number` |
| <a id="trace_turns"></a> `trace_turns?` | `number` |
| <a id="username-1"></a> `username` | `string` |

***

### CostSummary

Token usage and list-price cost summary for a conversation.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="available"></a> `available` | `boolean` |
| <a id="cache_write_cost_per_million"></a> `cache_write_cost_per_million` | `number` |
| <a id="cache_write_tokens"></a> `cache_write_tokens` | `number` |
| <a id="cached_input_cost_per_million"></a> `cached_input_cost_per_million` | `number` |
| <a id="cached_input_tokens"></a> `cached_input_tokens` | `number` |
| <a id="currency"></a> `currency` | `string` |
| <a id="input_cost_per_million"></a> `input_cost_per_million` | `number` |
| <a id="input_cost_usd"></a> `input_cost_usd` | `number` |
| <a id="input_tokens"></a> `input_tokens` | `number` |
| <a id="long_context"></a> `long_context` | `boolean` |
| <a id="long_context_threshold"></a> `long_context_threshold` | `number` |
| <a id="model"></a> `model` | `string` |
| <a id="note"></a> `note` | `string` |
| <a id="output_cost_per_million"></a> `output_cost_per_million` | `number` |
| <a id="output_cost_usd"></a> `output_cost_usd` | `number` |
| <a id="output_tokens"></a> `output_tokens` | `number` |
| <a id="price_source"></a> `price_source` | `string` |
| <a id="price_verified"></a> `price_verified` | `string` |
| <a id="pricing_model"></a> `pricing_model` | `string` |
| <a id="reason"></a> `reason` | `string` |
| <a id="reasoning_output_tokens"></a> `reasoning_output_tokens` | `number` |
| <a id="total_cost_usd"></a> `total_cost_usd` | `number` |
| <a id="total_tokens"></a> `total_tokens` | `number` |

***

### DashboardStats

Aggregate dashboard counters returned by `/api/admin/overview`.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="avg_cost_30d"></a> `avg_cost_30d` | `number` |
| <a id="avg_user_messages_30d"></a> `avg_user_messages_30d` | `number` |
| <a id="avg_user_messages_7d"></a> `avg_user_messages_7d` | `number` |
| <a id="conversation_errors"></a> `conversation_errors` | `number` |
| <a id="conversations_30d"></a> `conversations_30d` | `number` |
| <a id="conversations_7d"></a> `conversations_7d` | `number` |
| <a id="conversations_active"></a> `conversations_active` | `number` |
| <a id="conversations_deleted"></a> `conversations_deleted` | `number` |
| <a id="conversations_total"></a> `conversations_total` | `number` |
| <a id="conversations_with_usage"></a> `conversations_with_usage` | `number` |
| <a id="cost_30d"></a> `cost_30d` | `number` |
| <a id="cost_7d"></a> `cost_7d` | `number` |
| <a id="cost_total"></a> `cost_total` | `number` |
| <a id="messages_total"></a> `messages_total` | `number` |
| <a id="search_errors"></a> `search_errors` | `number` |
| <a id="searches_7d"></a> `searches_7d` | `number` |
| <a id="searches_total"></a> `searches_total` | `number` |
| <a id="tokens_30d"></a> `tokens_30d` | `number` |
| <a id="tokens_7d"></a> `tokens_7d` | `number` |
| <a id="tokens_total"></a> `tokens_total` | `number` |
| <a id="top_users"></a> `top_users` | \[`string`, `number`\][] |
| <a id="user_messages_30d"></a> `user_messages_30d` | `number` |
| <a id="user_messages_7d"></a> `user_messages_7d` | `number` |
| <a id="users_30d"></a> `users_30d` | `number` |
| <a id="users_7d"></a> `users_7d` | `number` |
| <a id="users_total"></a> `users_total` | `number` |

***

### MessageItem

A user or assistant message in a stored conversation transcript.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="content-1"></a> `content` | `string` |
| <a id="kind-2"></a> `kind` | `"message"` |
| <a id="role"></a> `role` | `string` |
| <a id="suffix"></a> `suffix` | `string` |
| <a id="title-1"></a> `title` | `string` |

***

### Paginated

Generic paginated API response.

#### Type Parameters

| Type Parameter |
| ------ |
| <a id="type-parameter-t"></a> `T` |

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="nzd_per_usd-1"></a> `nzd_per_usd?` | `number` |
| <a id="page"></a> `page` | `number` |
| <a id="pages"></a> `pages` | `number` |
| <a id="rows"></a> `rows` | `T`[] |
| <a id="total"></a> `total` | `number` |
| <a id="trace_error-1"></a> `trace_error?` | `string` |

***

### SavedSearch

Saved knowledge-search history entry.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="app_version-3"></a> `app_version?` | `string` |
| <a id="created_at-2"></a> `created_at?` | `string` |
| <a id="error_message"></a> `error_message?` | `string` |
| <a id="has_error"></a> `has_error` | `boolean` |
| <a id="query"></a> `query` | `string` |
| <a id="relevant_results"></a> `relevant_results` | `number` |
| <a id="search_id"></a> `search_id` | `string` |
| <a id="search_timestamp"></a> `search_timestamp` | `string` |
| <a id="search_type"></a> `search_type` | `string` |
| <a id="total_results"></a> `total_results` | `number` |

***

### SearchResponse

Response from `/api/search`.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="message"></a> `message` | `string` |
| <a id="relevant_results-1"></a> `relevant_results` | `number` |
| <a id="results"></a> `results` | [`SearchResultRow`](#searchresultrow)[] |
| <a id="search_id-1"></a> `search_id` | `string` |
| <a id="total_results-1"></a> `total_results` | `number` |

***

### SearchResultRow

One knowledge-search result row.

#### Indexable

```ts
[key: string]: unknown
```

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="agency"></a> `agency?` | `string` |
| <a id="agency_id"></a> `agency_id?` | `string` |
| <a id="document"></a> `document?` | `string` |
| <a id="document_id"></a> `document_id?` | `string` |
| <a id="document_type"></a> `document_type?` | `string` |
| <a id="fatalities"></a> `fatalities?` | `number` |
| <a id="injuries"></a> `injuries?` | `number` |
| <a id="location"></a> `location?` | `string` \| `null` |
| <a id="matched"></a> `matched?` | `string` |
| <a id="mode"></a> `mode?` | `string` |
| <a id="occurrence_date"></a> `occurrence_date?` | `string` \| `null` |
| <a id="occurrence_type"></a> `occurrence_type?` | `string` \| `null` |
| <a id="relevance"></a> `relevance?` | `number` |
| <a id="report_id"></a> `report_id?` | `string` |
| <a id="url"></a> `url?` | `string` |
| <a id="year"></a> `year?` | `number` |

***

### SearchRow

One knowledge-search metadata row in the admin console.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="app_version-4"></a> `app_version` | `string` |
| <a id="app_version_url-2"></a> `app_version_url?` | `string` \| `null` |
| <a id="blob_name"></a> `blob_name` | `string` |
| <a id="created_at-3"></a> `created_at` | `string` |
| <a id="error_message-1"></a> `error_message` | `string` |
| <a id="has_error-1"></a> `has_error` | `boolean` |
| <a id="query-1"></a> `query` | `string` |
| <a id="relevant_results-2"></a> `relevant_results` | `number` |
| <a id="search_id-2"></a> `search_id` | `string` |
| <a id="search_timestamp-1"></a> `search_timestamp` | `string` |
| <a id="search_type-1"></a> `search_type` | `string` |
| <a id="total_results-2"></a> `total_results` | `number` |
| <a id="username-2"></a> `username` | `string` |

***

### TraceRow

Token and cost details for one trace turn.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="cache_write_tokens-1"></a> `cache_write_tokens` | `number` |
| <a id="cached_input_tokens-1"></a> `cached_input_tokens` | `number` |
| <a id="cost_usd"></a> `cost_usd` | `number` \| `null` |
| <a id="history_length"></a> `history_length` | `number` |
| <a id="input_tokens-1"></a> `input_tokens` | `number` |
| <a id="output_tokens-1"></a> `output_tokens` | `number` |
| <a id="reasoning_output_tokens-1"></a> `reasoning_output_tokens` | `number` |
| <a id="span_id"></a> `span_id` | `string` |
| <a id="timestamp"></a> `timestamp` | `string` |
| <a id="timestamp_nzt"></a> `timestamp_nzt` | `string` |
| <a id="total_tokens-1"></a> `total_tokens` | `number` |
| <a id="trace_id"></a> `trace_id` | `string` |

## Type Aliases

### TranscriptItem

```ts
type TranscriptItem = ActivityItem | MessageItem;
```

One entry in a conversation transcript.
