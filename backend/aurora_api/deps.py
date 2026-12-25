"""Request dependencies.

Aurora runs as one local administrator: there is no login, no session cookie
and no CSRF token. These dependencies still exist so every route declares
whether it reads or writes, and so the audit log has a stable actor name.
"""

from __future__ import annotations

from fastapi import Request

from .config import Settings

LOCAL_USER = {
    "user_id": 1,
    "username": "local",
    "display_name": "Local user",
    "role": "admin",
}


def settings(request: Request) -> Settings:
    return request.app.state.settings


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def require_user(request: Request) -> dict:
    """Any caller on this device is the local administrator."""
    return dict(LOCAL_USER)


def require_write(request: Request) -> dict:
    """Guard for state-changing routes; same identity, no token to present."""
    return dict(LOCAL_USER)


def actor(request: Request) -> str:
    return LOCAL_USER["username"]
