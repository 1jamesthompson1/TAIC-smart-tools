/**
 * Application shell: loads the session, configures the router, and guards
 * admin routes. Server-side authorization remains authoritative.
 *
 * @module
 */
import { useEffect, useState, type ReactNode } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { ApiError, loadAppSession, redirectToLogin } from "./api";
import { AdminLayout } from "./components/AdminLayout";
import { Layout } from "./components/Layout";
import { Loading } from "./components/Spinner";
import { ChatPage } from "./pages/Chat";
import { SearchPage } from "./pages/Search";
import { DashboardPage } from "./pages/Dashboard";
import { ConversationsPage } from "./pages/Conversations";
import { ConversationDetailPage } from "./pages/ConversationDetail";
import { SearchesPage } from "./pages/Searches";
import type { AppSession } from "./types";

function AdminGuard({ session, children }: { session: AppSession; children: ReactNode }) {
  if (!session.is_admin) {
    return (
      <section className="panel">
        <h1>Admin access required</h1>
        <p>Your account is not in the <code>ADMIN_USERS</code> allowlist.</p>
        <a className="button" href="/chat">Back to assistant</a>
      </section>
    );
  }
  return <>{children}</>;
}

/** Root SPA component that renders the session-aware route table. */
export function App() {
  const [session, setSession] = useState<AppSession | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    loadAppSession()
      .then(setSession)
      .catch((caught: unknown) => {
        if (caught instanceof ApiError && caught.status === 401) {
          redirectToLogin();
          return;
        }
        setError(caught instanceof Error ? caught.message : String(caught));
      });
  }, []);

  if (error) {
    return (
      <main className="main-content">
        <div className="notice error-text" role="alert">{error}</div>
      </main>
    );
  }
  if (!session) {
    return (
      <div className="app-loading">
        <Loading label="Loading TAIC Smart Tools…" />
      </div>
    );
  }

  return (
    <BrowserRouter>
      <Layout session={session}>
        <Routes>
          <Route path="/" element={<Navigate to="/chat" replace />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/chat/:id" element={<ChatPage />} />
          <Route path="/search" element={<SearchPage />} />
          <Route
            path="/admin"
            element={
              <AdminGuard session={session}>
                <AdminLayout>
                  <DashboardPage />
                </AdminLayout>
              </AdminGuard>
            }
          />
          <Route
            path="/admin/conversations"
            element={
              <AdminGuard session={session}>
                <AdminLayout>
                  <ConversationsPage />
                </AdminLayout>
              </AdminGuard>
            }
          />
          <Route
            path="/admin/conversations/:username/:id"
            element={
              <AdminGuard session={session}>
                <AdminLayout>
                  <ConversationDetailPage />
                </AdminLayout>
              </AdminGuard>
            }
          />
          <Route
            path="/admin/searches"
            element={
              <AdminGuard session={session}>
                <AdminLayout>
                  <SearchesPage />
                </AdminLayout>
              </AdminGuard>
            }
          />
          <Route path="*" element={<Navigate to="/chat" replace />} />
        </Routes>
      </Layout>
    </BrowserRouter>
  );
}
