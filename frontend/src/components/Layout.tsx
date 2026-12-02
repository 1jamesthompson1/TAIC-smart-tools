import type { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import type { AdminSession } from "../types";

export function Layout({
  session,
  children,
}: {
  session: AdminSession;
  children: ReactNode;
}) {
  return (
    <>
      <header className="topbar">
        <NavLink className="brand" to="/">
          TAIC <span>admin</span>
        </NavLink>
        <div className="who">
          <span>{session.admin}</span>
          <a href="/tools">Back to tools</a>
          <a href="/logout">Log out</a>
        </div>
      </header>
      <nav className="tabs">
        <NavLink to="/" end>
          Overview
        </NavLink>
        <NavLink to="/conversations">Conversations</NavLink>
        <NavLink to="/searches">Searches</NavLink>
      </nav>
      <main>{children}</main>
      <p className="footer-note">
        App version {session.app_version} · environment {session.environment}
      </p>
    </>
  );
}
