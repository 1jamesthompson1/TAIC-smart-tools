/**
 * Shared top navigation, development banner, and footer for the SPA.
 *
 * @module
 */
import type { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import {
  BookOpen,
  Github,
  LogOut,
  MessageSquare,
  Search,
  Shield,
} from "lucide-react";
import type { AppSession } from "../types";

const GITHUB_URL = "https://github.com/1jamesthompson1/TAIC-smart-tools";
const CONTACT_EMAIL = "software@taic.org.nz";
const LOGOUT_URL = `/.auth/logout?post_logout_redirect_uri=${encodeURIComponent(
  "/.auth/login/aad?prompt=login&post_login_redirect_uri=/",
)}`;

/** Render the application chrome around a route's content. */
export function Layout({
  session,
  children,
}: {
  session: AppSession;
  children: ReactNode;
}) {
  return (
    <>
      <header className="topbar">
        <NavLink className="brand" to="/chat">
          TAIC <span>smart tools</span>
        </NavLink>
        <nav className="main-nav" aria-label="Main">
          <NavLink to="/chat">
            <MessageSquare size={16} /> Assistant
          </NavLink>
          <NavLink to="/search">
            <Search size={16} /> Search
          </NavLink>
          <a href="/documentation/" target="_blank" rel="noreferrer">
            <BookOpen size={16} /> Docs
          </a>
          {session.is_admin && (
            <NavLink to="/admin">
              <Shield size={16} /> Admin
            </NavLink>
          )}
        </nav>
        <div className="who">
          <span title={session.username}>{session.display_name}</span>
          <a href={LOGOUT_URL}>
            <LogOut size={14} /> Log out
          </a>
        </div>
      </header>
      {session.dev_mode && (
        <div className="dev-banner" role="status">
          DEV MODE — authentication and logging may be disabled. Do not use in production.
        </div>
      )}
      <main className="main-content">{children}</main>
      <footer className="footer-note">
        <div className="footer-attribution">
          <span>
            Made for the{" "}
            <a
              href="https://www.taic.org.nz"
              target="_blank"
              rel="noreferrer"
            >
              Transport Accident Investigation Commission
            </a>
          </span>
          <span aria-hidden="true">·</span>
          <span>
            Created by{" "}
            <a
              href="https://james.sjhl.nz"
              target="_blank"
              rel="noreferrer"
            >
              James Thompson
            </a>
          </span>
          <span aria-hidden="true">·</span>
          <a
            className="footer-github"
            href={GITHUB_URL}
            target="_blank"
            rel="noreferrer"
            aria-label="View the project on GitHub"
            title="View the project on GitHub"
          >
            <Github size={15} aria-hidden="true" />
          </a>
          <span aria-hidden="true">·</span>
          <a href={`mailto:${CONTACT_EMAIL}`}>{CONTACT_EMAIL}</a>
        </div>
        <div className="footer-meta">
          Data: {session.data_last_updated} · App:{" "}
          {session.app_version_url ? (
            <a
              href={session.app_version_url}
              target="_blank"
              rel="noreferrer"
            >
              {session.app_version}
            </a>
          ) : (
            session.app_version
          )}{" "}
          · DB: {String(session.db_version)} · Environment: {session.environment}
          {session.production_app_url && (
            <>
              {" "}
              ·{" "}
              <a
                href={session.production_app_url}
                target="_blank"
                rel="noreferrer"
              >
                production app here
              </a>
            </>
          )}
        </div>
      </footer>
    </>
  );
}
