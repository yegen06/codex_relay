from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StoredMessage:
    role: str
    content: str
    created_at: str


@dataclass(frozen=True)
class BackgroundJob:
    id: int
    chat_id: str
    prompt: str
    source_message_id: str | None
    status: str
    result_text: str
    error_text: str
    created_at: str
    updated_at: str
    finished_at: str | None


@dataclass(frozen=True)
class LongJob:
    id: int
    chat_id: str
    prompt: str
    source_message_id: str | None
    status: str
    result_text: str
    error_text: str
    max_attempts: int
    created_at: str
    updated_at: str
    finished_at: str | None


@dataclass(frozen=True)
class LongJobAttempt:
    id: int
    long_job_id: int
    attempt_number: int
    status: str
    result_text: str
    error_text: str
    created_at: str
    updated_at: str
    finished_at: str | None


@dataclass(frozen=True)
class IncomingChatMessage:
    event_id: str
    chat_id: str
    message_id: str
    sender_id: str
    chat_type: str
    text: str
    image_key: str | None = None
    image_path: str | None = None
