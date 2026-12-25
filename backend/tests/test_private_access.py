import os
import secrets
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import envfile
from app.auth import create_access_token
from app.fetch_tickets import inventory
from app.main import app


class PrivateAccessTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AUTH_JWT_SECRET=secrets.token_urlsafe(40)))
        os.environ.pop(envfile.PRIVATE_LOG_USERS, None)
        self.path = Path(self.enterContext(TemporaryDirectory())) / ".env"
        self.enterContext(patch.object(envfile, "ENV_FILE", self.path))
        self.path.write_text("TICKET_PRIVATE_LOG_USERS='reader, admin'\n")
        envfile.load_env(self.path)
        self.client = self.enterContext(TestClient(app))
        self.client.headers["Authorization"] = "Bearer " + create_access_token("admin")[0]
        self.url = "/v2/tickets/inventory/30144/logs/private"

    @patch.object(inventory, "logs")
    def test_same_token_loses_access_before_lookup(self, logs):
        logs.return_value = {"total": 0, "items": []}
        self.assertEqual(self.client.get(self.url).status_code, 200)
        logs.return_value = None
        self.assertEqual(self.client.get(self.url).status_code, 404)
        logs.reset_mock()
        for remaining in ("reader", "", "administrator"):
            self.path.write_text(f"TICKET_PRIVATE_LOG_USERS={remaining}\n")
            self.assertEqual(self.client.get(self.url).status_code, 403)
        self.path.write_text("# setting removed\n")
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.path.unlink()
        self.assertEqual(self.client.get(self.url).status_code, 403)
        logs.assert_not_called()
        self.path.write_text("TICKET_PRIVATE_LOG_USERS=admin\n")
        self.assertEqual(self.client.get(self.url).status_code, 404)
        logs.assert_called_once_with(30144, "private", 1, 20)

    def test_process_environment_takes_precedence(self):
        with patch.dict(os.environ, TICKET_PRIVATE_LOG_USERS=""):
            self.assertFalse(inventory.private_access("admin"))
        with patch.dict(os.environ, TICKET_PRIVATE_LOG_USERS="other"):
            self.assertTrue(inventory.private_access("other"))
            self.assertFalse(inventory.private_access("admin"))
