import concurrent.futures
import tempfile
import unittest

from codex_relay.app import BackgroundLoop, open_store
from codex_relay.store import RelayStore


class BackgroundLoopTest(unittest.TestCase):
    def test_logs_background_task_failures(self) -> None:
        future = concurrent.futures.Future()
        future.set_exception(RuntimeError("boom"))

        with self.assertLogs("codex_relay.app", level="ERROR") as logs:
            BackgroundLoop._log_future_failure(future)

        self.assertIn("Background relay task failed", "\n".join(logs.output))

    def test_open_store_marks_stale_running_jobs_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = f"{tmp_dir}/relay.sqlite3"
            first_store = RelayStore(db_path)
            job_id = first_store.create_job("chat-1", "stale task", "om_1")

            store = open_store(db_path)
            job = store.get_job(job_id)

        self.assertEqual(job.status, "failed")
        self.assertEqual(job.error_text, "Relay restarted before this job finished.")

    def test_open_store_marks_stale_running_long_jobs_interrupted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = f"{tmp_dir}/relay.sqlite3"
            first_store = RelayStore(db_path)
            long_job_id = first_store.create_long_job("chat-1", "stale long task", "om_1")
            attempt_id = first_store.create_long_job_attempt(long_job_id, 1)

            store = open_store(db_path)
            long_job = store.get_long_job(long_job_id)
            attempts = store.list_long_job_attempts(long_job_id)

        self.assertEqual(long_job.status, "interrupted")
        self.assertEqual(long_job.error_text, "Relay restarted before this long job finished.")
        self.assertEqual(attempts[0].id, attempt_id)
        self.assertEqual(attempts[0].status, "interrupted")
