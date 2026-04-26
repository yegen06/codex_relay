from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from concurrent.futures import Future
import logging
from pathlib import Path
import threading

from codex_relay.codex_runner import CodexRunner
from codex_relay.config import Settings
from codex_relay.file_sending import FileSendPolicy
from codex_relay.feishu_adapter import FeishuImageDownloader, FeishuReplySender, build_event_handler
from codex_relay.orchestrator import RelayOrchestrator
from codex_relay.store import RelayStore

logger = logging.getLogger(__name__)


class BackgroundLoop:
    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def submit(self, coro: Awaitable[None]) -> Future:
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        future.add_done_callback(self._log_future_failure)
        return future

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    @staticmethod
    def _log_future_failure(future: Future) -> None:
        try:
            future.result()
        except Exception:
            logger.exception("Background relay task failed")


def main() -> None:
    import lark_oapi as lark

    settings = Settings.from_env()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    store = open_store(settings.sqlite_path)
    runner = CodexRunner(settings.codex_bin, settings.codex_timeout_seconds)
    background_runner = CodexRunner(settings.codex_bin, settings.codex_background_timeout_seconds)
    client = (
        lark.Client.builder()
        .app_id(settings.feishu_app_id)
        .app_secret(settings.feishu_app_secret)
        .build()
    )
    reply_sender = FeishuReplySender(client)
    image_downloader = FeishuImageDownloader(client, Path(settings.sqlite_path).parent / "images")
    file_send_policy = FileSendPolicy(
        [Path(root) for root in settings.file_send_allowed_roots],
        max_bytes=settings.file_send_max_bytes,
    )
    orchestrator = RelayOrchestrator(
        store,
        runner,
        reply_sender,
        session_max_turns=settings.session_max_turns,
        prompt_max_chars=settings.prompt_max_chars,
        image_downloader=image_downloader,
        background_runner=background_runner,
        file_send_policy=file_send_policy,
        file_send_base_dir=Path.cwd(),
        long_job_max_attempts=settings.long_job_max_attempts,
    )

    background_loop = BackgroundLoop()
    background_loop.start()
    event_handler = build_event_handler(orchestrator, background_loop.submit)
    ws_client = lark.ws.Client(
        settings.feishu_app_id,
        settings.feishu_app_secret,
        event_handler=event_handler,
        log_level=lark.LogLevel.DEBUG,
    )
    ws_client.start()


def open_store(sqlite_path: str) -> RelayStore:
    store = RelayStore(sqlite_path)
    store.mark_running_jobs_failed("Relay restarted before this job finished.")
    store.mark_running_long_jobs_interrupted("Relay restarted before this long job finished.")
    return store


if __name__ == "__main__":
    main()
