export interface AdminSession {
  admin: string;
  csrf_token: string;
  app_version: string;
  environment: string;
  trace_days: number;
}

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
  users_total: number;
  users_7d: number;
  users_30d: number;
  searches_total: number;
  searches_7d: number;
  search_errors: number;
  top_users: [string, number][];
}

export interface ConversationRow {
  username: string;
  id: string;
  conversation_title: string;
  message_count: number;
  created_at: string;
  last_updated: string;
  deleted: boolean;
  deleted_at: string;
  app_version: string;
  db_version: string;
  trace_tokens?: number;
  trace_cost?: number | null;
  trace_turns?: number;
}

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
}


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

export interface ActivityItem {
  kind: "activity";
  steps: ActivityStep[];
  count: number;
  names: string[];
  extra_names: number;
  pending: boolean;
}

export interface MessageItem {
  kind: "message";
  role: string;
  content: string;
  suffix: string;
  title: string;
}

export type TranscriptItem = ActivityItem | MessageItem;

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

export interface Paginated<T> {
  rows: T[];
  total: number;
  page: number;
  pages: number;
  trace_error?: string;
  nzd_per_usd?: number;
}
