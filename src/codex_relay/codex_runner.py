from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import signal
import tempfile
from typing import Sequence


@dataclass(frozen=True)
class CodexRunResult:
    ok: bool
    reply_text: str
    stderr: str
    timed_out: bool
    return_code: int


class CodexRunner:
    def __init__(self, codex_bin: str, timeout_seconds: int) -> None:
        self._codex_bin = codex_bin
        self._timeout_seconds = timeout_seconds

    async def run_prompt(
        self,
        prompt: str,
        image_paths: Sequence[str | os.PathLike[str]] | None = None,
    ) -> CodexRunResult:
        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = Path(tmp_dir) / "last_message.txt"
            process_kwargs = {}
            if hasattr(os, "setsid"):
                process_kwargs["start_new_session"] = True
            args = self._build_exec_args(output_path, image_paths)
            process = await asyncio.create_subprocess_exec(
                self._codex_bin,
                *args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **process_kwargs,
            )

            try:
                _, stderr = await asyncio.wait_for(
                    process.communicate(prompt.encode("utf-8")),
                    timeout=self._timeout_seconds,
                )
            except asyncio.TimeoutError:
                await self._kill_timed_out_process(process)
                return CodexRunResult(
                    ok=False,
                    reply_text="",
                    stderr="timed out",
                    timed_out=True,
                    return_code=-1,
                )
            except asyncio.CancelledError:
                await self._kill_timed_out_process(process)
                raise

            reply_text = output_path.read_text(encoding="utf-8").strip() if output_path.exists() else ""
            return CodexRunResult(
                ok=process.returncode == 0,
                reply_text=reply_text,
                stderr=stderr.decode("utf-8", errors="replace"),
                timed_out=False,
                return_code=int(process.returncode or 0),
            )

    @staticmethod
    def _build_exec_args(
        output_path: Path,
        image_paths: Sequence[str | os.PathLike[str]] | None,
    ) -> list[str]:
        args = [
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "--full-auto",
            "--output-last-message",
            str(output_path),
        ]
        for image_path in image_paths or ():
            args.extend(["--image", os.fspath(image_path)])
        args.append("-")
        return args

    async def _kill_timed_out_process(self, process: asyncio.subprocess.Process) -> None:
        if process.returncode is None:
            if hasattr(os, "killpg"):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()

        try:
            await asyncio.wait_for(process.communicate(), timeout=5)
        except asyncio.TimeoutError:
            if process.returncode is None:
                process.kill()
            await process.wait()
