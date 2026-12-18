/**
 * Shared API response and transcript types for the TAIC SPA.
 *
 * Backend JSON payloads are represented here so pages and components can be
 * typed without importing backend code.
 *
 * @module
 */

/** Session metadata returned by `/api/session`. */
export interface AppSession {
  username: string;
  display_name: string;
  is_admin: boolean;
  csrf_token: string;
  app_version: string;
  app_version_url?: string | null;
  production_app_url?: string | null;
  db_version: number | string;
  data_last_updated: string;
  environment: string;
  dev_mode: boolean;
}

/** Aggregate dashboard counters returned by `/api/admin/overview`. */
export interface DashboardStats {
  conversations_total: number;
  conversations_active: number;
  conversations_deleted: number;
  conversations_7d: number;
  conversations_30d: number;
  messages_total: number;
  user_messages_7d: number;
  user_messages_30d: number;
  avg_user_messages_7d: number;
  avg_user_messages_30d: number;
  tokens_total: number;
  tokens_7d: number;
  tokens_30d: number;
  cost_total: number;
  cost_7d: number;
  cost_30d: number;
  avg_cost_30d: number;
  conversations_with_usage: number;
  conversation_errors: number;
  users_total: number;
  users_7d: number;
  users_30d: number;
  searches_total: number;
  searches_7d: number;
  search_errors: number;
  top_users: [string, number][];
}

/** One conversation metadata row in the admin console. */
export interface ConversationRow {
  username: string;
  id: string;
  conversation_title: string;
  message_count: number;
  created_at: string;
  last_updated: string;
  deleted: boolean;
  deleted_at: string;
  environment?: string;
  app_version: string;
  app_version_url?: string | null;
  db_version: string;
  last_run_status?: string;
  last_error?: string;
  last_error_at?: string;
  trace_tokens?: number;
  trace_cost?: number | null;
  trace_turns?: number;
}

/** One knowledge-search metadata row in the admin console. */
export interface SearchRow {
  username: string;
  search_id: string;
  query: string;
  search_type: string;
  total_results: number;
  relevant_results: number;
  has_error: boolean;
  error_message: string;
  search_timestamp: string;
  created_at: string;
  blob_name: string;
  app_version: string;
  app_version_url?: string | null;
}

/** One reasoning or tool-call step inside an activity block. */
export interface ActivityStep {
  kind: "reasoning" | "tool";
  title: string;
  content: string;
  name?: string;
  arguments: string;
  output: string;
  call_id: string;
  status: string;
}

/** A collapsible group of reasoning and tool-call steps. */
export interface ActivityItem {
  kind: "activity";
  steps: ActivityStep[];
  count: number;
  names: string[];
  extra_names: number;
  pending: boolean;
}

/** A user or assistant message in a stored conversation transcript. */
export interface MessageItem {
  kind: "message";
  role: string;
  content: string;
  suffix: string;
  title: string;
}

/** One entry in a conversation transcript. */
export type TranscriptItem = ActivityItem | MessageItem;

/** Token usage and list-price cost summary for a conversation. */
export interface CostSummary {
  available: boolean;
  reason: string;
  currency: string;
  model: string;
  pricing_model: string;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cached_input_tokens: number;
  cache_write_tokens: number;
  reasoning_output_tokens: number;
  input_cost_usd: number;
  output_cost_usd: number;
  total_cost_usd: number;
  input_cost_per_million: number;
  output_cost_per_million: number;
  cached_input_cost_per_million: number;
  cache_write_cost_per_million: number;
  long_context: boolean;
  long_context_threshold: number;
  price_verified: string;
  price_source: string;
  note: string;
}

/** Token and cost details for one trace turn. */
export interface TraceRow {
  trace_id: string;
  span_id: string;
  timestamp: string;
  timestamp_nzt: string;
  history_length: number;
  input_tokens: number;
  output_tokens: number;
  cached_input_tokens: number;
  cache_write_tokens: number;
  reasoning_output_tokens: number;
  total_tokens: number;
  cost_usd: number | null;
}

/** Full admin conversation detail payload. */
export interface ConversationDetail {
  conversation: ConversationRow & {
    created_at_nzt: string;
    last_updated_nzt: string;
  };
  transcript: TranscriptItem[];
  traces: TraceRow[];
  usage: {
    turns: number;
    input_tokens: number;
    output_tokens: number;
    total_tokens: number;
    cached_input_tokens: number;
    cache_write_tokens: number;
    reasoning_output_tokens: number;
  };
  cost: CostSummary;
  trace_error: string;
  trace_query: string;
  conversation_query: string;
  raw_message_count: number;
  nzd_per_usd: number;
}

/** Generic paginated API response. */
export interface Paginated<T> {
  rows: T[];
  total: number;
  page: number;
  pages: number;
  trace_error?: string;
  nzd_per_usd?: number;
}

/** Conversation metadata shown in the chat sidebar. */
export interface ChatConversationMeta {
  id: string;
  conversation_title: string;
  created_at: string;
  last_updated: string;
  message_count: number;
  user_message_count?: number;
  app_version?: string;
}

/** Response from `/api/search`. */
export interface SearchResponse {
  search_id: string;
  results: SearchResultRow[];
  message: string;
  total_results: number;
  relevant_results: number;
}

/** One knowledge-search result row. */
export interface SearchResultRow {
  relevance?: number;
  document?: string;
  document_id?: string;
  report_id?: string;
  agency_id?: string;
  year?: number;
  mode?: string;
  agency?: string;
  url?: string;
  document_type?: string;
  matched?: string;
  location?: string | null;
  occurrence_date?: string | null;
  occurrence_type?: string | null;
  fatalities?: number;
  injuries?: number;
  [key: string]: unknown;
}

/** Saved knowledge-search history entry. */
export interface SavedSearch {
  search_id: string;
  query: string;
  search_type: string;
  total_results: number;
  relevant_results: number;
  has_error: boolean;
  error_message?: string;
  search_timestamp: string;
  created_at?: string;
  app_version?: string;
}
