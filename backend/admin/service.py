"""Compatibility facade for admin helpers.

The implementation lives in focused modules: :mod:`backend.admin.auth`,
:mod:`backend.admin.dashboard`, :mod:`backend.admin.transcript`, and
:mod:`backend.admin.telemetry`.
"""

from .auth import (
    ADMIN_APP_ROLE,
    UserIdentityError,
    csrf_token,
    current_admin,
    dev_email,
    session_user,
    user_identity,
    verify_csrf,
)
from .dashboard import (
    CONVERSATIONS_PER_PAGE,
    ERRORS_PER_PAGE,
    HALF_DAY_HOURS,
    NZ_TZ,
    SEARCHES_PER_PAGE,
    apply_trace_usage,
    dashboard_stats,
    filter_conversations,
    filter_searches,
    format_nzt,
    load_trace_usage,
    load_trace_usage_windows,
    paginate,
    safe_records,
    usage_totals,
    version_usage,
)
from .transcript import conversation_entries

__all__ = [
    "ADMIN_APP_ROLE",
    "CONVERSATIONS_PER_PAGE",
    "ERRORS_PER_PAGE",
    "HALF_DAY_HOURS",
    "NZ_TZ",
    "SEARCHES_PER_PAGE",
    "UserIdentityError",
    "apply_trace_usage",
    "conversation_entries",
    "csrf_token",
    "current_admin",
    "dashboard_stats",
    "dev_email",
    "filter_conversations",
    "filter_searches",
    "format_nzt",
    "load_trace_usage",
    "load_trace_usage_windows",
    "paginate",
    "safe_records",
    "session_user",
    "usage_totals",
    "user_identity",
    "verify_csrf",
    "version_usage",
]
