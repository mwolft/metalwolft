from functools import wraps

from flask import jsonify
from flask_jwt_extended import jwt_required

from api.jwt_utils import get_current_user_context

def admin_required(fn):
    @wraps(fn)
    @jwt_required()
    def wrapper(*args, **kwargs):
        current_user = get_current_user_context()
        if not current_user or not current_user["is_admin"]:
            return jsonify({"error": "Access denied. Admins only."}), 403
        return fn(*args, **kwargs)

    return wrapper
