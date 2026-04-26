from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re


class FileSendError(ValueError):
    pass


@dataclass(frozen=True)
class OutgoingFile:
    path: Path
    file_name: str
    size_bytes: int


class FileSendPolicy:
    def __init__(self, allowed_roots: list[Path], max_bytes: int) -> None:
        self._allowed_roots = [root.resolve() for root in allowed_roots]
        self._max_bytes = max_bytes

    def validate(self, requested_path: str, base_dir: Path | None = None) -> OutgoingFile:
        requested_path = requested_path.strip()
        if not requested_path:
            raise FileSendError("File path is required.")

        raw_path = Path(requested_path).expanduser()
        candidate = raw_path if raw_path.is_absolute() else (base_dir or Path.cwd()) / raw_path
        path = candidate.resolve()

        if not self._is_allowed(path):
            raise FileSendError("File path is not allowed.")
        if not path.exists():
            raise FileSendError("File does not exist.")
        if not path.is_file():
            raise FileSendError("Path must be a regular file.")

        size_bytes = path.stat().st_size
        if size_bytes == 0:
            raise FileSendError("File is empty.")
        if size_bytes > self._max_bytes:
            raise FileSendError("File is too large.")

        return OutgoingFile(path=path, file_name=path.name, size_bytes=size_bytes)

    def _is_allowed(self, path: Path) -> bool:
        return any(path == root or path.is_relative_to(root) for root in self._allowed_roots)


_SEND_FILE_PATTERN = re.compile(r"^\s*\[send_file:(?P<path>[^\]]+)\]\s*$", re.IGNORECASE | re.MULTILINE)


def extract_send_file_markers(text: str) -> tuple[str, list[str]]:
    paths = [match.group("path").strip() for match in _SEND_FILE_PATTERN.finditer(text)]
    clean_text = _SEND_FILE_PATTERN.sub("", text).strip()
    clean_lines = [line.rstrip() for line in clean_text.splitlines()]
    return "\n".join(line for line in clean_lines if line.strip()).strip(), paths
