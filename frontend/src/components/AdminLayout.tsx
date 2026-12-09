/**
 * Shared shell and section navigation for the admin console.
 *
 * @module
 */
import type { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import { ArrowLeft, LayoutDashboard, MessageSquare, Search } from "lucide-react";

/** Render admin tabs around the active admin page. */
export function AdminLayout({ children }: { children: ReactNode }) {
  return (
    <div className="admin-shell">
      <div className="admin-head">
        <div>
          <span className="badge">Admin</span>
          <h1>Operations console</h1>
        </div>
        <NavLink className="small" to="/chat">
          <ArrowLeft size={14} /> Back to assistant
        </NavLink>
      </div>
      <nav className="admin-tabs" aria-label="Admin sections">
        <NavLink to="/admin" end>
          <LayoutDashboard size={15} /> Overview
        </NavLink>
        <NavLink to="/admin/conversations">
          <MessageSquare size={15} /> Conversations
        </NavLink>
        <NavLink to="/admin/searches">
          <Search size={15} /> Searches
        </NavLink>
      </nav>
      <div className="admin-content">{children}</div>
    </div>
  );
}
