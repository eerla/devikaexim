"""Offline tests. No Google, OpenAI or BigQuery calls."""
import os
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.auth.exceptions import TransportError

from api import main


class AdminAccessTest(unittest.TestCase):
    paths = ("/api/reports", "/api/reports/parse", "/api/reports/parse-image", "/api/reports/json")
    headers = {"Authorization": "Bearer test-id-token"}

    def setUp(self):
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict(os.environ, {
            "GOOGLE_CLIENT_ID": "example.apps.googleusercontent.com",
            "ADMIN_EMAILS": " first@gmail.com, ADMIN@gmail.com ,staff@example.org ",
        }))
        self.verify = self.enterContext(patch.object(main.id_token, "verify_oauth2_token"))
        self.verify.return_value = {
            "sub": "1234", "email": "admin@gmail.com", "email_verified": True,
            "exp": int(time.time()) + 3600,
        }
        self.enterContext(patch.object(main, "get_bq_client"))
        self.write = self.enterContext(patch.object(main, "write_report", return_value={
            "chilli_prices_count": 1, "historical_count": 1
        }))
        self.enterContext(patch.object(main, "OPENAI_API_KEY", ""))

    def check_denied(self, headers, status):
        for path in self.paths:
            with self.subTest(path=path):
                response = self.client.post(path, json={"raw_text": "example",
                    "image_base64": "example", "report_date": "18.12.2026"}, headers=headers)
                self.assertEqual(response.status_code, status)
        self.assertEqual(self.client.get("/api/admin/me", headers=headers).status_code, status)
        self.write.assert_not_called()

    def test_no_configuration(self):
        for name in ("GOOGLE_CLIENT_ID", "ADMIN_EMAILS"):
            with patch.dict(os.environ, {name: ""}):
                self.check_denied(self.headers, 503)
                self.assertEqual(self.client.get("/api/admin/config").status_code, 503)
        self.verify.assert_not_called()

    def test_missing_or_wrong_scheme(self):
        self.check_denied({}, 401)
        self.check_denied({"Authorization": "Basic bogus"}, 401)
        self.verify.assert_not_called()

    def test_invalid_token_or_google_unavailable(self):
        self.verify.side_effect = ValueError("invalid")
        self.check_denied(self.headers, 401)
        self.verify.side_effect = TransportError("offline")
        self.check_denied(self.headers, 503)

    def test_disallowed_and_expired(self):
        claims = self.verify.return_value.copy()
        for change, status in [
            ({"email": "other@gmail.com"}, 403),
            ({"email_verified": False}, 403),
            ({"email": "staff@example.org"}, 403),
            ({"exp": 1}, 401),
            ({"sub": ""}, 401),
        ]:
            self.verify.return_value = {**claims, **change}
            self.check_denied(self.headers, status)

    def test_access_and_removal(self):
        config = self.client.get("/api/admin/config")
        self.assertEqual(config.json(), {"client_id": os.environ["GOOGLE_CLIENT_ID"]})
        me = self.client.get("/api/admin/me", headers=self.headers)
        self.assertEqual(me.json()["email"], "admin@gmail.com")
        self.assertEqual(self.verify.call_args.kwargs["audience"], config.json()["client_id"])
        for path in self.paths:
            # A valid identity reaches the existing data validation or handler.
            self.assertEqual(self.client.post(path, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.post("/api/reports/json", headers=self.headers,
            json={"report_date": "18.12.2026", "prices": []}).status_code, 200)
        self.write.assert_called_once()
        self.write.reset_mock()
        os.environ["ADMIN_EMAILS"] = "first@gmail.com"
        self.check_denied(self.headers, 403)

    def test_public_routes_and_preflight(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.post("/api/enquiries", json={}).status_code, 422)
        for path in self.paths:
            response = self.client.options(path, headers={
                "Origin": "https://devikaexim.in", "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            })
            self.assertEqual(response.status_code, 200)
            self.assertIn("authorization", response.headers["access-control-allow-headers"].lower())
        self.verify.assert_not_called()
