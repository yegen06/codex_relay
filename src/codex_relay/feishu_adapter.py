from __future__ import annotations

from collections.abc import Awaitable, Callable
import json
import logging
from pathlib import Path
from uuid import uuid4

from codex_relay.models import IncomingChatMessage

logger = logging.getLogger(__name__)

DEFAULT_IMAGE_PROMPT = "请分析这张图片。"


def extract_text_from_message(payload: dict) -> IncomingChatMessage | None:
    event = payload.get("event", {})
    message = event.get("message", {})
    if message.get("chat_type") != "p2p":
        return None
    message_type = message.get("message_type")
    if message_type not in {"text", "image"}:
        return None

    try:
        content = json.loads(message.get("content", "{}"))
    except json.JSONDecodeError:
        logger.warning(
            "Ignoring Feishu text message with malformed JSON content message_id=%s",
            message.get("message_id", ""),
        )
        return None
    text = _extract_message_text(message_type, content)
    if not text:
        return None
    image_key = content.get("image_key") if message_type == "image" else None
    if message_type == "image" and not image_key:
        return None

    sender = event.get("sender", {}).get("sender_id", {})
    return IncomingChatMessage(
        event_id=payload.get("header", {}).get("event_id", ""),
        chat_id=message.get("chat_id", ""),
        message_id=message.get("message_id", ""),
        sender_id=sender.get("open_id", ""),
        chat_type=message.get("chat_type", ""),
        text=text,
        image_key=image_key,
    )


def _extract_message_text(message_type: str | None, content: dict) -> str:
    if message_type == "image":
        return DEFAULT_IMAGE_PROMPT
    return content.get("text", "").strip()


class FeishuReplySender:
    def __init__(self, client) -> None:
        self._client = client

    async def send_text(self, chat_id: str, text: str) -> None:
        from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

        request = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(chat_id)
                .msg_type("text")
                .content(json.dumps({"text": text}, ensure_ascii=False))
                .build()
            )
            .build()
        )
        response = await self._client.im.v1.message.acreate(request)
        if not response.success():
            log_id = response.get_log_id()
            if log_id is None and isinstance(response.error, dict):
                log_id = response.error.get("log_id")
            raise RuntimeError(
                "Feishu send failed "
                f"code={response.code} msg={response.msg} log_id={log_id}"
            )

    async def send_file(self, chat_id: str, file_path: Path) -> None:
        file_key = await self._upload_file(file_path)
        await self._send_file_message(chat_id, file_key)

    async def _upload_file(self, file_path: Path) -> str:
        from lark_oapi.api.im.v1 import CreateFileRequest, CreateFileRequestBody

        with file_path.open("rb") as file:
            request = (
                CreateFileRequest.builder()
                .request_body(
                    CreateFileRequestBody.builder()
                    .file_type("stream")
                    .file_name(file_path.name)
                    .file(file)
                    .build()
                )
                .build()
            )
            response = await self._client.im.v1.file.acreate(request)
        if not response.success() or response.data is None or not response.data.file_key:
            log_id = response.get_log_id()
            raise RuntimeError(
                "Feishu file upload failed "
                f"code={response.code} msg={response.msg} log_id={log_id}"
            )
        return response.data.file_key

    async def _send_file_message(self, chat_id: str, file_key: str) -> None:
        from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

        request = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(chat_id)
                .msg_type("file")
                .content(json.dumps({"file_key": file_key}, ensure_ascii=False))
                .build()
            )
            .build()
        )
        response = await self._client.im.v1.message.acreate(request)
        if not response.success():
            log_id = response.get_log_id()
            if log_id is None and isinstance(response.error, dict):
                log_id = response.error.get("log_id")
            raise RuntimeError(
                "Feishu file send failed "
                f"code={response.code} msg={response.msg} log_id={log_id}"
            )


class FeishuImageDownloader:
    def __init__(self, client, download_dir: Path) -> None:
        self._client = client
        self._download_dir = download_dir

    async def download_image(self, message_id: str, image_key: str) -> Path:
        from lark_oapi.api.im.v1 import GetMessageResourceRequest

        request = (
            GetMessageResourceRequest.builder()
            .message_id(message_id)
            .file_key(image_key)
            .type("image")
            .build()
        )
        response = await self._client.im.v1.message_resource.aget(request)
        if not response.success() or response.file is None:
            log_id = response.get_log_id()
            raise RuntimeError(
                "Feishu image download failed "
                f"code={response.code} msg={response.msg} log_id={log_id}"
            )

        self._download_dir.mkdir(parents=True, exist_ok=True)
        image_path = self._download_dir / f"feishu-image-{uuid4().hex}{_file_suffix(response.file_name)}"
        image_path.write_bytes(response.file.read())
        return image_path


def _file_suffix(file_name: str | None) -> str:
    suffix = Path(file_name or "").suffix
    return suffix if suffix else ".image"


def build_event_handler(
    orchestrator,
    submit_coro: Callable[[Awaitable[None]], None],
):
    import lark_oapi as lark

    def on_message(data) -> None:
        payload = json.loads(lark.JSON.marshal(data))
        message = extract_text_from_message(payload)
        if message is None:
            return
        submit_coro(orchestrator.handle_message(message))

    return (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message)
        .build()
    )
