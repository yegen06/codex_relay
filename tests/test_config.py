import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from codex_relay.config import Settings


class SettingsTest(unittest.TestCase):
    def test_settings_from_env_uses_defaults_and_required_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            env_file = Path(tmp_dir) / "missing.env"
            with mock.patch.dict(
                os.environ,
                {
                    "FEISHU_APP_ID": "cli_app",
                    "FEISHU_APP_SECRET": "secret",
                    "CODEX_BIN": "/usr/bin/codex",
                },
                clear=True,
            ):
                settings = Settings.from_env(env_file=env_file)

        self.assertEqual(settings.feishu_app_id, "cli_app")
        self.assertEqual(settings.feishu_app_secret, "secret")
        self.assertEqual(settings.codex_bin, "/usr/bin/codex")
        self.assertEqual(settings.sqlite_path, "var/relay.sqlite3")
        self.assertEqual(settings.session_max_turns, 6)
        self.assertEqual(settings.codex_timeout_seconds, 300)
        self.assertEqual(settings.codex_background_timeout_seconds, 1800)
        self.assertEqual(settings.long_job_max_attempts, 3)
        self.assertEqual(settings.prompt_max_chars, 12000)
        self.assertIn(str(Path.cwd()), settings.file_send_allowed_roots)
        self.assertIn("/tmp", settings.file_send_allowed_roots)
        self.assertEqual(settings.file_send_max_bytes, 30 * 1024 * 1024)

    def test_settings_from_env_reads_local_dotenv_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            env_file = Path(tmp_dir) / ".env"
            env_file.write_text(
                "\n".join(
                    [
                        "FEISHU_APP_ID=cli_file",
                        "FEISHU_APP_SECRET=file_secret",
                        "CODEX_BIN=/usr/local/bin/codex",
                        "SESSION_MAX_TURNS=7",
                        "CODEX_TIMEOUT_SECONDS=240",
                        "CODEX_BACKGROUND_TIMEOUT_SECONDS=1200",
                        "LONG_JOB_MAX_ATTEMPTS=5",
                        "PROMPT_MAX_CHARS=9000",
                        "FILE_SEND_ALLOWED_ROOTS=/tmp:/var/tmp",
                        "FILE_SEND_MAX_BYTES=12345",
                    ]
                ),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                settings = Settings.from_env(env_file=env_file)

        self.assertEqual(settings.feishu_app_id, "cli_file")
        self.assertEqual(settings.feishu_app_secret, "file_secret")
        self.assertEqual(settings.codex_bin, "/usr/local/bin/codex")
        self.assertEqual(settings.session_max_turns, 7)
        self.assertEqual(settings.codex_timeout_seconds, 240)
        self.assertEqual(settings.codex_background_timeout_seconds, 1200)
        self.assertEqual(settings.long_job_max_attempts, 5)
        self.assertEqual(settings.prompt_max_chars, 9000)
        self.assertEqual(settings.file_send_allowed_roots, ("/tmp", "/var/tmp"))
        self.assertEqual(settings.file_send_max_bytes, 12345)
