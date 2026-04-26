from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass
import logging
from pathlib import Path

from codex_relay.file_sending import FileSendError, extract_send_file_markers
from codex_relay.prompting import build_codex_prompt

logger = logging.getLogger(__name__)


class ImageDownloadError(RuntimeError):
    pass


@dataclass(frozen=True)
class JobCommand:
    action: str
    prompt: str = ""
    job_id: int | None = None


class RelayOrchestrator:
    def __init__(
        self,
        store,
        runner,
        reply_sender,
        session_max_turns: int,
        prompt_max_chars: int = 12000,
        image_downloader=None,
        background_runner=None,
        file_send_policy=None,
        file_send_base_dir: Path | None = None,
        long_job_max_attempts: int = 3,
    ) -> None:
        self._store = store
        self._runner = runner
        self._background_runner = background_runner or runner
        self._reply_sender = reply_sender
        self._session_max_turns = session_max_turns
        self._prompt_max_chars = prompt_max_chars
        self._image_downloader = image_downloader
        self._file_send_policy = file_send_policy
        self._file_send_base_dir = file_send_base_dir or Path.cwd()
        self._long_job_max_attempts = max(1, int(long_job_max_attempts))
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._job_tasks: dict[int, asyncio.Task] = {}
        self._long_job_tasks: dict[int, asyncio.Task] = {}

    async def handle_message(self, message) -> None:
        if self._store.is_event_processed(message.event_id):
            return

        async with self._locks[message.chat_id]:
            if self._store.is_event_processed(message.event_id):
                return

            if _is_sendfile_command(message.text):
                await self._handle_sendfile_command(message)
                return

            chat_override_text = _strip_chat_override(message.text)

            long_command = _parse_long_job_command(message.text)
            if long_command is not None:
                await self._handle_long_job_command(message, long_command)
                return

            command = _parse_job_command(message.text)
            if command is not None:
                await self._handle_job_command(message, command)
                return

            message_text = chat_override_text if chat_override_text is not None else message.text
            if chat_override_text is None and _is_progress_status_question(message_text):
                latest_long_jobs = self._store.list_long_jobs(message.chat_id, limit=1)
                if latest_long_jobs:
                    self._store.mark_event_processed(message.event_id, message.chat_id)
                    await self._send_reply(
                        message.chat_id,
                        _format_latest_long_job_status(latest_long_jobs[0]),
                    )
                    return

            if chat_override_text is None and _should_auto_start_long_job(message_text):
                await self._start_long_job(message, message_text.strip(), auto_detected=True)
                return

            session_id = self._store.get_or_create_session(message.chat_id)
            self._store.add_message(
                session_id,
                "user",
                message_text,
                feishu_message_id=message.message_id,
            )
            history = self._store.list_recent_messages(
                message.chat_id,
                self._session_max_turns,
            )
            prompt = build_codex_prompt(
                [(item.role, item.content) for item in history],
                long_term_memories=self._store.list_memories(),
                conversation_summary=self._store.get_session_summary(message.chat_id),
                max_chars=self._prompt_max_chars,
            )
            image_paths: list[Path] = []
            try:
                image_paths = await self._download_message_images(message)
                result = await self._runner.run_prompt(prompt, image_paths=image_paths)
                reply_text = self._reply_text_for_result(result)
                should_store_assistant_reply = self._should_store_assistant_reply(result)
            except ImageDownloadError:
                logger.exception(
                    "Image download failed for chat_id=%s event_id=%s",
                    message.chat_id,
                    message.event_id,
                )
                reply_text = "The image could not be downloaded. Please try again."
                should_store_assistant_reply = False
            except Exception:
                logger.exception(
                    "Codex runner failed for chat_id=%s event_id=%s",
                    message.chat_id,
                    message.event_id,
                )
                reply_text = "The Codex request failed. Please try again."
                should_store_assistant_reply = False
            finally:
                self._cleanup_image_paths(image_paths)
            clean_reply_text, file_paths = extract_send_file_markers(reply_text)
            if should_store_assistant_reply:
                self._store.add_message(session_id, "assistant", clean_reply_text or "Sent file.")
            self._store.mark_event_processed(message.event_id, message.chat_id)
            try:
                await self._send_reply_with_files(message.chat_id, clean_reply_text, file_paths)
            except Exception:
                logger.exception(
                    "Failed to send Feishu reply for chat_id=%s event_id=%s",
                    message.chat_id,
                    message.event_id,
                )

    async def _handle_sendfile_command(self, message) -> None:
        path_text = message.text.strip()[len("/sendfile"):].strip()
        self._store.mark_event_processed(message.event_id, message.chat_id)
        if not path_text:
            await self._send_reply(message.chat_id, "Usage: /sendfile <path>")
            return
        try:
            await self._send_validated_file(message.chat_id, path_text)
        except FileSendError as exc:
            await self._send_reply(message.chat_id, f"File send rejected: {exc}")

    async def _handle_job_command(self, message, command: JobCommand) -> None:
        if command.action == "start":
            await self._start_background_job(message, command.prompt)
        elif command.action == "list":
            self._store.mark_event_processed(message.event_id, message.chat_id)
            await self._send_reply(message.chat_id, _format_job_list(self._store.list_jobs(message.chat_id)))
        elif command.action == "status":
            self._store.mark_event_processed(message.event_id, message.chat_id)
            await self._send_reply(message.chat_id, _format_job_status(self._store.get_job(command.job_id or 0)))
        elif command.action == "cancel":
            await self._cancel_background_job(message, command.job_id or 0)

    async def _handle_long_job_command(self, message, command: JobCommand) -> None:
        if command.action == "start":
            await self._start_long_job(message, command.prompt)
        elif command.action == "list":
            self._store.mark_event_processed(message.event_id, message.chat_id)
            await self._send_reply(
                message.chat_id,
                _format_long_job_list(self._store.list_long_jobs(message.chat_id)),
            )
        elif command.action == "status":
            self._store.mark_event_processed(message.event_id, message.chat_id)
            long_job = self._store.get_long_job(command.job_id or 0)
            attempts = (
                self._store.list_long_job_attempts(command.job_id or 0)
                if long_job is not None and long_job.chat_id == message.chat_id
                else []
            )
            await self._send_reply(
                message.chat_id,
                _format_long_job_status(long_job if long_job is not None and long_job.chat_id == message.chat_id else None, attempts),
            )
        elif command.action == "cancel":
            await self._cancel_long_job(message, command.job_id or 0)

    async def _start_background_job(self, message, prompt: str) -> None:
        if not prompt:
            self._store.mark_event_processed(message.event_id, message.chat_id)
            await self._send_reply(message.chat_id, "Usage: /job <task>")
            return

        session_id = self._store.get_or_create_session(message.chat_id)
        self._store.add_message(
            session_id,
            "user",
            f"Background job request: {prompt}",
            feishu_message_id=message.message_id,
        )
        job_id = self._store.create_job(message.chat_id, prompt, message.message_id)
        history = self._store.list_recent_messages(
            message.chat_id,
            self._session_max_turns,
        )
        codex_prompt = build_codex_prompt(
            [(item.role, item.content) for item in history],
            long_term_memories=self._store.list_memories(),
            conversation_summary=self._store.get_session_summary(message.chat_id),
            max_chars=self._prompt_max_chars,
        )
        task = asyncio.create_task(
            self._run_background_job(job_id, message.chat_id, session_id, codex_prompt)
        )
        self._job_tasks[job_id] = task
        task.add_done_callback(lambda _task, completed_job_id=job_id: self._job_tasks.pop(completed_job_id, None))
        self._store.mark_event_processed(message.event_id, message.chat_id)
        await self._send_reply(
            message.chat_id,
            f"Job #{job_id} started. I will send the result here when it finishes.",
        )

    async def _start_long_job(self, message, prompt: str, auto_detected: bool = False) -> None:
        if not prompt:
            self._store.mark_event_processed(message.event_id, message.chat_id)
            await self._send_reply(message.chat_id, "Usage: /longjob <task>")
            return

        session_id = self._store.get_or_create_session(message.chat_id)
        self._store.add_message(
            session_id,
            "user",
            f"Long job request: {prompt}",
            feishu_message_id=message.message_id,
        )
        long_job_id = self._store.create_long_job(
            message.chat_id,
            prompt,
            message.message_id,
            max_attempts=self._long_job_max_attempts,
        )
        history = self._store.list_recent_messages(
            message.chat_id,
            self._session_max_turns,
        )
        context_prompt = build_codex_prompt(
            [(item.role, item.content) for item in history],
            long_term_memories=self._store.list_memories(),
            conversation_summary=self._store.get_session_summary(message.chat_id),
            max_chars=self._prompt_max_chars,
        )
        task = asyncio.create_task(
            self._run_long_job(long_job_id, message.chat_id, session_id, prompt, context_prompt)
        )
        self._long_job_tasks[long_job_id] = task
        task.add_done_callback(
            lambda _task, completed_job_id=long_job_id: self._long_job_tasks.pop(completed_job_id, None)
        )
        self._store.mark_event_processed(message.event_id, message.chat_id)
        started_text = (
            f"Long job #{long_job_id} auto-detected. I will retry timeouts and report the final result here."
            if auto_detected
            else f"Long job #{long_job_id} started. I will retry timeouts and report the final result here."
        )
        await self._send_reply(
            message.chat_id,
            started_text,
        )

    async def _cancel_background_job(self, message, job_id: int) -> None:
        job = self._store.get_job(job_id)
        if job is None or job.chat_id != message.chat_id:
            reply_text = f"Job #{job_id} was not found."
        else:
            task = self._job_tasks.get(job_id)
            if job.status != "running":
                reply_text = f"Job #{job_id} is already {job.status}."
            elif task is None or task.done():
                reply_text = f"Job #{job_id} is not running in this relay process."
            else:
                task.cancel()
                reply_text = f"Job #{job_id} cancellation requested."
        self._store.mark_event_processed(message.event_id, message.chat_id)
        await self._send_reply(message.chat_id, reply_text)

    async def _cancel_long_job(self, message, long_job_id: int) -> None:
        long_job = self._store.get_long_job(long_job_id)
        if long_job is None or long_job.chat_id != message.chat_id:
            reply_text = f"Long job #{long_job_id} was not found."
        else:
            task = self._long_job_tasks.get(long_job_id)
            if long_job.status != "running":
                reply_text = f"Long job #{long_job_id} is already {long_job.status}."
            elif task is None or task.done():
                reply_text = f"Long job #{long_job_id} is not running in this relay process."
            else:
                task.cancel()
                reply_text = f"Long job #{long_job_id} cancellation requested."
        self._store.mark_event_processed(message.event_id, message.chat_id)
        await self._send_reply(message.chat_id, reply_text)

    async def _run_background_job(
        self,
        job_id: int,
        chat_id: str,
        session_id: int,
        prompt: str,
    ) -> None:
        try:
            result = await self._background_runner.run_prompt(prompt, image_paths=[])
            reply_text = self._reply_text_for_result(result)
            if self._should_store_assistant_reply(result):
                clean_reply_text, file_paths = extract_send_file_markers(result.reply_text)
                self._store.update_job(job_id, "succeeded", clean_reply_text, "", finished=True)
                self._store.add_message(session_id, "assistant", f"Job #{job_id} result:\n{clean_reply_text or 'Sent file.'}")
                final_text = (
                    f"Job #{job_id} completed:\n\n{clean_reply_text}"
                    if clean_reply_text
                    else f"Job #{job_id} completed. Sending file."
                )
                await self._send_reply_with_files(chat_id, final_text, file_paths)
                return
            if getattr(result, "timed_out", False):
                self._store.update_job(job_id, "timed_out", "", "timed out", finished=True)
                await self._send_reply(chat_id, f"Job #{job_id} timed out. Please try again with a shorter prompt.")
                return
            self._store.update_job(job_id, "failed", "", getattr(result, "stderr", ""), finished=True)
            await self._send_reply(chat_id, f"Job #{job_id} failed. Please try again.")
        except asyncio.CancelledError:
            self._store.update_job(job_id, "cancelled", "", "cancelled", finished=True)
            await self._send_reply(chat_id, f"Job #{job_id} cancelled.")
        except Exception:
            logger.exception("Background job failed job_id=%s chat_id=%s", job_id, chat_id)
            self._store.update_job(job_id, "failed", "", "runner exception", finished=True)
            await self._send_reply(chat_id, f"Job #{job_id} failed. Please try again.")

    async def _run_long_job(
        self,
        long_job_id: int,
        chat_id: str,
        session_id: int,
        original_prompt: str,
        context_prompt: str,
    ) -> None:
        long_job = self._store.get_long_job(long_job_id)
        max_attempts = long_job.max_attempts if long_job is not None else self._long_job_max_attempts
        previous_attempts: list[str] = []
        current_attempt_id: int | None = None
        try:
            for attempt_number in range(1, max_attempts + 1):
                current_attempt_id = self._store.create_long_job_attempt(
                    long_job_id,
                    attempt_number,
                )
                attempt_prompt = _build_long_job_attempt_prompt(
                    original_prompt=original_prompt,
                    context_prompt=context_prompt,
                    attempt_number=attempt_number,
                    max_attempts=max_attempts,
                    previous_attempts=previous_attempts,
                )
                result = await self._background_runner.run_prompt(attempt_prompt, image_paths=[])
                if self._should_store_assistant_reply(result):
                    clean_reply_text, file_paths = extract_send_file_markers(result.reply_text)
                    self._store.update_long_job_attempt(
                        current_attempt_id,
                        "succeeded",
                        clean_reply_text,
                        "",
                        finished=True,
                    )
                    self._store.update_long_job(
                        long_job_id,
                        "succeeded",
                        clean_reply_text,
                        "",
                        finished=True,
                    )
                    self._store.add_message(
                        session_id,
                        "assistant",
                        f"Long job #{long_job_id} result:\n{clean_reply_text or 'Sent file.'}",
                    )
                    final_text = (
                        f"Long job #{long_job_id} completed:\n\n{clean_reply_text}"
                        if clean_reply_text
                        else f"Long job #{long_job_id} completed. Sending file."
                    )
                    await self._send_reply_with_files(chat_id, final_text, file_paths)
                    return
                if getattr(result, "timed_out", False):
                    error_text = getattr(result, "stderr", "") or "timed out"
                    self._store.update_long_job_attempt(
                        current_attempt_id,
                        "timed_out",
                        "",
                        error_text,
                        finished=True,
                    )
                    previous_attempts.append(f"Attempt #{attempt_number}: timed_out - {error_text}")
                    if attempt_number == max_attempts:
                        self._store.update_long_job(
                            long_job_id,
                            "timed_out",
                            "",
                            f"Timed out after {max_attempts} attempts.",
                            finished=True,
                        )
                        await self._send_reply(
                            chat_id,
                            f"Long job #{long_job_id} timed out after {max_attempts} attempts.",
                        )
                        return
                    continue

                error_text = getattr(result, "stderr", "") or "Codex request failed."
                self._store.update_long_job_attempt(
                    current_attempt_id,
                    "failed",
                    "",
                    error_text,
                    finished=True,
                )
                self._store.update_long_job(
                    long_job_id,
                    "failed",
                    "",
                    error_text,
                    finished=True,
                )
                await self._send_reply(chat_id, f"Long job #{long_job_id} failed. Please try again.")
                return
        except asyncio.CancelledError:
            if current_attempt_id is not None:
                self._store.update_long_job_attempt(
                    current_attempt_id,
                    "cancelled",
                    "",
                    "cancelled",
                    finished=True,
                )
            self._store.update_long_job(long_job_id, "cancelled", "", "cancelled", finished=True)
            await self._send_reply(chat_id, f"Long job #{long_job_id} cancelled.")
        except Exception:
            logger.exception("Long job failed long_job_id=%s chat_id=%s", long_job_id, chat_id)
            if current_attempt_id is not None:
                self._store.update_long_job_attempt(
                    current_attempt_id,
                    "failed",
                    "",
                    "runner exception",
                    finished=True,
                )
            self._store.update_long_job(long_job_id, "failed", "", "runner exception", finished=True)
            await self._send_reply(chat_id, f"Long job #{long_job_id} failed. Please try again.")

    async def wait_for_background_jobs(self) -> None:
        tasks = list(self._job_tasks.values()) + list(self._long_job_tasks.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _send_reply(self, chat_id: str, text: str) -> None:
        try:
            await self._reply_sender.send_text(chat_id, text)
        except Exception:
            logger.exception("Failed to send Feishu reply for chat_id=%s", chat_id)

    async def _send_reply_with_files(self, chat_id: str, text: str, file_paths: list[str]) -> None:
        if text:
            await self._reply_sender.send_text(chat_id, text)
        for file_path in file_paths:
            try:
                await self._send_validated_file(chat_id, file_path)
            except FileSendError as exc:
                await self._reply_sender.send_text(chat_id, f"File send rejected: {exc}")

    async def _send_validated_file(self, chat_id: str, requested_path: str) -> None:
        if self._file_send_policy is None:
            raise FileSendError("File sending is not configured.")
        outgoing_file = self._file_send_policy.validate(requested_path, base_dir=self._file_send_base_dir)
        await self._reply_sender.send_file(chat_id, outgoing_file.path)

    async def _download_message_images(self, message) -> list[Path]:
        image_key = getattr(message, "image_key", None)
        if not image_key:
            return []
        if self._image_downloader is None:
            raise ImageDownloadError("Image downloader is not configured")
        try:
            return [await self._image_downloader.download_image(message.message_id, image_key)]
        except Exception as exc:
            raise ImageDownloadError("Image download failed") from exc

    @staticmethod
    def _cleanup_image_paths(image_paths: list[Path]) -> None:
        for image_path in image_paths:
            try:
                image_path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Failed to remove temporary image path=%s", image_path)

    @staticmethod
    def _reply_text_for_result(result) -> str:
        if getattr(result, "ok", False) and getattr(result, "reply_text", ""):
            return result.reply_text
        if getattr(result, "timed_out", False):
            return "The Codex request timed out. Please try again with a shorter prompt."
        return "The Codex request failed. Please try again."

    @staticmethod
    def _should_store_assistant_reply(result) -> bool:
        return bool(getattr(result, "ok", False) and getattr(result, "reply_text", ""))


def _parse_job_command(text: str) -> JobCommand | None:
    stripped = text.strip()
    lower = stripped.lower()
    for prefix in ("/job ", "/bg "):
        if lower.startswith(prefix):
            return JobCommand(action="start", prompt=stripped[len(prefix):].strip())
    if stripped.startswith("后台 "):
        return JobCommand(action="start", prompt=stripped[3:].strip())
    if lower == "/jobs":
        return JobCommand(action="list")
    if lower.startswith("/status "):
        return JobCommand(action="status", job_id=_parse_job_id(stripped, "/status "))
    if lower.startswith("/cancel "):
        return JobCommand(action="cancel", job_id=_parse_job_id(stripped, "/cancel "))
    return None


def _parse_long_job_command(text: str) -> JobCommand | None:
    stripped = text.strip()
    lower = stripped.lower()
    for prefix in ("/longjob ", "/ljob "):
        if lower.startswith(prefix):
            return JobCommand(action="start", prompt=stripped[len(prefix):].strip())
    if lower == "/longjobs":
        return JobCommand(action="list")
    if lower.startswith("/longstatus "):
        return JobCommand(action="status", job_id=_parse_job_id(stripped, "/longstatus "))
    if lower.startswith("/longcancel "):
        return JobCommand(action="cancel", job_id=_parse_job_id(stripped, "/longcancel "))
    return None


def _strip_chat_override(text: str) -> str | None:
    stripped = text.strip()
    lower = stripped.lower()
    for prefix in ("/chat ", "/ask "):
        if lower.startswith(prefix):
            return stripped[len(prefix):].strip()
    return None


def _should_auto_start_long_job(text: str) -> bool:
    stripped = text.strip()
    if not stripped or stripped.startswith("/"):
        return False

    normalized = stripped.lower()
    action_score = _count_matching_terms(normalized, _AUTO_LONG_JOB_ACTION_TERMS)
    scope_score = _count_matching_terms(normalized, _AUTO_LONG_JOB_SCOPE_TERMS)
    unattended_score = _count_matching_terms(normalized, _AUTO_LONG_JOB_UNATTENDED_TERMS)
    question_score = _count_matching_terms(normalized, _QUESTION_ONLY_TERMS)

    if unattended_score and action_score:
        return True
    if action_score and scope_score and not question_score:
        return True
    if action_score >= 2 and scope_score:
        return True
    if action_score and scope_score >= 2 and not question_score:
        return True
    if question_score and not unattended_score:
        return False
    return False


def _count_matching_terms(text: str, terms: tuple[str, ...]) -> int:
    return sum(1 for term in terms if term in text)


def _is_progress_status_question(text: str) -> bool:
    normalized = text.strip().lower()
    return normalized in _PROGRESS_STATUS_QUESTIONS


def _is_sendfile_command(text: str) -> bool:
    return text.strip().lower().startswith("/sendfile")


def _parse_job_id(text: str, prefix: str) -> int:
    try:
        return int(text[len(prefix):].strip())
    except ValueError:
        return 0


def _format_job_list(jobs) -> str:
    if not jobs:
        return "No background jobs for this chat."
    lines = ["Recent jobs:"]
    lines.extend(f"#{job.id} {job.status} - {_shorten(job.prompt)}" for job in jobs)
    return "\n".join(lines)


def _format_job_status(job) -> str:
    if job is None:
        return "Job was not found."
    lines = [f"Job #{job.id}: {job.status}", f"Task: {job.prompt}"]
    if job.result_text:
        lines.append(f"Result: {job.result_text}")
    if job.error_text:
        lines.append(f"Error: {job.error_text}")
    return "\n".join(lines)


def _format_long_job_list(jobs) -> str:
    if not jobs:
        return "No long jobs for this chat."
    lines = ["Recent long jobs:"]
    lines.extend(f"#{job.id} {job.status} - {_shorten(job.prompt)}" for job in jobs)
    return "\n".join(lines)


def _format_long_job_status(job, attempts) -> str:
    if job is None:
        return "Long job was not found."
    lines = [f"Long job #{job.id}: {job.status}", f"Task: {job.prompt}"]
    if job.result_text:
        lines.append(f"Result: {job.result_text}")
    if job.error_text:
        lines.append(f"Error: {job.error_text}")
    if attempts:
        lines.append("Attempts:")
        lines.extend(
            f"Attempt #{attempt.attempt_number}: {attempt.status}"
            for attempt in attempts
        )
    return "\n".join(lines)


def _format_latest_long_job_status(job) -> str:
    lines = [f"Latest long job #{job.id}: {job.status}", f"Task: {job.prompt}"]
    if job.result_text:
        lines.append(f"Result: {job.result_text}")
    if job.error_text:
        lines.append(f"Error: {job.error_text}")
    return "\n".join(lines)


def _build_long_job_attempt_prompt(
    *,
    original_prompt: str,
    context_prompt: str,
    attempt_number: int,
    max_attempts: int,
    previous_attempts: list[str],
) -> str:
    previous_summary = "\n".join(previous_attempts) if previous_attempts else "none"
    return "\n\n".join(
        [
            "Unattended long job. Work autonomously and leave useful file changes in the workspace.",
            f"Original task:\n{original_prompt}",
            f"Attempt {attempt_number} of {max_attempts}.",
            f"Previous attempts:\n{previous_summary}",
            "If a previous attempt timed out, inspect the current workspace state and continue from any surviving progress instead of starting over unnecessarily.",
            "Conversation context:",
            context_prompt,
        ]
    )


def _shorten(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else f"{text[: limit - 3]}..."


_AUTO_LONG_JOB_ACTION_TERMS = (
    "implement",
    "fix",
    "refactor",
    "install",
    "download",
    "run tests",
    "build",
    "generate",
    "create",
    "modify",
    "update",
    "add ",
    "remove",
    "commit",
    "continue",
    "帮我",
    "实现",
    "修改",
    "修复",
    "重构",
    "安装",
    "下载",
    "跑测试",
    "运行测试",
    "生成",
    "创建",
    "处理",
    "配置",
    "部署",
    "执行",
    "继续",
    "提交",
)

_AUTO_LONG_JOB_SCOPE_TERMS = (
    "code",
    "codebase",
    "repo",
    "repository",
    "workspace",
    "project",
    "tests",
    "test",
    "file",
    "folder",
    "directory",
    "task",
    "change",
    "changes",
    "commit",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".go",
    ".rs",
    "代码",
    "项目",
    "文件夹",
    "目录",
    "仓库",
    "测试",
    "文件",
    "任务",
    "改动",
    "提交",
)

_AUTO_LONG_JOB_UNATTENDED_TERMS = (
    "完成后",
    "做完",
    "无人值守",
    "不用人在旁边",
    "主动回复",
    "告诉我",
    "report back",
    "when done",
    "after completion",
)

_QUESTION_ONLY_TERMS = (
    "为什么",
    "是什么",
    "有什么区别",
    "建议哪个",
    "怎么",
    "如何",
    "能不能",
    "可以吗",
    "吗",
    "？",
    "?",
    "why",
    "what is",
    "how ",
    "can ",
    "could ",
    "should ",
)

_PROGRESS_STATUS_QUESTIONS = (
    "怎么样了",
    "怎么样了？",
    "怎么样了?",
    "做的怎么样了",
    "做的怎么样了？",
    "做的怎么样了?",
    "好了吗",
    "好了吗？",
    "好了吗?",
    "完成了吗",
    "完成了吗？",
    "完成了吗?",
    "结束了吗",
    "结束了吗？",
    "结束了吗?",
    "进展如何",
    "进展如何？",
    "进展如何?",
    "status",
    "/latest",
)
