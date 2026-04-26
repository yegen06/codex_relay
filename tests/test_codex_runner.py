import asyncio
import pathlib
import os
import tempfile
import time
import unittest

from codex_relay.codex_runner import CodexRunner


class CodexRunnerTest(unittest.IsolatedAsyncioTestCase):
    async def test_codex_runner_reads_reply_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            fake_codex = pathlib.Path(tmp_dir) / "fake_codex.py"
            fake_codex.write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, sys\n"
                "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
                "out.write_text('assistant reply')\n"
            )
            fake_codex.chmod(0o755)

            runner = CodexRunner(str(fake_codex), timeout_seconds=5)
            result = await runner.run_prompt("user: ping")

        self.assertTrue(result.ok)
        self.assertEqual(result.reply_text, "assistant reply")
        self.assertFalse(result.timed_out)

    async def test_codex_runner_runs_ephemerally(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            fake_codex = pathlib.Path(tmp_dir) / "fake_codex.py"
            arg_log = pathlib.Path(tmp_dir) / "args.txt"
            fake_codex.write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, sys\n"
                f"pathlib.Path({str(arg_log)!r}).write_text('\\n'.join(sys.argv))\n"
                "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
                "out.write_text('assistant reply')\n"
            )
            fake_codex.chmod(0o755)

            runner = CodexRunner(str(fake_codex), timeout_seconds=5)
            await runner.run_prompt("user: ping")

            args = arg_log.read_text(encoding="utf-8").splitlines()

        self.assertIn("--ephemeral", args)
        self.assertIn("--full-auto", args)

    async def test_codex_runner_passes_image_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            fake_codex = pathlib.Path(tmp_dir) / "fake_codex.py"
            image_path = pathlib.Path(tmp_dir) / "photo.png"
            arg_log = pathlib.Path(tmp_dir) / "args.txt"
            image_path.write_bytes(b"png-data")
            fake_codex.write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, sys\n"
                f"pathlib.Path({str(arg_log)!r}).write_text('\\n'.join(sys.argv))\n"
                "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
                "out.write_text('assistant reply')\n"
            )
            fake_codex.chmod(0o755)

            runner = CodexRunner(str(fake_codex), timeout_seconds=5)
            await runner.run_prompt("user: describe image", image_paths=[image_path])

            args = arg_log.read_text(encoding="utf-8").splitlines()

        self.assertIn("--image", args)
        self.assertEqual(args[args.index("--image") + 1], str(image_path))

    async def test_codex_runner_marks_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            fake_codex = pathlib.Path(tmp_dir) / "slow_codex.py"
            fake_codex.write_text(
                "#!/usr/bin/env python3\n"
                "import time\n"
                "time.sleep(2)\n"
            )
            fake_codex.chmod(0o755)

            runner = CodexRunner(str(fake_codex), timeout_seconds=1)
            result = await runner.run_prompt("user: ping")

        self.assertFalse(result.ok)
        self.assertTrue(result.timed_out)

    async def test_codex_runner_kills_child_processes_on_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            fake_codex = pathlib.Path(tmp_dir) / "spawning_codex.py"
            child_pid_file = pathlib.Path(tmp_dir) / "child.pid"
            fake_codex.write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                f"pathlib.Path({str(child_pid_file)!r}).write_text(str(child.pid))\n"
                "time.sleep(60)\n",
                encoding="utf-8",
            )
            fake_codex.chmod(0o755)

            runner = CodexRunner(str(fake_codex), timeout_seconds=0.2)
            result = await runner.run_prompt("user: ping")
            child_pid = int(child_pid_file.read_text(encoding="utf-8"))

        self.assertTrue(result.timed_out)
        self.assertTrue(_process_exited(child_pid))

    async def test_codex_runner_kills_child_processes_on_cancellation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            fake_codex = pathlib.Path(tmp_dir) / "spawning_codex.py"
            child_pid_file = pathlib.Path(tmp_dir) / "child.pid"
            fake_codex.write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                f"pathlib.Path({str(child_pid_file)!r}).write_text(str(child.pid))\n"
                "time.sleep(60)\n",
                encoding="utf-8",
            )
            fake_codex.chmod(0o755)

            runner = CodexRunner(str(fake_codex), timeout_seconds=60)
            task = asyncio.create_task(runner.run_prompt("user: ping"))
            for _ in range(20):
                if child_pid_file.exists():
                    break
                await asyncio.sleep(0.05)
            child_pid = int(child_pid_file.read_text(encoding="utf-8"))
            task.cancel()

            with self.assertRaises(asyncio.CancelledError):
                await task

        self.assertTrue(_process_exited(child_pid))


def _process_exited(pid: int) -> bool:
    for _ in range(20):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        if _process_state(pid) == "Z":
            return True
        time.sleep(0.05)
    return False


def _process_state(pid: int) -> str | None:
    stat_path = pathlib.Path(f"/proc/{pid}/stat")
    if not stat_path.exists():
        return None
    return stat_path.read_text(encoding="utf-8").split()[2]
