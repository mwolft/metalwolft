"""Shared CSRF validation for Flask-Admin forms and custom actions."""

from flask import request
from flask_admin.form import SecureForm
from werkzeug.datastructures import MultiDict


def issue_admin_csrf_token():
    return SecureForm().csrf_token.current_token


def valid_admin_csrf_token(token):
    if not isinstance(token, str) or not token:
        return False
    try:
        return SecureForm(formdata=MultiDict({"csrf_token": token})).validate()
    except (KeyError, TypeError, ValueError):
        return False


def submitted_admin_csrf_token():
    return request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
