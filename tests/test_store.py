import tempfile
import unittest

from codex_relay.store import RelayStore


class RelayStoreTest(unittest.TestCase):
    def test_store_persists_messages_and_limits_recent_turns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            session_id = store.get_or_create_session("chat_1")
            for idx in range(5):
                store.add_message(session_id, "user", f"user-{idx}")
                store.add_message(session_id, "assistant", f"assistant-{idx}")

            recent = store.list_recent_messages("chat_1", max_turns=2)

        self.assertEqual(
            [item.content for item in recent],
            ["user-3", "assistant-3", "user-4", "assistant-4"],
        )

    def test_processed_events_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")

            self.assertFalse(store.is_event_processed("evt-1"))

            store.mark_event_processed("evt-1", "chat_1")

            self.assertTrue(store.is_event_processed("evt-1"))

    def test_session_summary_persists_across_store_instances(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = f"{tmp_dir}/relay.sqlite3"
            first_store = RelayStore(db_path)
            first_store.get_or_create_session("chat_1")
            first_store.set_session_summary("chat_1", "User prefers Chinese replies.")

            second_store = RelayStore(db_path)

            self.assertEqual(
                second_store.get_session_summary("chat_1"),
                "User prefers Chinese replies.",
            )

    def test_memories_persist_and_are_ordered_by_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = f"{tmp_dir}/relay.sqlite3"
            first_store = RelayStore(db_path)
            first_store.set_memory("project", "Relay uses Feishu long connection.")
            first_store.set_memory("user", "User prefers concise Chinese replies.")

            second_store = RelayStore(db_path)

            self.assertEqual(
                second_store.list_memories(),
                [
                    ("project", "Relay uses Feishu long connection."),
                    ("user", "User prefers concise Chinese replies."),
                ],
            )

    def test_jobs_can_be_created_updated_fetched_and_listed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")

            first_id = store.create_job("chat_1", "long task", "om_1")
            second_id = store.create_job("chat_1", "newer task", "om_2")
            store.update_job(
                first_id,
                "succeeded",
                result_text="job result",
                error_text="",
                finished=True,
            )

            first = store.get_job(first_id)
            recent = store.list_jobs("chat_1", limit=5)

        self.assertIsNotNone(first)
        self.assertEqual(first.id, first_id)
        self.assertEqual(first.chat_id, "chat_1")
        self.assertEqual(first.prompt, "long task")
        self.assertEqual(first.source_message_id, "om_1")
        self.assertEqual(first.status, "succeeded")
        self.assertEqual(first.result_text, "job result")
        self.assertEqual([job.id for job in recent], [second_id, first_id])

    def test_running_jobs_can_be_marked_failed_on_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            running_id = store.create_job("chat_1", "running task", "om_1")
            done_id = store.create_job("chat_1", "done task", "om_2")
            store.update_job(done_id, "succeeded", result_text="done", finished=True)

            store.mark_running_jobs_failed("Relay restarted before this job finished.")

            running = store.get_job(running_id)
            done = store.get_job(done_id)

        self.assertEqual(running.status, "failed")
        self.assertEqual(running.error_text, "Relay restarted before this job finished.")
        self.assertIsNotNone(running.finished_at)
        self.assertEqual(done.status, "succeeded")

    def test_long_jobs_and_attempts_can_be_created_updated_fetched_and_listed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")

            first_id = store.create_long_job("chat_1", "long task", "om_1", max_attempts=3)
            second_id = store.create_long_job("chat_1", "newer long task", "om_2", max_attempts=2)
            attempt_id = store.create_long_job_attempt(first_id, attempt_number=1)
            store.update_long_job_attempt(
                attempt_id,
                "timed_out",
                result_text="",
                error_text="timed out",
                finished=True,
            )
            store.update_long_job(
                first_id,
                "succeeded",
                result_text="final result",
                error_text="",
                finished=True,
            )

            first = store.get_long_job(first_id)
            attempts = store.list_long_job_attempts(first_id)
            recent = store.list_long_jobs("chat_1", limit=5)

        self.assertIsNotNone(first)
        self.assertEqual(first.id, first_id)
        self.assertEqual(first.chat_id, "chat_1")
        self.assertEqual(first.prompt, "long task")
        self.assertEqual(first.source_message_id, "om_1")
        self.assertEqual(first.status, "succeeded")
        self.assertEqual(first.result_text, "final result")
        self.assertEqual(first.max_attempts, 3)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0].long_job_id, first_id)
        self.assertEqual(attempts[0].attempt_number, 1)
        self.assertEqual(attempts[0].status, "timed_out")
        self.assertEqual([job.id for job in recent], [second_id, first_id])

    def test_running_long_jobs_can_be_marked_interrupted_on_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            running_id = store.create_long_job("chat_1", "running long task", "om_1", max_attempts=3)
            attempt_id = store.create_long_job_attempt(running_id, attempt_number=1)
            done_id = store.create_long_job("chat_1", "done long task", "om_2", max_attempts=3)
            store.update_long_job(done_id, "succeeded", result_text="done", finished=True)

            store.mark_running_long_jobs_interrupted("Relay restarted before this long job finished.")

            running = store.get_long_job(running_id)
            attempts = store.list_long_job_attempts(running_id)
            done = store.get_long_job(done_id)

        self.assertEqual(running.status, "interrupted")
        self.assertEqual(running.error_text, "Relay restarted before this long job finished.")
        self.assertIsNotNone(running.finished_at)
        self.assertEqual(attempts[0].status, "interrupted")
        self.assertIsNotNone(attempts[0].finished_at)
        self.assertEqual(done.status, "succeeded")
