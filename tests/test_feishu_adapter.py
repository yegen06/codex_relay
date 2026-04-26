import asyncio
import io
import pathlib
import tempfile
import unittest

from codex_relay.feishu_adapter import (
    FeishuImageDownloader,
    FeishuReplySender,
    extract_text_from_message,
)


class FeishuAdapterTest(unittest.TestCase):
    def test_extract_text_from_private_text_message(self) -> None:
        payload = {
            "schema": "2.0",
            "header": {"event_id": "evt_1"},
            "event": {
                "sender": {"sender_id": {"open_id": "ou_1"}},
                "message": {
                    "message_id": "om_1",
                    "chat_id": "oc_1",
                    "chat_type": "p2p",
                    "message_type": "text",
                    "content": '{"text":"hello relay"}',
                },
            },
        }

        message = extract_text_from_message(payload)

        self.assertIsNotNone(message)
        self.assertEqual(message.event_id, "evt_1")
        self.assertEqual(message.chat_id, "oc_1")
        self.assertEqual(message.text, "hello relay")

    def test_extract_text_from_message_ignores_non_text_payload(self) -> None:
        payload = {
            "schema": "2.0",
            "header": {"event_id": "evt_2"},
            "event": {
                "sender": {"sender_id": {"open_id": "ou_1"}},
                "message": {
                    "message_id": "om_2",
                    "chat_id": "oc_1",
                    "chat_type": "p2p",
                    "message_type": "image",
                    "content": "{}",
                },
            },
        }

        self.assertIsNone(extract_text_from_message(payload))

    def test_extract_text_from_private_image_message(self) -> None:
        payload = {
            "schema": "2.0",
            "header": {"event_id": "evt_img"},
            "event": {
                "sender": {"sender_id": {"open_id": "ou_1"}},
                "message": {
                    "message_id": "om_img",
                    "chat_id": "oc_1",
                    "chat_type": "p2p",
                    "message_type": "image",
                    "content": '{"image_key":"img_v3_abc"}',
                },
            },
        }

        message = extract_text_from_message(payload)

        self.assertIsNotNone(message)
        self.assertEqual(message.event_id, "evt_img")
        self.assertEqual(message.chat_id, "oc_1")
        self.assertEqual(message.text, "请分析这张图片。")
        self.assertEqual(message.image_key, "img_v3_abc")

    def test_extract_text_from_message_ignores_malformed_content(self) -> None:
        payload = {
            "schema": "2.0",
            "header": {"event_id": "evt_3"},
            "event": {
                "sender": {"sender_id": {"open_id": "ou_1"}},
                "message": {
                    "message_id": "om_3",
                    "chat_id": "oc_1",
                    "chat_type": "p2p",
                    "message_type": "text",
                    "content": "{bad json",
                },
            },
        }

        self.assertIsNone(extract_text_from_message(payload))

    def test_reply_sender_builds_sdk_request(self) -> None:
        class FakeResponse:
            def success(self) -> bool:
                return True

        class FakeMessageApi:
            def __init__(self) -> None:
                self.request = None

            async def acreate(self, request):
                self.request = request
                return FakeResponse()

        class FakeClient:
            def __init__(self) -> None:
                self.im = type("Im", (), {})()
                self.im.v1 = type("ImV1", (), {})()
                self.im.v1.message = FakeMessageApi()

        client = FakeClient()
        sender = FeishuReplySender(client)

        import asyncio

        asyncio.run(sender.send_text("oc_1", "hello"))

        request = client.im.v1.message.request
        self.assertIsNotNone(request)
        self.assertEqual(request.receive_id_type, "chat_id")
        self.assertEqual(request.request_body.receive_id, "oc_1")
        self.assertEqual(request.request_body.msg_type, "text")
        self.assertEqual(request.request_body.content, '{"text": "hello"}')

    def test_reply_sender_raises_when_feishu_api_rejects_message(self) -> None:
        class FakeResponse:
            code = 99991672
            msg = "Access denied"
            error = {"log_id": "log-1"}

            def success(self) -> bool:
                return False

            def get_log_id(self):
                return None

        class FakeMessageApi:
            async def acreate(self, request):
                return FakeResponse()

        class FakeClient:
            def __init__(self) -> None:
                self.im = type("Im", (), {})()
                self.im.v1 = type("ImV1", (), {})()
                self.im.v1.message = FakeMessageApi()

        client = FakeClient()
        sender = FeishuReplySender(client)

        import asyncio

        with self.assertRaisesRegex(RuntimeError, "99991672"):
            asyncio.run(sender.send_text("oc_1", "hello"))

    def test_reply_sender_uploads_and_sends_file_message(self) -> None:
        class FakeUploadData:
            file_key = "file_key_1"

        class FakeUploadResponse:
            code = 0
            msg = ""
            data = FakeUploadData()

            def success(self) -> bool:
                return True

        class FakeSendResponse:
            code = 0
            msg = ""

            def success(self) -> bool:
                return True

        class FakeFileApi:
            def __init__(self) -> None:
                self.request = None
                self.file_bytes = b""

            async def acreate(self, request):
                self.request = request
                self.file_bytes = request.request_body.file.read()
                return FakeUploadResponse()

        class FakeMessageApi:
            def __init__(self) -> None:
                self.request = None

            async def acreate(self, request):
                self.request = request
                return FakeSendResponse()

        class FakeClient:
            def __init__(self) -> None:
                self.im = type("Im", (), {})()
                self.im.v1 = type("ImV1", (), {})()
                self.im.v1.file = FakeFileApi()
                self.im.v1.message = FakeMessageApi()

        with tempfile.TemporaryDirectory() as tmp_dir:
            file_path = pathlib.Path(tmp_dir) / "report.txt"
            file_path.write_text("report", encoding="utf-8")
            client = FakeClient()
            sender = FeishuReplySender(client)

            asyncio.run(sender.send_file("oc_1", file_path))

            upload_body = client.im.v1.file.request.request_body
            send_body = client.im.v1.message.request.request_body

        self.assertEqual(upload_body.file_type, "stream")
        self.assertEqual(upload_body.file_name, "report.txt")
        self.assertEqual(client.im.v1.file.file_bytes, b"report")
        self.assertEqual(send_body.receive_id, "oc_1")
        self.assertEqual(send_body.msg_type, "file")
        self.assertEqual(send_body.content, '{"file_key": "file_key_1"}')

    def test_image_downloader_writes_message_resource_response_to_file(self) -> None:
        class FakeResponse:
            code = 0
            msg = ""
            file_name = "photo.png"
            file = io.BytesIO(b"png-data")

            def success(self) -> bool:
                return True

        class FakeMessageResourceApi:
            def __init__(self) -> None:
                self.request = None

            async def aget(self, request):
                self.request = request
                return FakeResponse()

        class FakeClient:
            def __init__(self) -> None:
                self.im = type("Im", (), {})()
                self.im.v1 = type("ImV1", (), {})()
                self.im.v1.message_resource = FakeMessageResourceApi()

        with tempfile.TemporaryDirectory() as tmp_dir:
            client = FakeClient()
            downloader = FeishuImageDownloader(client, pathlib.Path(tmp_dir))
            path = asyncio.run(downloader.download_image("om_img", "img_v3_abc"))

            self.assertEqual(path.read_bytes(), b"png-data")
            self.assertEqual(path.suffix, ".png")
            self.assertEqual(client.im.v1.message_resource.request.message_id, "om_img")
            self.assertEqual(client.im.v1.message_resource.request.file_key, "img_v3_abc")
            self.assertEqual(client.im.v1.message_resource.request.type, "image")
