from __future__ import annotations

from typing import Any

from flask import g
from flask_jwt_extended import create_access_token, get_jwt_identity

from api.models import Users, db


def create_user_access_token(user, *, expires_delta=None) -> str:
    additional_claims = {
        "email": user.email,
        "is_admin": bool(user.is_admin),
        "credential_version": user.credential_version,
    }

    return create_access_token(
        identity=str(user.id),
        additional_claims=additional_claims,
        expires_delta=expires_delta,
    )


def get_current_user_context() -> dict[str, Any] | None:
    identity = get_jwt_identity()
    if identity is None:
        return None

    user_id = _normalize_user_id(identity.get("user_id") if isinstance(identity, dict) else identity)
    user = getattr(g, "authenticated_user", None)
    if user is None or user.id != user_id:
        user = db.session.get(Users, user_id) if type(user_id) is int else None
    if user is None or user.is_active is False:
        return None
    return {
        "user_id": user.id,
        "email": user.email,
        "is_admin": user.is_admin is True,
    }


def _normalize_user_id(value: Any) -> Any:
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return value
