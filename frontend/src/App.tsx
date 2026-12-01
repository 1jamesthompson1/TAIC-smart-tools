import { useEffect, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { ApiError, loadSession } from "./api";
import { Layout } from "./components/Layout";
import { ConversationDetailPage } from "./pages/ConversationDetail";
import { ConversationsPage } from "./pages/Conversations";
import { DashboardPage } from "./pages/Dashboard";
import { SearchesPage } from "./pages/Searches";
import type { AdminSession } from "./types";

export function App() {
  const [session, setSession] = useState<AdminSession | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    loadSession()
      .then(setSession)
      .catch((err: unknown) => {
        if (err instanceof ApiError && err.status === 401) {
          window.location.href = "/login";
          return;
        }
        setError(err instanceof Error ? err.message : String(err));
      });
  }, []);

  if (error) {
    return (
      <main>
        <section className="panel">
          <h1>Admin console unavailable</h1>
          <p>{error}</p>
          <p>
            <a className="button" href="/tools">
              Back to TAIC smart tools
            </a>
          </p>
        </section>
      </main>
    );
  }

  if (!session) {
    return <div className="empty">Loading admin console…</div>;
  }

  return (
    <BrowserRouter basename="/admin">
      <Layout session={session}>
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/conversations" element={<ConversationsPage />} />
          <Route
            path="/conversations/:username/:id"
            element={<ConversationDetailPage />}
          />
          <Route path="/searches" element={<SearchesPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Layout>
    </BrowserRouter>
  );
}
