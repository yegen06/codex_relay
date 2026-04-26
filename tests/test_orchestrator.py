import asyncio
from dataclasses import dataclass
import logging
import pathlib
import tempfile
import unittest

from codex_relay.models import IncomingChatMessage
from codex_relay.orchestrator import RelayOrchestrator
from codex_relay.file_sending import FileSendPolicy
from codex_relay.store import RelayStore


@dataclass
class FakeRunnerResult:
    ok: bool = True
    reply_text: str = "assistant reply"
    stderr: str = ""
    timed_out: bool = False
    return_code: int = 0


class FakeRunner:
    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.image_paths: list[list[pathlib.Path]] = []

    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        self.prompts.append(prompt)
        self.image_paths.append(list(image_paths or []))
        return FakeRunnerResult()


class FileMarkerRunner:
    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        return FakeRunnerResult(reply_text="Here is the file.\n[send_file:report.txt]")


class BackgroundFileMarkerRunner:
    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        return FakeRunnerResult(reply_text="Background file ready.\n[send_file:report.txt]")


class BlockingRunner:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.prompts: list[str] = []

    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        self.prompts.append(prompt)
        self.started.set()
        await self.release.wait()
        return FakeRunnerResult(reply_text="first reply")


class ExplodingRunner:
    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        raise RuntimeError("codex crashed")


class TimeoutRunner:
    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        return FakeRunnerResult(
            ok=False,
            reply_text="",
            stderr="timed out",
            timed_out=True,
            return_code=-1,
        )


class RetryThenSuccessRunner:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        self.prompts.append(prompt)
        if len(self.prompts) == 1:
            return FakeRunnerResult(
                ok=False,
                reply_text="",
                stderr="timed out",
                timed_out=True,
                return_code=-1,
            )
        return FakeRunnerResult(reply_text="long result")


class AlwaysTimeoutRunner:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        self.prompts.append(prompt)
        return FakeRunnerResult(
            ok=False,
            reply_text="",
            stderr="timed out",
            timed_out=True,
            return_code=-1,
        )


class BackgroundAwareRunner:
    def __init__(self) -> None:
        self.job_started = asyncio.Event()
        self.release_job = asyncio.Event()
        self.prompts: list[str] = []

    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        self.prompts.append(prompt)
        if "long background task" in prompt and not self.job_started.is_set():
            self.job_started.set()
            await self.release_job.wait()
            return FakeRunnerResult(reply_text="job result")
        return FakeRunnerResult(reply_text="normal reply")


class NamedRunner:
    def __init__(self, reply_text: str) -> None:
        self.reply_text = reply_text
        self.prompts: list[str] = []

    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        self.prompts.append(prompt)
        return FakeRunnerResult(reply_text=self.reply_text)


class BlockingLongJobRunner:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.prompts: list[str] = []

    async def run_prompt(self, prompt: str, image_paths=None) -> FakeRunnerResult:
        self.prompts.append(prompt)
        self.started.set()
        await self.release.wait()
        return FakeRunnerResult(reply_text="long job result")


class FakeReplySender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.sent_files: list[tuple[str, pathlib.Path]] = []

    async def send_text(self, chat_id: str, text: str) -> None:
        self.sent.append((chat_id, text))

    async def send_file(self, chat_id: str, path: pathlib.Path) -> None:
        self.sent_files.append((chat_id, path))


class RelayOrchestratorTest(unittest.IsolatedAsyncioTestCase):
    async def test_orchestrator_processes_private_message_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = FakeRunner()
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(store, runner, reply_sender, session_max_turns=4)
            event = IncomingChatMessage(
                event_id="evt-1",
                chat_id="chat-1",
                message_id="om_1",
                sender_id="ou_1",
                chat_type="p2p",
                text="hello",
            )

            await orchestrator.handle_message(event)
            await orchestrator.handle_message(event)

        self.assertEqual(len(runner.prompts), 1)
        self.assertEqual(reply_sender.sent, [("chat-1", "assistant reply")])

    async def test_orchestrator_injects_persistent_memory_into_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            store.get_or_create_session("chat-1")
            store.set_session_summary("chat-1", "Earlier we configured Feishu permissions.")
            store.set_memory("user", "User prefers concise Chinese replies.")
            runner = FakeRunner()
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(store, runner, reply_sender, session_max_turns=4)
            event = IncomingChatMessage(
                event_id="evt-memory",
                chat_id="chat-1",
                message_id="om_memory",
                sender_id="ou_1",
                chat_type="p2p",
                text="what do you remember?",
            )

            await orchestrator.handle_message(event)

        self.assertEqual(len(runner.prompts), 1)
        self.assertIn("Long-term memory:", runner.prompts[0])
        self.assertIn("user: User prefers concise Chinese replies.", runner.prompts[0])
        self.assertIn("Conversation summary:", runner.prompts[0])
        self.assertIn("Earlier we configured Feishu permissions.", runner.prompts[0])

    async def test_orchestrator_queues_second_message_while_chat_is_busy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = BlockingRunner()
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(store, runner, reply_sender, session_max_turns=4)
            first = IncomingChatMessage(
                event_id="evt-1",
                chat_id="chat-1",
                message_id="om_1",
                sender_id="ou_1",
                chat_type="p2p",
                text="first",
            )
            second = IncomingChatMessage(
                event_id="evt-2",
                chat_id="chat-1",
                message_id="om_2",
                sender_id="ou_1",
                chat_type="p2p",
                text="second",
            )

            first_task = asyncio.create_task(orchestrator.handle_message(first))
            await runner.started.wait()
            second_task = asyncio.create_task(orchestrator.handle_message(second))
            await asyncio.sleep(0)
            runner.release.set()
            await first_task
            await second_task

        self.assertEqual(len(runner.prompts), 2)
        self.assertEqual(
            reply_sender.sent,
            [("chat-1", "first reply"), ("chat-1", "first reply")],
        )

    async def test_orchestrator_rechecks_processed_event_after_waiting_for_chat_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = BlockingRunner()
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(store, runner, reply_sender, session_max_turns=4)
            event = IncomingChatMessage(
                event_id="evt-1",
                chat_id="chat-1",
                message_id="om_1",
                sender_id="ou_1",
                chat_type="p2p",
                text="hello",
            )

            first_task = asyncio.create_task(orchestrator.handle_message(event))
            await runner.started.wait()
            duplicate_task = asyncio.create_task(orchestrator.handle_message(event))
            await asyncio.sleep(0)
            runner.release.set()
            await first_task
            await duplicate_task

        self.assertEqual(len(runner.prompts), 1)
        self.assertEqual(reply_sender.sent, [("chat-1", "first reply")])

    async def test_orchestrator_logs_reply_delivery_failure_without_crashing(self) -> None:
        class FailingReplySender:
            async def send_text(self, chat_id: str, text: str) -> None:
                raise RuntimeError("Access denied")

        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = FakeRunner()
            orchestrator = RelayOrchestrator(
                store,
                runner,
                FailingReplySender(),
                session_max_turns=4,
            )
            event = IncomingChatMessage(
                event_id="evt-1",
                chat_id="chat-1",
                message_id="om_1",
                sender_id="ou_1",
                chat_type="p2p",
                text="hello",
            )

            with self.assertLogs("codex_relay.orchestrator", level=logging.ERROR) as logs:
                await orchestrator.handle_message(event)

            messages = store.list_recent_messages("chat-1", 4)

        self.assertEqual([item.role for item in messages], ["user", "assistant"])
        self.assertIn("Failed to send Feishu reply", "\n".join(logs.output))

    async def test_orchestrator_turns_runner_exception_into_failure_reply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                ExplodingRunner(),
                reply_sender,
                session_max_turns=4,
            )
            event = IncomingChatMessage(
                event_id="evt-1",
                chat_id="chat-1",
                message_id="om_1",
                sender_id="ou_1",
                chat_type="p2p",
                text="hello",
            )

            with self.assertLogs("codex_relay.orchestrator", level=logging.ERROR) as logs:
                await orchestrator.handle_message(event)

            messages = store.list_recent_messages("chat-1", 4)
            is_processed = store.is_event_processed("evt-1")

        self.assertEqual(
            reply_sender.sent,
            [("chat-1", "The Codex request failed. Please try again.")],
        )
        self.assertEqual([item.role for item in messages], ["user"])
        self.assertTrue(is_processed)
        self.assertIn("Codex runner failed", "\n".join(logs.output))

    async def test_orchestrator_does_not_store_timeout_reply_as_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                TimeoutRunner(),
                reply_sender,
                session_max_turns=4,
            )
            event = IncomingChatMessage(
                event_id="evt-1",
                chat_id="chat-1",
                message_id="om_1",
                sender_id="ou_1",
                chat_type="p2p",
                text="hello",
            )

            await orchestrator.handle_message(event)

            messages = store.list_recent_messages("chat-1", 4)

        self.assertEqual(
            reply_sender.sent,
            [("chat-1", "The Codex request timed out. Please try again with a shorter prompt.")],
        )
        self.assertEqual([item.role for item in messages], ["user"])

    async def test_orchestrator_downloads_image_and_passes_it_to_runner(self) -> None:
        class FakeImageDownloader:
            async def download_image(self, message_id: str, image_key: str):
                self.message_id = message_id
                self.image_key = image_key
                return pathlib.Path("/tmp/photo.png")

        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = FakeRunner()
            reply_sender = FakeReplySender()
            downloader = FakeImageDownloader()
            orchestrator = RelayOrchestrator(
                store,
                runner,
                reply_sender,
                session_max_turns=4,
                image_downloader=downloader,
            )
            event = IncomingChatMessage(
                event_id="evt-img",
                chat_id="chat-1",
                message_id="om_img",
                sender_id="ou_1",
                chat_type="p2p",
                text="请分析这张图片。",
                image_key="img_v3_abc",
            )

            await orchestrator.handle_message(event)

        self.assertEqual(downloader.message_id, "om_img")
        self.assertEqual(downloader.image_key, "img_v3_abc")
        self.assertEqual(runner.image_paths, [[pathlib.Path("/tmp/photo.png")]])

    async def test_orchestrator_reports_image_download_failure_without_running_codex(self) -> None:
        class FailingImageDownloader:
            async def download_image(self, message_id: str, image_key: str):
                raise RuntimeError("Feishu image download failed")

        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = FakeRunner()
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                runner,
                reply_sender,
                session_max_turns=4,
                image_downloader=FailingImageDownloader(),
            )
            event = IncomingChatMessage(
                event_id="evt-img-fail",
                chat_id="chat-1",
                message_id="om_img_fail",
                sender_id="ou_1",
                chat_type="p2p",
                text="请分析这张图片。",
                image_key="img_v3_bad",
            )

            with self.assertLogs("codex_relay.orchestrator", level=logging.ERROR) as logs:
                await orchestrator.handle_message(event)

            messages = store.list_recent_messages("chat-1", 4)
            is_processed = store.is_event_processed("evt-img-fail")

        self.assertEqual(runner.prompts, [])
        self.assertEqual(
            reply_sender.sent,
            [("chat-1", "The image could not be downloaded. Please try again.")],
        )
        self.assertEqual([item.role for item in messages], ["user"])
        self.assertTrue(is_processed)
        self.assertIn("Image download failed", "\n".join(logs.output))

    async def test_background_job_does_not_block_normal_messages_and_sends_result_later(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = BackgroundAwareRunner()
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(store, runner, reply_sender, session_max_turns=4)
            job_event = IncomingChatMessage(
                event_id="evt-job",
                chat_id="chat-1",
                message_id="om_job",
                sender_id="ou_1",
                chat_type="p2p",
                text="/job long background task",
            )
            normal_event = IncomingChatMessage(
                event_id="evt-normal",
                chat_id="chat-1",
                message_id="om_normal",
                sender_id="ou_1",
                chat_type="p2p",
                text="ping",
            )

            job_task = asyncio.create_task(orchestrator.handle_message(job_event))
            await asyncio.sleep(0.05)
            if not job_task.done():
                job_task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await job_task
                self.fail("/job should acknowledge without waiting for the Codex run")
            await job_task
            await asyncio.wait_for(runner.job_started.wait(), timeout=0.5)
            await orchestrator.handle_message(normal_event)
            runner.release_job.set()
            await orchestrator.wait_for_background_jobs()

            jobs = store.list_jobs("chat-1")

        self.assertEqual(reply_sender.sent[0], ("chat-1", "Job #1 started. I will send the result here when it finishes."))
        self.assertIn(("chat-1", "normal reply"), reply_sender.sent)
        self.assertEqual(reply_sender.sent[-1], ("chat-1", "Job #1 completed:\n\njob result"))
        self.assertEqual(jobs[0].status, "succeeded")
        self.assertEqual(jobs[0].result_text, "job result")

    async def test_background_job_status_and_list_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            job_id = store.create_job("chat-1", "existing task", "om_old")
            store.update_job(job_id, "succeeded", result_text="done", finished=True)
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(store, FakeRunner(), reply_sender, session_max_turns=4)

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-jobs",
                    chat_id="chat-1",
                    message_id="om_jobs",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/jobs",
                )
            )
            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-status",
                    chat_id="chat-1",
                    message_id="om_status",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text=f"/status {job_id}",
                )
            )

        self.assertIn("#1 succeeded - existing task", reply_sender.sent[0][1])
        self.assertIn("Job #1: succeeded", reply_sender.sent[1][1])
        self.assertIn("Result: done", reply_sender.sent[1][1])

    async def test_background_job_uses_dedicated_background_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            normal_runner = NamedRunner("normal reply")
            background_runner = NamedRunner("background reply")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                normal_runner,
                reply_sender,
                session_max_turns=4,
                background_runner=background_runner,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-job",
                    chat_id="chat-1",
                    message_id="om_job",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/job run in background",
                )
            )
            await orchestrator.wait_for_background_jobs()

        self.assertEqual(normal_runner.prompts, [])
        self.assertEqual(len(background_runner.prompts), 1)
        self.assertEqual(reply_sender.sent[-1], ("chat-1", "Job #1 completed:\n\nbackground reply"))

    async def test_background_job_send_file_marker_sends_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = pathlib.Path(tmp_dir)
            report = root / "report.txt"
            report.write_text("report", encoding="utf-8")
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                FakeRunner(),
                reply_sender,
                session_max_turns=4,
                background_runner=BackgroundFileMarkerRunner(),
                file_send_policy=FileSendPolicy([root], max_bytes=30),
                file_send_base_dir=root,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-job-file",
                    chat_id="chat-1",
                    message_id="om_job_file",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/job create report",
                )
            )
            await orchestrator.wait_for_background_jobs()

        self.assertEqual(reply_sender.sent[-1], ("chat-1", "Job #1 completed:\n\nBackground file ready."))
        self.assertEqual(reply_sender.sent_files, [("chat-1", report.resolve())])

    async def test_background_job_cancel_command_cancels_running_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = BackgroundAwareRunner()
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(store, runner, reply_sender, session_max_turns=4)
            job_task = asyncio.create_task(orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-job",
                    chat_id="chat-1",
                    message_id="om_job",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/job long background task",
                )
            ))
            await asyncio.sleep(0.05)
            if not job_task.done():
                job_task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await job_task
                self.fail("/job should acknowledge without waiting for the Codex run")
            await job_task
            await asyncio.wait_for(runner.job_started.wait(), timeout=0.5)

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-cancel",
                    chat_id="chat-1",
                    message_id="om_cancel",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/cancel 1",
                )
            )
            await orchestrator.wait_for_background_jobs()
            job = store.get_job(1)

        self.assertIn(("chat-1", "Job #1 cancellation requested."), reply_sender.sent)
        self.assertEqual(reply_sender.sent[-1], ("chat-1", "Job #1 cancelled."))
        self.assertEqual(job.status, "cancelled")

    async def test_long_job_retries_timeout_and_reports_final_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = RetryThenSuccessRunner()
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                FakeRunner(),
                reply_sender,
                session_max_turns=4,
                background_runner=runner,
                long_job_max_attempts=3,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-longjob",
                    chat_id="chat-1",
                    message_id="om_longjob",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/longjob build the thing",
                )
            )
            await orchestrator.wait_for_background_jobs()
            long_job = store.get_long_job(1)
            attempts = store.list_long_job_attempts(1)

        self.assertEqual(
            reply_sender.sent[0],
            ("chat-1", "Long job #1 started. I will retry timeouts and report the final result here."),
        )
        self.assertEqual(reply_sender.sent[-1], ("chat-1", "Long job #1 completed:\n\nlong result"))
        self.assertEqual(long_job.status, "succeeded")
        self.assertEqual(long_job.result_text, "long result")
        self.assertEqual([attempt.status for attempt in attempts], ["timed_out", "succeeded"])
        self.assertEqual(len(runner.prompts), 2)
        self.assertIn("Attempt 2 of 3", runner.prompts[1])
        self.assertIn("Previous attempts:", runner.prompts[1])

    async def test_plain_execution_request_auto_starts_long_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            normal_runner = FakeRunner()
            background_runner = NamedRunner("auto long result")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                normal_runner,
                reply_sender,
                session_max_turns=4,
                background_runner=background_runner,
                long_job_max_attempts=3,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-auto-longjob",
                    chat_id="chat-1",
                    message_id="om_auto_longjob",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="帮我在这个文件夹里实现自动识别长任务并跑测试，完成后告诉我",
                )
            )
            await orchestrator.wait_for_background_jobs()
            long_job = store.get_long_job(1)

        self.assertEqual(normal_runner.prompts, [])
        self.assertEqual(len(background_runner.prompts), 1)
        self.assertEqual(
            reply_sender.sent[0],
            ("chat-1", "Long job #1 auto-detected. I will retry timeouts and report the final result here."),
        )
        self.assertEqual(reply_sender.sent[-1], ("chat-1", "Long job #1 completed:\n\nauto long result"))
        self.assertEqual(long_job.status, "succeeded")

    async def test_chat_prefix_forces_immediate_response_for_long_job_like_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            normal_runner = FakeRunner()
            background_runner = NamedRunner("background should not run")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                normal_runner,
                reply_sender,
                session_max_turns=4,
                background_runner=background_runner,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-chat-override",
                    chat_id="chat-1",
                    message_id="om_chat_override",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/chat 帮我在这个文件夹里实现自动识别长任务并跑测试，完成后告诉我",
                )
            )
            long_jobs = store.list_long_jobs("chat-1")

        self.assertEqual(len(normal_runner.prompts), 1)
        self.assertEqual(background_runner.prompts, [])
        self.assertEqual(reply_sender.sent, [("chat-1", "assistant reply")])
        self.assertEqual(long_jobs, [])
        self.assertIn("帮我在这个文件夹里实现自动识别长任务", normal_runner.prompts[0])
        self.assertNotIn("/chat", normal_runner.prompts[0])

    async def test_short_capability_question_does_not_auto_start_long_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            normal_runner = FakeRunner()
            background_runner = NamedRunner("background should not run")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                normal_runner,
                reply_sender,
                session_max_turns=4,
                background_runner=background_runner,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-capability-question",
                    chat_id="chat-1",
                    message_id="om_capability_question",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="这个版本能自动下载网上的文件吗",
                )
            )
            long_jobs = store.list_long_jobs("chat-1")

        self.assertEqual(len(normal_runner.prompts), 1)
        self.assertEqual(background_runner.prompts, [])
        self.assertEqual(reply_sender.sent, [("chat-1", "assistant reply")])
        self.assertEqual(long_jobs, [])

    async def test_followup_execution_request_auto_starts_long_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            session_id = store.get_or_create_session("chat-1")
            store.add_message(session_id, "assistant", "下一步把当前硬件测试结果整理并提交。")
            normal_runner = FakeRunner()
            background_runner = NamedRunner("followup result")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                normal_runner,
                reply_sender,
                session_max_turns=4,
                background_runner=background_runner,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-followup-execute",
                    chat_id="chat-1",
                    message_id="om_followup_execute",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="好的，那你执行这个任务吧",
                )
            )
            await orchestrator.wait_for_background_jobs()
            long_job = store.get_long_job(1)

        self.assertEqual(normal_runner.prompts, [])
        self.assertEqual(len(background_runner.prompts), 1)
        self.assertEqual(long_job.status, "succeeded")
        self.assertEqual(reply_sender.sent[-1], ("chat-1", "Long job #1 completed:\n\nfollowup result"))

    async def test_commit_request_auto_starts_long_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            normal_runner = FakeRunner()
            background_runner = NamedRunner("commit result")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                normal_runner,
                reply_sender,
                session_max_turns=4,
                background_runner=background_runner,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-commit-request",
                    chat_id="chat-1",
                    message_id="om_commit_request",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="我已经调好了，把改动提交一下",
                )
            )
            await orchestrator.wait_for_background_jobs()
            long_job = store.get_long_job(1)

        self.assertEqual(normal_runner.prompts, [])
        self.assertEqual(len(background_runner.prompts), 1)
        self.assertEqual(long_job.status, "succeeded")
        self.assertEqual(reply_sender.sent[-1], ("chat-1", "Long job #1 completed:\n\ncommit result"))

    async def test_progress_question_returns_latest_long_job_status_without_running_codex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            long_job_id = store.create_long_job("chat-1", "slow implementation", "om_old", max_attempts=3)
            store.update_long_job(long_job_id, "succeeded", result_text="done", finished=True)
            normal_runner = FakeRunner()
            background_runner = NamedRunner("background should not run")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                normal_runner,
                reply_sender,
                session_max_turns=4,
                background_runner=background_runner,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-progress-question",
                    chat_id="chat-1",
                    message_id="om_progress_question",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="好了吗",
                )
            )

        self.assertEqual(normal_runner.prompts, [])
        self.assertEqual(background_runner.prompts, [])
        self.assertEqual(reply_sender.sent, [("chat-1", "Latest long job #1: succeeded\nTask: slow implementation\nResult: done")])

    async def test_long_job_reports_timeout_after_exhausting_attempts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = AlwaysTimeoutRunner()
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                FakeRunner(),
                reply_sender,
                session_max_turns=4,
                background_runner=runner,
                long_job_max_attempts=2,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-longjob-timeout",
                    chat_id="chat-1",
                    message_id="om_longjob_timeout",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/longjob finish a slow task",
                )
            )
            await orchestrator.wait_for_background_jobs()
            long_job = store.get_long_job(1)
            attempts = store.list_long_job_attempts(1)

        self.assertEqual(reply_sender.sent[-1], ("chat-1", "Long job #1 timed out after 2 attempts."))
        self.assertEqual(long_job.status, "timed_out")
        self.assertEqual([attempt.status for attempt in attempts], ["timed_out", "timed_out"])
        self.assertEqual(len(runner.prompts), 2)

    async def test_long_job_status_and_list_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            long_job_id = store.create_long_job("chat-1", "existing long task", "om_old", max_attempts=3)
            attempt_id = store.create_long_job_attempt(long_job_id, 1)
            store.update_long_job_attempt(attempt_id, "succeeded", result_text="done", finished=True)
            store.update_long_job(long_job_id, "succeeded", result_text="done", finished=True)
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(store, FakeRunner(), reply_sender, session_max_turns=4)

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-longjobs",
                    chat_id="chat-1",
                    message_id="om_longjobs",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/longjobs",
                )
            )
            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-longstatus",
                    chat_id="chat-1",
                    message_id="om_longstatus",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text=f"/longstatus {long_job_id}",
                )
            )

        self.assertIn("#1 succeeded - existing long task", reply_sender.sent[0][1])
        self.assertIn("Long job #1: succeeded", reply_sender.sent[1][1])
        self.assertIn("Result: done", reply_sender.sent[1][1])
        self.assertIn("Attempt #1: succeeded", reply_sender.sent[1][1])

    async def test_long_job_cancel_command_cancels_running_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            runner = BlockingLongJobRunner()
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                FakeRunner(),
                reply_sender,
                session_max_turns=4,
                background_runner=runner,
                long_job_max_attempts=3,
            )
            job_task = asyncio.create_task(orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-longjob-cancel-start",
                    chat_id="chat-1",
                    message_id="om_longjob_cancel_start",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/longjob long background task",
                )
            ))
            await asyncio.sleep(0.05)
            if not job_task.done():
                job_task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await job_task
                self.fail("/longjob should acknowledge without waiting for the Codex run")
            await job_task
            await asyncio.wait_for(runner.started.wait(), timeout=0.5)

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-longjob-cancel",
                    chat_id="chat-1",
                    message_id="om_longjob_cancel",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/longcancel 1",
                )
            )
            await orchestrator.wait_for_background_jobs()
            long_job = store.get_long_job(1)
            attempts = store.list_long_job_attempts(1)

        self.assertIn(("chat-1", "Long job #1 cancellation requested."), reply_sender.sent)
        self.assertEqual(reply_sender.sent[-1], ("chat-1", "Long job #1 cancelled."))
        self.assertEqual(long_job.status, "cancelled")
        self.assertEqual(attempts[0].status, "cancelled")

    async def test_sendfile_command_sends_allowed_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = pathlib.Path(tmp_dir)
            report = root / "report.txt"
            report.write_text("report", encoding="utf-8")
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                FakeRunner(),
                reply_sender,
                session_max_turns=4,
                file_send_policy=FileSendPolicy([root], max_bytes=30),
                file_send_base_dir=root,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-sendfile",
                    chat_id="chat-1",
                    message_id="om_sendfile",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="/sendfile report.txt",
                )
            )

        self.assertEqual(reply_sender.sent, [])
        self.assertEqual(reply_sender.sent_files, [("chat-1", report.resolve())])

    async def test_sendfile_command_rejects_disallowed_file(self) -> None:
        with tempfile.TemporaryDirectory() as allowed_dir, tempfile.TemporaryDirectory() as outside_dir:
            outside = pathlib.Path(outside_dir) / "secret.txt"
            outside.write_text("secret", encoding="utf-8")
            store = RelayStore(f"{allowed_dir}/relay.sqlite3")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                FakeRunner(),
                reply_sender,
                session_max_turns=4,
                file_send_policy=FileSendPolicy([pathlib.Path(allowed_dir)], max_bytes=30),
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-sendfile-denied",
                    chat_id="chat-1",
                    message_id="om_sendfile_denied",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text=f"/sendfile {outside}",
                )
            )

        self.assertEqual(reply_sender.sent_files, [])
        self.assertIn("File send rejected:", reply_sender.sent[0][1])

    async def test_codex_send_file_marker_sends_text_then_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = pathlib.Path(tmp_dir)
            report = root / "report.txt"
            report.write_text("report", encoding="utf-8")
            store = RelayStore(f"{tmp_dir}/relay.sqlite3")
            reply_sender = FakeReplySender()
            orchestrator = RelayOrchestrator(
                store,
                FileMarkerRunner(),
                reply_sender,
                session_max_turns=4,
                file_send_policy=FileSendPolicy([root], max_bytes=30),
                file_send_base_dir=root,
            )

            await orchestrator.handle_message(
                IncomingChatMessage(
                    event_id="evt-marker",
                    chat_id="chat-1",
                    message_id="om_marker",
                    sender_id="ou_1",
                    chat_type="p2p",
                    text="send me the report",
                )
            )

        self.assertEqual(reply_sender.sent, [("chat-1", "Here is the file.")])
        self.assertEqual(reply_sender.sent_files, [("chat-1", report.resolve())])
