import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.envfile import load_env, parse_env  # noqa: E402


class EnvFileTest(unittest.TestCase):
    def test_parse(self):
        text = "\ufeff# komentar\n\nOUTLINE_URL=https://wiki.example\nexport A=1\nQ=\"a b # c\"\nS='x'\nC=val # catatan\nBAD LINE\n1X=no\nEMPTY=\n"
        values = parse_env(text.lstrip("\ufeff"))
        self.assertEqual(values, {
            "OUTLINE_URL": "https://wiki.example", "A": "1", "Q": "a b # c", "S": "x", "C": "val", "EMPTY": "",
        })

    def test_load_does_not_override_existing_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("T_ENV_NEW=from-file\nT_ENV_OLD=from-file\n", encoding="utf-8-sig")
            os.environ.pop("T_ENV_NEW", None)
            os.environ["T_ENV_OLD"] = "from-shell"
            try:
                self.assertEqual(load_env(path), ["T_ENV_NEW"])
                self.assertEqual(os.environ["T_ENV_NEW"], "from-file")
                self.assertEqual(os.environ["T_ENV_OLD"], "from-shell")
            finally:
                os.environ.pop("T_ENV_NEW", None)
                os.environ.pop("T_ENV_OLD", None)

    def test_missing_file_is_ignored(self):
        self.assertEqual(load_env(Path("does-not-exist") / ".env"), [])


if __name__ == "__main__":
    unittest.main()
