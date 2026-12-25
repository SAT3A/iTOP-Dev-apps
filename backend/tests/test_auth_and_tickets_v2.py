import base64
import hashlib
import hmac
import json
import os
import time
import unittest
from unittest.mock import MagicMock, patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import (
    TokenConfigError,
    TokenError,
    create_access_token,
    verify_access_token,
)
from app.auth import routes as auth_routes
from app.fetch_tickets import itop_rest
from app.fetch_tickets import routes as ticket_v2_routes

TEST_SECRET = "s" * 40


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class TestTokens(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"AUTH_JWT_SECRET": TEST_SECRET, "AUTH_TOKEN_EXPIRE_MINUTES": "60"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_round_trip(self):
        token, ttl = create_access_token("synthetic.viewer", {"role": "viewer"})
        self.assertEqual(ttl, 3600)
        claims = verify_access_token(token)
        self.assertEqual(claims["sub"], "synthetic.viewer")
        self.assertEqual(claims["role"], "viewer")
        self.assertIn("iat", claims)
        self.assertIn("exp", claims)
        self.assertIn("jti", claims)

    def test_expired_token(self):
        with patch("app.auth.tokens.time.time", return_value=1000):
            token, _ = create_access_token("alice")
        with (
            patch("app.auth.tokens.time.time", return_value=1000 + 3600),
            self.assertRaises(TokenError),
        ):
            verify_access_token(token)

    def test_tampered_payload_or_signature(self):
        token, _ = create_access_token("alice")
        h, p, s = token.split(".")
        fake_payload = _b64(json.dumps({"sub": "admin", "exp": int(time.time()) + 3600}).encode())
        with self.assertRaises(TokenError):
            verify_access_token(f"{h}.{fake_payload}.{s}")
        # Change a significant character so the decoded signature always differs.
        bad_sig = ("A" if s[0] != "A" else "B") + s[1:]
        with self.assertRaises(TokenError):
            verify_access_token(f"{h}.{p}.{bad_sig}")

    def test_alg_none_rejected(self):
        h = _b64(json.dumps({"alg": "none", "typ": "JWT"}, separators=(",", ":")).encode())
        p = _b64(json.dumps({"sub": "alice", "exp": int(time.time()) + 3600}, separators=(",", ":")).encode())
        sig = _b64(hmac.new(TEST_SECRET.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest())
        with self.assertRaises(TokenError):
            verify_access_token(f"{h}.{p}.{sig}")

    def test_missing_or_short_secret(self):
        with (
            patch.dict(os.environ, {"AUTH_JWT_SECRET": ""}, clear=False),
            self.assertRaises(TokenConfigError),
        ):
            create_access_token("alice")
        with (
            patch.dict(os.environ, {"AUTH_JWT_SECRET": "too-short"}, clear=False),
            self.assertRaises(TokenConfigError),
        ):
            create_access_token("alice")


class TestItopCheckCredentials(unittest.TestCase):
    def _mock_response(self, status=200, json_body=None, raise_status=False):
        resp = MagicMock()
        resp.status_code = status
        resp.json.return_value = json_body
        if raise_status:
            request = httpx.Request("POST", "https://itop.example.invalid/webservices/rest.php")
            resp.raise_for_status.side_effect = httpx.HTTPStatusError("err", request=request, response=resp)
        else:
            resp.raise_for_status.return_value = None
        return resp

    def test_authorized_true(self):
        with (
            itop_rest.ItopApi(base_url="https://itop.example.invalid", token="svc") as api,
            patch.object(api.http, "post", return_value=self._mock_response(json_body={"code": 0, "authorized": True})),
        ):
            self.assertTrue(api.check_credentials("alice", "secret"))

    def test_authorized_false(self):
        with (
            itop_rest.ItopApi(base_url="https://itop.example.invalid", token="svc") as api,
            patch.object(api.http, "post", return_value=self._mock_response(json_body={"code": 0, "authorized": False})),
        ):
            self.assertFalse(api.check_credentials("alice", "wrong"))

    def test_itop_error_code(self):
        with (
            itop_rest.ItopApi(base_url="https://itop.example.invalid", token="svc") as api,
            patch.object(api.http, "post", return_value=self._mock_response(json_body={"code": 1, "message": "Invalid login"})),
            self.assertRaises(itop_rest.ItopError),
        ):
            api.check_credentials("alice", "secret")

    def test_http_error(self):
        with (
            itop_rest.ItopApi(base_url="https://itop.example.invalid", token="svc") as api,
            patch.object(api.http, "post", return_value=self._mock_response(status=500, raise_status=True)),
            self.assertRaises(itop_rest.ItopError),
        ):
            api.check_credentials("alice", "secret")


class TestAuthAndTicketsV2Routes(unittest.TestCase):
    def setUp(self):
        auth_routes.reset_rate_limit()
        self.env = patch.dict(os.environ, {"AUTH_JWT_SECRET": TEST_SECRET, "AUTH_TOKEN_EXPIRE_MINUTES": "60"})
        self.env.start()
        app = FastAPI()
        app.include_router(auth_routes.router)
        app.include_router(ticket_v2_routes.router)
        self.client = TestClient(app)

    def tearDown(self):
        auth_routes.reset_rate_limit()
        self.env.stop()

    def _fake_itop_cls(self, authorized=True, error=None):
        instance = MagicMock()
        instance.__enter__.return_value = instance
        instance.__exit__.return_value = False
        if error is not None:
            instance.check_credentials.side_effect = error
        else:
            instance.check_credentials.return_value = authorized
        return MagicMock(return_value=instance)

    def test_tickets_v2_requires_token(self):
        self.assertEqual(self.client.get("/v2/tickets").status_code, 401)
        res = self.client.get("/v2/tickets", headers={"Authorization": "Bearer invalid.token.here"})
        self.assertEqual(res.status_code, 401)

    def test_login_wrong_creds(self):
        with patch("app.auth.routes.ItopApi", self._fake_itop_cls(authorized=False)):
            res = self.client.post("/auth/login", json={"username": "alice", "password": "wrong"})
        self.assertEqual(res.status_code, 401)

    def test_login_itop_error(self):
        with patch("app.auth.routes.ItopApi", self._fake_itop_cls(error=itop_rest.ItopError("down"))):
            res = self.client.post("/auth/login", json={"username": "alice", "password": "pw"})
        self.assertEqual(res.status_code, 502)

    def test_login_me_and_protected_tickets(self):
        with patch("app.auth.routes.ItopApi", self._fake_itop_cls(authorized=True)):
            login_res = self.client.post("/auth/login", json={"username": "alice", "password": "pw"})
        self.assertEqual(login_res.status_code, 200)
        body = login_res.json()
        self.assertEqual(body["token_type"], "bearer")
        self.assertEqual(body["username"], "alice")
        self.assertEqual(body["expires_in"], 3600)
        headers = {"Authorization": f"Bearer {body['access_token']}"}

        me_res = self.client.get("/auth/me", headers=headers)
        self.assertEqual(me_res.status_code, 200)
        self.assertEqual(me_res.json()["username"], "alice")

        fake_list = {"total": 1, "page": 1, "limit": 25, "items": [{"id": 1, "ref": "R-038162"}]}
        fake_detail = {"id": 1, "ref": "R-038162", "title": "Test"}
        with patch("app.fetch_tickets.routes.service.get_tickets", return_value=fake_list), \
             patch("app.fetch_tickets.routes.service.get_ticket", return_value=fake_detail):
            list_res = self.client.get("/v2/tickets", headers=headers)
            detail_res = self.client.get("/v2/tickets/R-038162", headers=headers)
        self.assertEqual(list_res.status_code, 200)
        self.assertEqual(list_res.json(), fake_list)
        self.assertEqual(detail_res.status_code, 200)
        self.assertEqual(detail_res.json(), fake_detail)

    def test_login_rate_limit(self):
        with patch("app.auth.routes.ItopApi", self._fake_itop_cls(authorized=False)):
            for _ in range(auth_routes.LOGIN_MAX_FAILURES):
                res = self.client.post("/auth/login", json={"username": "alice", "password": "wrong"})
                self.assertEqual(res.status_code, 401)
            blocked = self.client.post("/auth/login", json={"username": "alice", "password": "wrong"})
            self.assertEqual(blocked.status_code, 429)

    def test_ticket_query_parameters(self):
        with patch("app.auth.routes.ItopApi", self._fake_itop_cls()):
            login = self.client.post("/auth/login", json={"username": "alice", "password": "pw"})
        headers = {"Authorization": "Bearer " + login.json()["access_token"]}
        with patch("app.fetch_tickets.service.ItopApi") as factory:
            get = factory.return_value.__enter__.return_value.get
            get.return_value = (5, [{"ref": "R-123"}])
            result = self.client.get("/v2/tickets?status=assigned&limit=2&page=3", headers=headers)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json(), {"total": 5, "page": 3, "limit": 2, "items": [{"ref": "R-123"}]})
            self.assertEqual(get.call_args.args[0], "SELECT UserRequest WHERE status = 'assigned'")
            self.assertEqual(get.call_args.kwargs, {"limit": 2, "page": 3})
            for query in ("status=invalid", "limit=101", "page=0"):
                self.assertEqual(self.client.get("/v2/tickets?" + query, headers=headers).status_code, 422)
            get.assert_called_once()

    def test_main_app_registers_routes(self):
        from app.main import app as main_app
        paths = main_app.openapi()["paths"]
        self.assertEqual(set(paths), {
            "/health", "/auth/login", "/auth/me",
            "/v2/tickets", "/v2/tickets/{ref}", "/v2/tickets/sync",
            "/v2/tickets/sync/latest", "/v2/tickets/sync/{sync_id}",
            "/v2/tickets/inventory", "/v2/tickets/inventory/{ticket_id}",
            "/v2/tickets/inventory/by-ref/{ticket_ref}",
            "/v2/tickets/inventory/{ticket_id}/logs/{kind}",
        })


if __name__ == "__main__":
    unittest.main()
