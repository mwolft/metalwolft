import unittest

from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token, decode_token
from jwt.exceptions import InvalidSignatureError
from flask.sessions import SecureCookieSessionInterface


class SigningKeyRotationTest(unittest.TestCase):
    def test_new_jwt_key_rejects_tokens_signed_with_previous_flask_key(self):
        old_key = "Old-Flask-aBcDeFgHiJkLmNoPqRsTuVwXyZ0123456789"
        new_key = "New-Jwt-aBcDeFgHiJkLmNoPqRsTuVwXyZ0123456789"
        old_app = Flask("legacy-signing")
        old_app.secret_key = old_key
        JWTManager(old_app)
        with old_app.app_context():
            old_token = create_access_token(identity="123")
            old_reset_token = create_access_token(
                identity="customer@example.test", additional_claims={"purpose": "password_reset"}
            )

        new_app = Flask("separate-signing")
        new_app.secret_key = old_key
        new_app.config["JWT_SECRET_KEY"] = new_key
        JWTManager(new_app)
        with new_app.app_context():
            with self.assertRaises(InvalidSignatureError):
                decode_token(old_token)
            with self.assertRaises(InvalidSignatureError):
                decode_token(old_reset_token)
            current_token = create_access_token(identity="123")
            self.assertEqual(decode_token(current_token)["sub"], "123")

        interface = SecureCookieSessionInterface()
        old_cookie = interface.get_signing_serializer(old_app).dumps({"admin_state": "active"})
        self.assertEqual(
            interface.get_signing_serializer(new_app).loads(old_cookie)["admin_state"], "active"
        )


if __name__ == "__main__":
    unittest.main()
