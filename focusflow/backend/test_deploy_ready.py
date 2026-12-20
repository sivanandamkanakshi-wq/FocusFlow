"""Tests for the deployment changes: PostgreSQL/SQLite parity, Google sign-in flow,
serving the React build from Flask, and production-safe links.

Runs on SQLite by default. Set DATABASE_URL to run it against PostgreSQL (Neon).
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import database
import app as app_module

GOOGLE_STUB = {
    "issuer": "https://accounts.google.com",
    "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
    "token_endpoint": "https://oauth2.googleapis.com/token",
    "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
}


class DeployReadyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.patches = [
            patch.object(database, "DATABASE_PATH", os.path.join(self.temp_dir.name, "t.db")),
            patch.object(app_module.google, "load_server_metadata", return_value=GOOGLE_STUB),
            patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "test-client", "GOOGLE_CLIENT_SECRET": "test-secret"}),
        ]
        for p in self.patches:
            p.start()
        database.initialize_database()
        if database.using_postgres():
            conn = database.get_connection()
            conn.execute(
                "TRUNCATE users, tasks, password_reset_tokens, focus_sessions, focus_goals, "
                "dsa_problems, career_goals, career_skills RESTART IDENTITY CASCADE"
            )
            conn.commit()
            conn.close()
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()
        self.headers = {
            "Content-Type": "application/json",
            "X-CSRF-Token": self.client.get("/api/auth/csrf").get_json()["csrf_token"],
        }

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.temp_dir.cleanup()

    def register_and_login(self, email="u@example.com"):
        body = {"name": "U", "email": email, "password": "StrongPass1!", "confirmPassword": "StrongPass1!"}
        self.assertEqual(self.client.post("/api/auth/register", headers=self.headers, json=body).status_code, 201)
        login = self.client.post("/api/auth/login", headers=self.headers,
                                 json={"email": email, "password": "StrongPass1!"})
        self.assertEqual(login.status_code, 200)

    # ---- database parity ---------------------------------------------------------------
    def test_dates_and_ids_are_plain_json_values(self):
        self.register_and_login()
        task = self.client.post("/api/tasks", headers=self.headers,
                                json={"title": "T", "due_date": "2026-12-25", "priority": "high"})
        self.assertEqual(task.status_code, 201)
        self.assertIsInstance(task.get_json()["data"]["id"], int)
        listed = self.client.get("/api/tasks").get_json()["data"][0]
        self.assertEqual(listed["due_date"], "2026-12-25")  # not "Fri, 25 Dec 2026 00:00:00 GMT"
        self.assertIsInstance(listed["created_at"], str)

        goal = self.client.post("/api/career/goals", headers=self.headers,
                                json={"title": "G", "target_date": "2027-01-31"}).get_json()["data"]
        self.assertEqual(goal["target_date"], "2027-01-31")
        dsa = self.client.post("/api/dsa/problems", headers=self.headers, json={
            "problem_name": "Two Sum", "problem_url": "https://leetcode.com/problems/two-sum/",
            "difficulty": "Easy", "topic": "Arrays", "completion_date": "2026-12-19"}).get_json()["data"]
        self.assertEqual(dsa["completion_date"], "2026-12-19")
        for path in ("/api/analytics/summary", "/api/analytics/activity", "/api/career/summary",
                     "/api/dsa/summary", "/api/dsa/analytics", "/api/focus/stats"):
            self.assertEqual(self.client.get(path).status_code, 200, path)

    # ---- Google sign-in ----------------------------------------------------------------
    def google_callback(self, claims, state="s1", nonce="n1"):
        with self.client.session_transaction() as s:
            s["google_state"], s["google_nonce"] = state, nonce
        with patch.object(app_module.google, "authorize_access_token", return_value={}), \
             patch.object(app_module.google, "parse_id_token", return_value=claims):
            return self.client.get(f"/api/auth/google/callback?state={state}")

    def claims(self, email="g@example.com", sub="sub-1"):
        return {"sub": sub, "email": email, "name": "G User", "email_verified": True,
                "iss": "https://accounts.google.com", "aud": "test-client"}

    def test_google_sign_in_creates_account_then_reuses_it(self):
        with patch.dict(os.environ, {"FRONTEND_URL": ""}):
            first = self.google_callback(self.claims())
            self.assertEqual(first.status_code, 302)
            self.assertEqual(first.headers["Location"], "/")  # same site, no localhost
            me = self.client.get("/api/auth/me").get_json()
            self.assertTrue(me["authenticated"])
            self.assertTrue(me["data"]["has_google"])
            self.client.post("/api/auth/logout", headers=self.headers)
            again = self.app_client_second_login()
            self.assertEqual(again.headers["Location"], "/")
        conn = database.get_connection()
        count = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        conn.close()
        self.assertEqual(count, 1)

    def app_client_second_login(self):
        self.headers["X-CSRF-Token"] = self.client.get("/api/auth/csrf").get_json()["csrf_token"]
        return self.google_callback(self.claims())

    def test_google_does_not_take_over_an_existing_password_account(self):
        self.register_and_login("same@example.com")
        self.client.post("/api/auth/logout", headers=self.headers)
        with patch.dict(os.environ, {"FRONTEND_URL": ""}):
            response = self.google_callback(self.claims(email="same@example.com", sub="sub-9"))
        self.assertEqual(response.headers["Location"], "/login?error=account_exists")

    def test_google_failure_is_logged_with_the_reason_and_shows_a_friendly_page(self):
        from authlib.integrations.base_client import OAuthError

        with self.client.session_transaction() as s:
            s["google_state"], s["google_nonce"] = "s1", "n1"
        with patch.dict(os.environ, {"FRONTEND_URL": ""}), \
             patch.object(app_module.google, "authorize_access_token",
                          side_effect=OAuthError(error="invalid_client", description="Unauthorized")), \
             self.assertLogs(app_module.app.logger, level="WARNING") as logs:
            response = self.client.get("/api/auth/google/callback?state=s1&code=SECRETCODE")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?error=google_failed")
        self.assertIn("invalid_client", "\n".join(logs.output))
        self.assertNotIn("SECRETCODE", "\n".join(logs.output))

    def test_google_login_builds_its_own_redirect_address(self):
        with patch.dict(os.environ, {"GOOGLE_REDIRECT_URI": ""}):
            response = self.client.get("/api/auth/google")
        self.assertEqual(response.status_code, 302)
        query = parse_qs(urlparse(response.headers["Location"]).query)
        self.assertEqual(query["redirect_uri"], ["http://localhost/api/auth/google/callback"])

    # ---- password reset link -------------------------------------------------------------
    def test_reset_link_uses_the_site_address_when_not_configured(self):
        self.register_and_login("reset@example.com")
        with patch.dict(os.environ, {"PASSWORD_RESET_URL": "", "FRONTEND_URL": ""}), \
             patch.object(app_module, "send_password_reset_email") as send:
            response = self.client.post("/api/auth/forgot-password", headers=self.headers,
                                        json={"email": "reset@example.com"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(send.call_args[0][1].startswith("http://localhost/reset-password?token="))

    # ---- serving the React build ---------------------------------------------------------
    def test_serves_frontend_build_and_keeps_api_json(self):
        with tempfile.TemporaryDirectory() as dist:
            (Path(dist) / "assets").mkdir()
            (Path(dist) / "index.html").write_text("<html>FocusFlow</html>")
            (Path(dist) / "assets" / "app-123.js").write_text("console.log(1)")
            with patch.object(app_module, "FRONTEND_DIST", Path(dist)):
                home = self.client.get("/")
                self.assertIn(b"FocusFlow", home.data)
                self.assertEqual(home.headers["Cache-Control"], "no-cache")
                self.assertIn(b"FocusFlow", self.client.get("/reset-password").data)  # React router path
                asset = self.client.get("/assets/app-123.js")
                self.assertEqual(asset.data, b"console.log(1)")
                self.assertIn("immutable", asset.headers["Cache-Control"])
                missing_api = self.client.get("/api/does-not-exist")
                self.assertEqual(missing_api.status_code, 404)
                self.assertEqual(missing_api.get_json()["status"], "error")
                self.assertEqual(self.client.get("/..%2f..%2fapp.py").status_code, 200)  # falls back to index
                self.assertNotIn(b"Flask", self.client.get("/..%2f..%2fapp.py").data)
        self.assertEqual(self.client.get("/api/health").headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.client.get("/api/health").headers["Cache-Control"], "no-store")


if __name__ == "__main__":
    unittest.main()


class GroqModelFallbackTests(unittest.TestCase):
    def test_retired_model_falls_back_to_the_next_one(self):
        class Gone(app_module.NotFoundError):
            def __init__(self):  # skip the HTTP-response arguments of the real exception
                pass

        tried = []

        class FakeCompletions:
            def create(self, model, **kwargs):
                tried.append(model)
                if model == "llama-3.3-70b-versatile":
                    raise Gone()
                message = type("M", (), {"content": "Plan: focus on DSA today."})()
                return type("C", (), {"choices": [type("Ch", (), {"message": message})()]})()

        class FakeGroq:
            def __init__(self, *args, **kwargs):
                self.chat = type("Chat", (), {"completions": FakeCompletions()})()

            def close(self):
                pass

        with patch.dict(os.environ, {"GROQ_API_KEY": "key", "GROQ_MODEL": "llama-3.3-70b-versatile"}), \
             patch.object(app_module, "Groq", FakeGroq):
            text, error = app_module.generate_groq_response("help", {})
        self.assertEqual((text, error), ("Plan: focus on DSA today.", None))
        self.assertEqual(tried, ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"])

    def test_default_model_is_the_current_one(self):
        with patch.dict(os.environ, {"GROQ_MODEL": ""}):
            self.assertEqual(app_module.GROQ_DEFAULT_MODEL, "openai/gpt-oss-120b")
