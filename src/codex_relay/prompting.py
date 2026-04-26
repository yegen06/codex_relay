from __future__ import annotations


_TRUNCATED_MESSAGE = "[message truncated]"
_OMITTED_HISTORY = "[earlier history omitted]"


def build_codex_prompt(
    history: list[tuple[str, str]],
    long_term_memories: list[tuple[str, str]] | None = None,
    conversation_summary: str = "",
    max_chars: int | None = 12000,
    max_message_chars: int = 4000,
) -> str:
    context, latest = _split_latest_message(history)
    required_preamble = [
        "Feishu private chat relay.",
        "Previous messages are context only; reply only to latest.",
        "Be concise.",
    ]
    file_send_preamble = [
        "File marker: [send_file:/absolute/path].",
        "",
    ]
    memory_lines = _memory_lines(long_term_memories or [])
    summary_lines = _summary_lines(conversation_summary)
    lines = [
        f"{role}: {_truncate_message(content, max_message_chars)}"
        for role, content in context
    ]
    latest_lines = _latest_lines(latest, max_message_chars)

    prefix_lines = required_preamble + file_send_preamble + memory_lines + summary_lines
    full_prompt = _join_lines(prefix_lines + _history_lines(lines, omitted=False) + latest_lines)
    if max_chars is None or max_chars <= 0 or len(full_prompt) <= max_chars:
        return full_prompt

    prefix_lines = required_preamble + [""] + memory_lines + summary_lines
    prompt_without_optional_file_hint = _join_lines(
        prefix_lines + _history_lines(lines, omitted=False) + latest_lines
    )
    if len(prompt_without_optional_file_hint) <= max_chars:
        return prompt_without_optional_file_hint

    prompt = _fit_recent_history(prefix_lines, lines, latest_lines, max_chars)
    if len(prompt) <= max_chars:
        return prompt
    return prompt[:max_chars].rstrip()


def _fit_recent_history(
    preamble: list[str],
    history_lines: list[str],
    latest_lines: list[str],
    max_chars: int,
) -> str:
    kept_reversed: list[str] = []
    for line in reversed(history_lines):
        candidate_kept = list(reversed(kept_reversed + [line]))
        omitted = len(candidate_kept) < len(history_lines)
        candidate_lines = preamble + _history_lines(candidate_kept, omitted) + latest_lines
        if len(_join_lines(candidate_lines)) <= max_chars:
            kept_reversed.append(line)
        else:
            break

    if kept_reversed:
        kept = list(reversed(kept_reversed))
        omitted = len(kept) < len(history_lines)
        return _join_lines(preamble + _history_lines(kept, omitted) + latest_lines)

    with_omitted = preamble + _history_lines([], omitted=bool(history_lines)) + latest_lines
    if len(_join_lines(with_omitted)) <= max_chars:
        return _join_lines(with_omitted)

    base_lines = preamble + latest_lines[:-1]
    base = _join_lines(base_lines)
    available = max_chars - len(base) - 1
    if available <= 0:
        return base[:max_chars].rstrip()
    return _join_lines(base_lines + [_truncate_line(latest_lines[-1], available)])


def _truncate_message(content: str, max_chars: int) -> str:
    if len(content) <= max_chars:
        return content
    if max_chars <= len(_TRUNCATED_MESSAGE) + 1:
        return _TRUNCATED_MESSAGE[: max(0, max_chars)]
    prefix = f"{_TRUNCATED_MESSAGE} "
    return prefix + content[: max_chars - len(prefix)].rstrip()


def _truncate_line(line: str, max_chars: int) -> str:
    if len(line) <= max_chars:
        return line
    if max_chars <= len(_TRUNCATED_MESSAGE) + 1:
        return line[: max(0, max_chars)].rstrip()
    return line[:max_chars].rstrip()


def _join_lines(lines: list[str]) -> str:
    return "\n".join(lines)


def _split_latest_message(history: list[tuple[str, str]]) -> tuple[list[tuple[str, str]], tuple[str, str] | None]:
    if not history:
        return [], None
    return history[:-1], history[-1]


def _latest_lines(latest: tuple[str, str] | None, max_message_chars: int) -> list[str]:
    if latest is None:
        return ["Latest user message:"]
    role, content = latest
    return [
        "Latest user message:",
        f"{role}: {_truncate_message(content, max_message_chars)}",
    ]


def _history_lines(lines: list[str], omitted: bool) -> list[str]:
    if not lines and not omitted:
        return []
    result = ["Conversation history:"]
    if omitted:
        result.append(_OMITTED_HISTORY)
    result.extend(lines)
    result.append("")
    return result


def _memory_lines(memories: list[tuple[str, str]]) -> list[str]:
    if not memories:
        return []
    return ["Long-term memory:"] + [f"{key}: {value}" for key, value in memories] + [""]


def _summary_lines(summary: str) -> list[str]:
    summary = summary.strip()
    if not summary:
        return []
    return ["Conversation summary:", summary, ""]
