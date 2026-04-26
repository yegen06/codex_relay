import tempfile
import unittest
from pathlib import Path

from codex_relay.file_sending import (
    FileSendError,
    FileSendPolicy,
    extract_send_file_markers,
)


class FileSendingTest(unittest.TestCase):
    def test_policy_resolves_relative_file_inside_allowed_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            file_path = root / "report.txt"
            file_path.write_text("hello", encoding="utf-8")
            policy = FileSendPolicy([root], max_bytes=30)

            outgoing = policy.validate("report.txt", base_dir=root)

        self.assertEqual(outgoing.path, file_path.resolve())
        self.assertEqual(outgoing.file_name, "report.txt")
        self.assertEqual(outgoing.size_bytes, 5)

    def test_policy_rejects_file_outside_allowed_roots(self) -> None:
        with tempfile.TemporaryDirectory() as allowed_dir, tempfile.TemporaryDirectory() as outside_dir:
            file_path = Path(outside_dir) / "secret.txt"
            file_path.write_text("secret", encoding="utf-8")
            policy = FileSendPolicy([Path(allowed_dir)], max_bytes=30)

            with self.assertRaisesRegex(FileSendError, "not allowed"):
                policy.validate(str(file_path), base_dir=Path(allowed_dir))

    def test_policy_rejects_missing_directory_empty_and_oversized_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            empty = root / "empty.txt"
            empty.write_text("", encoding="utf-8")
            too_large = root / "large.txt"
            too_large.write_text("123456", encoding="utf-8")
            policy = FileSendPolicy([root], max_bytes=5)

            with self.assertRaisesRegex(FileSendError, "does not exist"):
                policy.validate("missing.txt", base_dir=root)
            with self.assertRaisesRegex(FileSendError, "regular file"):
                policy.validate(".", base_dir=root)
            with self.assertRaisesRegex(FileSendError, "empty"):
                policy.validate("empty.txt", base_dir=root)
            with self.assertRaisesRegex(FileSendError, "too large"):
                policy.validate("large.txt", base_dir=root)

    def test_extract_send_file_markers_returns_clean_text_and_paths(self) -> None:
        clean_text, paths = extract_send_file_markers(
            "Here is the report.\n[send_file:/tmp/report.txt]\n[send_file: ./notes.md]"
        )

        self.assertEqual(clean_text, "Here is the report.")
        self.assertEqual(paths, ["/tmp/report.txt", "./notes.md"])
