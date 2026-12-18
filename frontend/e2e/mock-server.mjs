import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const dist = path.resolve(__dirname, "..", "dist");
const port = Number(process.env.PORT || 4173);
const state = { aborted: false, requests: [], searchRequests: [], resets: 0 };

const session = {
  username: "e2e@example.com",
  display_name: "E2E User",
  is_admin: true,
  csrf_token: "e2e-csrf",
  app_version: "e2e",
  production_app_url: "https://ask.taic.org.nz",
  db_version: 1,
  data_last_updated: "2026-01-01",
  environment: "test",
  dev_mode: false,
};

const mime = {
  ".html": "text/html",
  ".js": "text/javascript",
  ".css": "text/css",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".woff2": "font/woff2",
  ".json": "application/json",
};

function json(res, status, body) {
  res.writeHead(status, { "Content-Type": "application/json" });
  res.end(JSON.stringify(body));
}

function serveFile(res, file) {
  const ext = path.extname(file);
  res.writeHead(200, { "Content-Type": mime[ext] || "application/octet-stream" });
  res.end(fs.readFileSync(file));
}

function contentText(content) {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content.map((part) => (part && typeof part === "object" ? part.text || "" : "")).join("");
  }
  return "";
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url || "/", `http://127.0.0.1:${port}`);

  if (url.pathname === "/api/session") {
    json(res, 200, session);
    return;
  }
  if (url.pathname === "/api/conversations") {
    json(res, 200, {
      rows: [
        {
          id: "e2e-loaded",
          conversation_title: "Helicopter engine failures",
          created_at: "2026-01-01 00:00:00",
          last_updated: "2026-01-01 00:00:00",
          environment: "test",
          app_version: "e2e",
          message_count: 2,
        },
        {
          id: "e2e-other",
          conversation_title: "Rail safety recommendations",
          created_at: "2026-01-02 00:00:00",
          last_updated: "2026-01-02 00:00:00",
          environment: "production",
          app_version: "1.0.0",
          message_count: 2,
        },
      ],
    });
    return;
  }
  if (/^\/api\/conversations\/[^/]+\/reset-thread$/.test(url.pathname) && req.method === "POST") {
    state.resets += 1;
    json(res, 200, { ok: true });
    return;
  }
  if (url.pathname.startsWith("/api/conversations/") && req.method === "GET") {
    const id = url.pathname.split("/").pop();
    const loaded = id === "e2e-loaded";
    json(res, 200, {
      conversation: {
        id,
        conversation_title: "E2E conversation",
        created_at: "2026-01-01 00:00:00",
        last_updated: "2026-01-01 00:00:00",
        message_count: loaded ? 2 : 0,
      },
      transcript: loaded
        ? [
            {
              kind: "message",
              role: "user",
              content: "Loaded question",
              suffix: "",
              title: "",
            },
            {
              kind: "message",
              role: "assistant",
              content: "Loaded answer",
              suffix: "",
              title: "",
            },
          ]
        : [],
      raw_message_count: loaded ? 2 : 0,
    });
    return;
  }
  if (url.pathname === "/api/test-state") {
    json(res, 200, state);
    return;
  }
  if (url.pathname === "/api/search/options") {
    json(res, 200, {
      occurrence_types: ["engine failure", "signal failure", "collision"],
    });
    return;
  }
  if (url.pathname === "/api/search" && req.method === "POST") {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    try {
      state.searchRequests.push(JSON.parse(raw || "{}"));
    } catch {
      state.searchRequests.push({});
    }
    json(res, 200, {
      search_id: "e2e-search",
      results: [
        {
          agency_id: "AO-2024-001",
          report_id: "TAIC_a_2024_001",
          url: "https://www.taic.org.nz/inquiry/ao-2024-001",
          year: 2024,
          mode: "aviation",
          agency: "TAIC",
          document_type: "summary",
          location: "Auckland",
          occurrence_type: "engine failure",
          document: "Mock search document",
        },
        {
          agency_id: "AO-2022-002",
          report_id: "ATSB_a_2022_002",
          year: 2022,
          mode: "rail",
          agency: "ATSB",
          document_type: "safety_issue",
          location: "Sydney",
          occurrence_type: "signal failure",
          document: "Second mock search document",
        },
        {
          agency_id: "AO-2020-003",
          report_id: "TSB_a_2020_003",
          year: 2020,
          mode: "maritime",
          agency: "TSB",
          document_type: "recommendation",
          location: "Vancouver",
          occurrence_type: "collision",
          document: "Third mock search document",
        },
      ],
      message: "Found 3 results",
      total_results: 3,
      relevant_results: 3,
    });
    return;
  }
  if (url.pathname === "/api/searches" && req.method === "GET") {
    json(res, 200, {
      rows: [
        {
          search_id: "e2e-search",
          query: "engine failure",
          search_type: "fts",
          total_results: 1,
          relevant_results: 1,
          has_error: false,
          search_timestamp: "2026-01-01 00:00:00",
        },
      ],
    });
    return;
  }
  if (url.pathname === "/api/admin/session") {
    json(res, 200, {
      admin: "e2e@example.com",
      csrf_token: "e2e-csrf",
      app_version: "e2e",
      environment: "test",
      trace_days: 90,
    });
    return;
  }
  if (url.pathname === "/api/admin/overview") {
    const stats = {
      conversations_total: 0,
      conversations_active: 0,
      conversations_deleted: 0,
      conversations_7d: 0,
      conversations_30d: 0,
      messages_total: 0,
      user_messages_7d: 0,
      user_messages_30d: 0,
      avg_user_messages_7d: 0,
      avg_user_messages_30d: 0,
      tokens_total: 0,
      tokens_7d: 0,
      tokens_30d: 0,
      cost_total: 0,
      cost_7d: 0,
      cost_30d: 0,
      avg_cost_30d: 0,
      conversations_with_usage: 0,
      users_total: 0,
      users_7d: 0,
      users_30d: 0,
      searches_total: 0,
      searches_7d: 0,
      search_errors: 0,
      top_users: [],
    };
    json(res, 200, {
      stats,
      trace_error: "",
      recent_conversations: [
        {
          username: "e2e@example.com",
          id: "e2e-loaded",
          conversation_title: "Helicopter engine failures",
          message_count: 2,
          created_at: "2026-01-01 00:00:00",
          last_updated: "2026-01-01 00:00:00",
          deleted: false,
          deleted_at: "",
          environment: "test",
          app_version: "e2e",
          app_version_url: "https://github.com/1jamesthompson1/TAIC-smart-tools/commit/12345678",
          db_version: "1",
          trace_cost: 0.12,
        },
      ],
      recent_searches: [
        {
          username: "e2e@example.com",
          search_id: "e2e-search",
          query: "engine failure",
          search_type: "vector",
          total_results: 12,
          relevant_results: 3,
          has_error: false,
          error_message: "",
          search_timestamp: "2026-01-01 00:00:00",
          created_at: "2026-01-01 00:00:00",
          blob_name: "e2e@example.com/e2e-search.json",
          app_version: "e2e",
          app_version_url: "https://github.com/1jamesthompson1/TAIC-smart-tools/commit/12345678",
        },
      ],
      versions: [],
      selected_version: "",
      nzd_per_usd: 1.84,
    });
    return;
  }
  if (url.pathname === "/api/admin/conversations") {
    json(res, 200, {
      rows: [
        {
          username: "e2e@example.com",
          id: "e2e-loaded",
          conversation_title: "Helicopter engine failures",
          message_count: 2,
          user_message_count: 1,
          created_at: "2026-01-01 00:00:00",
          last_updated: "2026-01-01 00:00:00",
          deleted: false,
          deleted_at: "",
          environment: "test",
          app_version: "e2e",
          app_version_url: "https://github.com/1jamesthompson1/TAIC-smart-tools/commit/12345678",
          db_version: "1",
        },
        {
          username: "e2e@example.com",
          id: "e2e-other",
          conversation_title: "Rail safety recommendations",
          message_count: 2,
          user_message_count: 1,
          created_at: "2026-01-02 00:00:00",
          last_updated: "2026-01-02 00:00:00",
          deleted: false,
          deleted_at: "",
          environment: "production",
          app_version: "1.0.0",
          app_version_url: "https://github.com/1jamesthompson1/TAIC-smart-tools/releases/tag/v1.0.0",
          db_version: "1",
        },
      ],
      total: 2,
      page: 1,
      pages: 1,
      trace_error: "",
      nzd_per_usd: 1.84,
    });
    return;
  }
  if (url.pathname === "/api/admin/searches") {
    json(res, 200, { rows: [], total: 0, page: 1, pages: 1 });
    return;
  }
  if (url.pathname === "/api/agent" && req.method === "POST") {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    let payload = {};
    try {
      payload = JSON.parse(raw || "{}");
    } catch {
      payload = {};
    }
    const messages = Array.isArray(payload.messages) ? payload.messages : [];
    const last = messages[messages.length - 1];
    const text = contentText(last?.content);
    const slow = text.includes("SLOW");
    const grouped = text.includes("GROUP ACTIVITY");
    const assistantText = slow ? "Mock slow response" : grouped ? "Grouped response" : "Mock response";
    const threadId = String(payload.threadId || "e2e-thread");
    const runId = String(payload.runId || "e2e-run");
    state.requests.push({ text, slow });

    res.writeHead(200, {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
      Connection: "keep-alive",
    });
    const send = (event) => res.write(`data: ${JSON.stringify(event)}\n\n`);
    send({ type: "RUN_STARTED", threadId, runId });
    if (grouped) {
      send({
        type: "MESSAGES_SNAPSHOT",
        messages: [
          ...messages,
          {
            id: "e2e-reasoning-1",
            role: "reasoning",
            content: "First thought",
          },
          {
            id: "e2e-reasoning-2",
            role: "reasoning",
            content: "Second thought",
          },
          {
            id: "e2e-activity-1",
            role: "assistant",
            content: assistantText,
          },
        ],
      });
      send({ type: "RUN_FINISHED", threadId, runId });
      res.end();
      return;
    }
    send({ type: "TEXT_MESSAGE_START", messageId: "e2e-message", role: "assistant" });
    send({ type: "TEXT_MESSAGE_CONTENT", messageId: "e2e-message", delta: assistantText });

    const finish = () => {
      if (res.writableEnded) return;
      send({ type: "TEXT_MESSAGE_END", messageId: "e2e-message" });
      send({
        type: "MESSAGES_SNAPSHOT",
        messages: [
          ...messages,
          { id: "e2e-message", role: "assistant", content: assistantText },
        ],
      });
      send({ type: "RUN_FINISHED", threadId, runId });
      res.end();
    };

    if (slow) {
      res.on("close", () => {
        if (!res.writableEnded) state.aborted = true;
      });
      setTimeout(finish, 5000);
    } else {
      finish();
    }
    return;
  }
  if (url.pathname === "/documentation/" || url.pathname === "/documentation") {
    res.writeHead(200, { "Content-Type": "text/html" });
    res.end(
      "<!doctype html><html><head><title>TAIC Smart Tools Documentation</title></head><body><h1>TAIC Smart Tools Documentation</h1></body></html>",
    );
    return;
  }

  const candidate = path.resolve(dist, `.${url.pathname}`);
  if (candidate.startsWith(dist) && fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
    serveFile(res, candidate);
    return;
  }
  const index = path.join(dist, "index.html");
  if (fs.existsSync(index)) {
    serveFile(res, index);
    return;
  }
  res.writeHead(404);
  res.end("Not found");
});

server.listen(port, "127.0.0.1", () => {
  console.log(`mock server listening on http://127.0.0.1:${port}`);
});
