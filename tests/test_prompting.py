import unittest

from codex_relay.prompting import build_codex_prompt


class PromptBuilderTest(unittest.TestCase):
    def test_build_codex_prompt_formats_roles(self) -> None:
        prompt = build_codex_prompt(
            [
                ("user", "hello"),
                ("assistant", "hi"),
                ("user", "summarize this"),
            ]
        )

        self.assertIn("Feishu private chat relay", prompt)
        self.assertIn("user: hello", prompt)
        self.assertIn("assistant: hi", prompt)
        self.assertTrue(prompt.rstrip().endswith("user: summarize this"))

    def test_build_codex_prompt_includes_persistent_memory_and_summary(self) -> None:
        prompt = build_codex_prompt(
            [("user", "what should you remember?")],
            long_term_memories=[
                ("project", "Relay uses Feishu long connection."),
                ("user", "User prefers concise Chinese replies."),
            ],
            conversation_summary="We debugged Feishu send permissions.",
        )

        self.assertIn("Long-term memory:", prompt)
        self.assertIn("project: Relay uses Feishu long connection.", prompt)
        self.assertIn("user: User prefers concise Chinese replies.", prompt)
        self.assertIn("Conversation summary:", prompt)
        self.assertIn("We debugged Feishu send permissions.", prompt)
        self.assertTrue(prompt.rstrip().endswith("user: what should you remember?"))

    def test_build_codex_prompt_treats_history_as_context_only(self) -> None:
        prompt = build_codex_prompt(
            [
                ("user", "optimize code and restart the relay"),
                ("assistant", "request timed out"),
                ("user", "Hi"),
            ]
        )

        self.assertIn("Previous messages are context only", prompt)
        self.assertIn("Latest user message:", prompt)
        self.assertTrue(prompt.rstrip().endswith("user: Hi"))

    def test_build_codex_prompt_mentions_send_file_marker(self) -> None:
        prompt = build_codex_prompt([("user", "create a report file")])

        self.assertIn("[send_file:/absolute/path]", prompt)

    def test_build_codex_prompt_keeps_recent_messages_within_budget(self) -> None:
        prompt = build_codex_prompt(
            [
                ("user", "old " * 80),
                ("assistant", "middle " * 80),
                ("user", "newest request"),
            ],
            max_chars=220,
            max_message_chars=80,
        )

        self.assertLessEqual(len(prompt), 220)
        self.assertNotIn("old old old", prompt)
        self.assertIn("user: newest request", prompt)
        self.assertIn("[earlier history omitted]", prompt)

    def test_build_codex_prompt_truncates_oversized_single_message(self) -> None:
        prompt = build_codex_prompt(
            [("user", "important " * 80)],
            max_chars=180,
            max_message_chars=90,
        )

        self.assertLessEqual(len(prompt), 180)
        self.assertIn("[message truncated]", prompt)
        self.assertIn("important", prompt)
