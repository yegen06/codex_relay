from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    feishu_app_id: str
    feishu_app_secret: str
    codex_bin: str
    sqlite_path: str = "var/relay.sqlite3"
    session_max_turns: int = 6
    codex_timeout_seconds: int = 300
    codex_background_timeout_seconds: int = 1800
    long_job_max_attempts: int = 3
    prompt_max_chars: int = 12000
    log_level: str = "INFO"
    file_send_allowed_roots: tuple[str, ...] = ()
    file_send_max_bytes: int = 30 * 1024 * 1024

    @classmethod
    def from_env(cls, env_file: str | Path = ".env") -> "Settings":
        file_values = _read_env_file(env_file)

        def get_value(name: str, default: str | None = None) -> str:
            if name in os.environ:
                return os.environ[name]
            if name in file_values:
                return file_values[name]
            if default is None:
                raise KeyError(name)
            return default

        return cls(
            feishu_app_id=get_value("FEISHU_APP_ID"),
            feishu_app_secret=get_value("FEISHU_APP_SECRET"),
            codex_bin=get_value("CODEX_BIN", "codex"),
            sqlite_path=get_value("SQLITE_PATH", "var/relay.sqlite3"),
            session_max_turns=int(get_value("SESSION_MAX_TURNS", "6")),
            codex_timeout_seconds=int(get_value("CODEX_TIMEOUT_SECONDS", "300")),
            codex_background_timeout_seconds=int(get_value("CODEX_BACKGROUND_TIMEOUT_SECONDS", "1800")),
            long_job_max_attempts=int(get_value("LONG_JOB_MAX_ATTEMPTS", "3")),
            prompt_max_chars=int(get_value("PROMPT_MAX_CHARS", "12000")),
            log_level=get_value("LOG_LEVEL", "INFO"),
            file_send_allowed_roots=_split_paths(
                get_value("FILE_SEND_ALLOWED_ROOTS", f"{Path.cwd()}{os.pathsep}/tmp")
            ),
            file_send_max_bytes=int(get_value("FILE_SEND_MAX_BYTES", str(30 * 1024 * 1024))),
        )


def _read_env_file(env_file: str | Path) -> dict[str, str]:
    path = Path(env_file)
    if not path.exists():
        return {}

    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'\"")
    return values


def _split_paths(value: str) -> tuple[str, ...]:
    return tuple(item for item in (part.strip() for part in value.split(os.pathsep)) if item)
