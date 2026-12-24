r"""Offline tests for the Agnes client (agnes/client.py), using a fake local Agnes server.

Nothing is sent to Agnes and nothing is billed:

    python test\test_client.py -v
"""

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # for the agnes package

from agnes import Agnes, AgnesError, ConfigError, VideoFailed, config, data_uri, parse_shot_reply
from agnes.client import MAX_POLL_ERRORS

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 2000
NO_WAIT = {"sleep": lambda seconds: None}
# What Agnes's file store answers for a finished video in the first minutes (seen live, 24 Dec 2026).
NOT_READY = (b"<?xml version='1.0' encoding='UTF-8'?><Error><Code>NoSuchKey</Code>"
             b"<Message>The specified key does not exist.</Message></Error>")


class FakeAgnes(BaseHTTPRequestHandler):
    """Behaviour is set per test through the class attributes below."""

    create_replies = []  # status codes to answer POST /v1/videos with, one per call; 200 = accept
    poll_replies = []  # JSON bodies (or status codes) for GET /agnesapi, one per call
    download_body = MP4
    download_bodies = []  # bodies for the next downloads, one per call; then download_body
    chat_replies = []  # status codes (or "odd") for POST /v1/chat/completions, one per call
    seen = []  # (method, path, authorization header, request body)

    def log_message(self, *args):
        pass

    def reply(self, code, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.seen.append(("POST", self.path, self.headers.get("Authorization"), json.loads(body)))
        if self.path == "/v1/chat/completions":
            code = self.chat_replies.pop(0) if self.chat_replies else 200
            if code == "odd":
                return self.reply(200, {"unexpected": True})
            if code != 200:
                return self.reply(code, {"message": "busy"})
            return self.reply(200, {"choices": [{"message": {"content": "hello"}}]})
        if self.path == "/v1/images/generations":
            return self.reply(200, {"data": [{"url": f"http://127.0.0.1:{self.server.server_port}/files/i.png"}]})
        code = self.create_replies.pop(0) if self.create_replies else 200
        if code == 201:
            self.reply(200, {"id": "task_1"})
        elif code == 200:
            self.reply(200, {"video_id": "vid_1", "id": "task_1", "task_id": "task_1"})
        elif code == 503:
            self.reply(503, {"code": "video_queue_full", "message": "video queue is full"})
        else:
            self.reply(code, {"detail": "size must be 720P"})

    def do_GET(self):
        self.seen.append(("GET", self.path, self.headers.get("Authorization"), None))
        if self.path.startswith("/files/"):
            body = self.download_bodies.pop(0) if self.download_bodies else self.download_body
            return self.reply(200, body, "video/mp4")
        step = self.poll_replies.pop(0) if self.poll_replies else {"status": "processing"}
        if isinstance(step, int):
            return self.reply(step, {"message": "try later"})
        self.reply(200, step)


class ClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeAgnes)
        cls.host = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeAgnes.create_replies = []
        FakeAgnes.chat_replies = []
        FakeAgnes.poll_replies = []
        FakeAgnes.download_body = MP4
        FakeAgnes.download_bodies = []
        FakeAgnes.seen = []

    def agnes(self, **options):
        return Agnes("KEY", self.host, **{**NO_WAIT, **options})

    def make_video(self, agnes, folder, name="x", **kwargs):
        video_id = agnes.start_video("p", seconds=5, ratio="16:9", **kwargs)
        return agnes.download(agnes.await_video(video_id), "video", folder, name)

    def done(self):
        return {"status": "completed", "progress": 100, "url": f"{self.host}/files/v.mp4"}

    def test_payload_matches_the_docs(self):
        payload = Agnes.video_payload("a prompt", 4, "9:16")
        self.assertEqual(
            payload,
            {"model": "agnes-video-2.5-flash", "prompt": "a prompt", "mode": "text",
             "seconds": "4", "size": "720P", "aspect_ratio": "9:16"},
        )

    def test_keyframe_payload_follows_the_image_and_has_no_aspect_ratio(self):
        payload = Agnes.video_payload("p", 5, "16:9", first_frame="https://x/y.png")
        self.assertEqual((payload["mode"], payload["first_frame"]), ("keyframe", "https://x/y.png"))
        self.assertNotIn("aspect_ratio", payload)

    def test_reference_payload_sends_up_to_five_images_and_no_first_frame(self):
        payload = Agnes.video_payload("p", 5, "16:9", images=["https://x/1.png", "https://x/2.png"])
        self.assertEqual((payload["mode"], payload["images"]), ("reference", ["https://x/1.png", "https://x/2.png"]))
        self.assertNotIn("first_frame", payload)
        with self.assertRaisesRegex(AgnesError, "at most 5"):
            Agnes.video_payload("p", 5, "16:9", images=["u"] * 6)
        with self.assertRaisesRegex(AgnesError, "not both"):
            Agnes.video_payload("p", 5, "16:9", first_frame="u", images=["u"])

    def test_last_frame_only_is_keyframe(self):
        payload = Agnes.video_payload("p", 5, "16:9", last_frame="https://x/end.png")
        self.assertEqual((payload["mode"], payload["last_frame"]), ("keyframe", "https://x/end.png"))
        self.assertNotIn("first_frame", payload)
        self.assertNotIn("aspect_ratio", payload)

    def test_first_and_last_frame(self):
        payload = Agnes.video_payload("p", 5, "16:9", first_frame="a", last_frame="b")
        self.assertEqual((payload["mode"], payload["first_frame"], payload["last_frame"]), ("keyframe", "a", "b"))

    def test_audio_only_is_reference(self):
        payload = Agnes.video_payload("p", 5, "16:9", audios=["data:audio/mpeg;base64,AA"])
        self.assertEqual((payload["mode"], payload["audios"]), ("reference", ["data:audio/mpeg;base64,AA"]))
        self.assertNotIn("images", payload)
        self.assertEqual(payload["aspect_ratio"], "16:9")

    def test_images_and_audios_together(self):
        payload = Agnes.video_payload("p", 5, "16:9", images=["i"], audios=["a1", "a2", "a3"])
        self.assertEqual((payload["mode"], payload["images"], payload["audios"]), ("reference", ["i"], ["a1", "a2", "a3"]))

    def test_more_than_three_audios_is_refused(self):
        with self.assertRaisesRegex(AgnesError, "at most 3"):
            Agnes.video_payload("p", 5, "16:9", audios=["a"] * 4)

    def test_frames_and_references_never_mix(self):
        with self.assertRaisesRegex(AgnesError, "not both"):
            Agnes.video_payload("p", 5, "16:9", last_frame="e", audios=["a"])

    def test_seed_is_sent_and_zero_counts(self):
        self.assertEqual(Agnes.video_payload("p", 5, "16:9", seed=0)["seed"], 0)
        self.assertNotIn("seed", Agnes.video_payload("p", 5, "16:9"))

    def test_start_video_sends_every_new_input(self):
        self.agnes().start_video("p", seconds=5, ratio="16:9", last_frame="e", seed=7)
        body = [s for s in FakeAgnes.seen if s[1] == "/v1/videos"][0][3]
        self.assertEqual((body["mode"], body["last_frame"], body["seed"]), ("keyframe", "e", 7))

    def test_data_uri_types(self):
        with tempfile.TemporaryDirectory() as folder:
            def made(name, data):
                path = Path(folder) / name
                path.write_bytes(data)
                return data_uri(path).split(";")[0]
            self.assertEqual(made("a.mp3", b"ID3...."), "data:audio/mpeg")
            self.assertEqual(made("a.wav", b"RIFF...."), "data:audio/wav")
            self.assertEqual(made("a.m4a", b"....ftypM4A"), "data:audio/mp4")
            self.assertEqual(made("a.png", b"\x89PNG...."), "data:image/png")
            self.assertEqual(made("photo.png", b"\xff\xd8\xff...."), "data:image/jpeg")  # the bytes decide for pictures
            with self.assertRaisesRegex(AgnesError, "PNG, JPG, MP3, WAV or M4A"):
                made("a.gif", b"GIF89a")

    def test_image_refuses_more_than_three_references(self):
        with self.assertRaisesRegex(AgnesError, "at most 3"):
            self.agnes().image("a kite", references=["data:image/png;base64,AA"] * 4)
        self.assertEqual(FakeAgnes.seen, [])  # nothing was sent, so nothing was billed

    def test_429_waits_busy_wait_and_503_waits_queue_wait(self):
        FakeAgnes.create_replies = [429, 503, 200]
        waits = []
        agnes = self.agnes(sleep=waits.append, queue_wait=5, busy_wait=65)
        self.assertEqual(agnes.start_video("p", seconds=5, ratio="16:9"), "vid_1")
        self.assertEqual(waits, [65, 5])

    def test_download_waits_for_a_not_ready_video(self):
        FakeAgnes.download_bodies = [NOT_READY, MP4]
        waits = []
        with tempfile.TemporaryDirectory() as folder:
            path = self.agnes(sleep=waits.append, ready_wait=30).download(f"{self.host}/files/v.mp4", "video", Path(folder), "x")
            self.assertEqual(path.read_bytes(), MP4)
        self.assertEqual(waits, [30])

    def test_download_gives_up_after_ready_tries(self):
        FakeAgnes.download_bodies = [NOT_READY] * 20
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(AgnesError, "not ready"):
                self.agnes(ready_tries=4).download(f"{self.host}/files/v.mp4", "video", Path(folder), "x")
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual(len([s for s in FakeAgnes.seen if s[1].startswith("/files/")]), 4)

    def test_full_run_saves_an_mp4(self):
        FakeAgnes.poll_replies = [{"status": "queued"}, {"status": "processing", "progress": 40}, self.done()]
        statuses = []
        agnes = self.agnes()
        with tempfile.TemporaryDirectory() as folder:
            video_id = agnes.start_video("p", seconds=5, ratio="16:9")
            url = agnes.await_video(video_id, on_status=lambda *a: statuses.append(a[:2]))
            path = agnes.download(url, "video", Path(folder) / "set", "set_01")
            self.assertEqual(path.suffix, ".mp4")
            self.assertEqual(path.read_bytes(), MP4)
        self.assertEqual(statuses, [("queued", None), ("processing", 40)])
        create = [s for s in FakeAgnes.seen if s[0] == "POST"][0]
        self.assertEqual(create[1], "/v1/videos")
        self.assertEqual(create[2], "Bearer KEY")
        self.assertEqual(create[3]["mode"], "text")
        query = urllib.parse.parse_qs(urllib.parse.urlparse([s for s in FakeAgnes.seen if "agnesapi" in s[1]][0][1]).query)
        self.assertEqual(query, {"video_id": ["vid_1"], "model_name": ["agnes-video-2.5-flash"]})

    def test_the_api_key_is_not_sent_to_the_download_link(self):
        FakeAgnes.poll_replies = [self.done()]
        with tempfile.TemporaryDirectory() as folder:
            self.make_video(self.agnes(), Path(folder))
        download = [s for s in FakeAgnes.seen if s[1].startswith("/files/")][0]
        self.assertIsNone(download[2])

    def test_waits_out_a_full_queue_then_succeeds(self):
        FakeAgnes.create_replies = [503, 503, 200]
        waits, told = [], []
        agnes = self.agnes(sleep=waits.append, notify=told.append, queue_wait=65)
        self.assertEqual(agnes.start_video("p", seconds=5, ratio="16:9"), "vid_1")
        self.assertEqual(waits, [65, 65])
        self.assertEqual(len(told), 2)
        self.assertIn("queue is full", told[0])

    def test_gives_up_when_the_queue_stays_full(self):
        FakeAgnes.create_replies = [503] * 100
        now = [0]

        def sleep(seconds):  # waiting moves the fake clock forward
            now[0] += seconds

        agnes = self.agnes(sleep=sleep, clock=lambda: now[0], queue_wait=65)
        with self.assertRaisesRegex(AgnesError, "still busy"):
            agnes.start_video("p", seconds=5, ratio="16:9", wait_minutes=3)
        self.assertEqual(len(FakeAgnes.seen), 3)  # 3 minutes at one try per 65s, not 100 requests

    def test_a_bad_request_is_not_retried(self):
        FakeAgnes.create_replies = [400]
        with self.assertRaisesRegex(AgnesError, "HTTP 400"):
            self.agnes().start_video("p", seconds=5, ratio="16:9")
        self.assertEqual(len(FakeAgnes.seen), 1)

    def test_a_failed_video_reports_the_reason(self):
        FakeAgnes.poll_replies = [{"status": "failed", "error": "bad prompt"}]
        with self.assertRaisesRegex(VideoFailed, "bad prompt"):
            self.agnes().await_video("vid_1")

    def test_survives_a_few_failed_status_checks(self):
        FakeAgnes.poll_replies = [429, 503, self.done()]
        self.assertTrue(self.agnes().await_video("vid_1").endswith("/files/v.mp4"))

    def test_gives_up_when_status_checks_keep_failing(self):
        FakeAgnes.poll_replies = [503] * 50
        with self.assertRaisesRegex(AgnesError, "kept failing"):
            self.agnes().await_video("vid_1")
        self.assertEqual(len(FakeAgnes.seen), MAX_POLL_ERRORS)

    def test_times_out_if_the_video_never_finishes(self):
        ticks = iter(range(0, 100000, 100))
        with self.assertRaisesRegex(AgnesError, "not finished"):
            self.agnes(clock=lambda: next(ticks)).await_video("vid_1", timeout=1000)

    def test_rejects_an_error_page_instead_of_a_video(self):
        FakeAgnes.download_body = b"<html>expired</html>" + b" " * 2000
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(AgnesError, "not a video"):
                self.agnes().download(f"{self.host}/files/v.mp4", "video", Path(folder), "x")
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_reply_without_a_video_id_is_an_error_and_is_not_retried(self):
        FakeAgnes.create_replies = [201]  # a success code with the wrong body: no video_id
        with self.assertRaisesRegex(AgnesError, "can't be read|no video_id"):
            self.agnes().start_video("p", seconds=5, ratio="16:9")
        self.assertEqual(len(FakeAgnes.seen), 1)  # retrying could submit the video twice

    def test_text_and_images_are_retried_when_agnes_is_busy(self):
        FakeAgnes.create_replies = []
        FakeAgnes.chat_replies = [503, 200]
        told, waits = [], []
        agnes = self.agnes(tries=3, retry_wait=7, sleep=waits.append, notify=told.append)
        self.assertEqual(agnes.chat("system", "user"), "hello")
        self.assertEqual(waits, [7])
        self.assertIn("busy (HTTP 503)", told[0])

    def test_without_retries_the_first_busy_answer_is_final(self):
        FakeAgnes.chat_replies = [503, 200]
        with self.assertRaisesRegex(AgnesError, "HTTP 503"):
            self.agnes().chat("system", "user")

    def test_image_returns_the_url_and_sends_the_reference(self):
        url = self.agnes().image("a kite", model="agnes-image-2.1-flash", ratio="1:1", references=["data:image/png;base64,AA", "data:image/png;base64,BB"])
        self.assertEqual(url, f"{self.host}/files/i.png")
        body = [s for s in FakeAgnes.seen if s[1] == "/v1/images/generations"][0][3]
        self.assertEqual((body["model"], body["ratio"], body["extra_body"]["image"]),
                         ("agnes-image-2.1-flash", "1:1", ["data:image/png;base64,AA", "data:image/png;base64,BB"]))

    def test_an_unexpected_reply_shape_is_a_clear_error(self):
        FakeAgnes.chat_replies = ["odd"]
        with self.assertRaisesRegex(AgnesError, "can't be read"):
            self.agnes().chat("s", "u")

    def test_shot_replies_are_cleaned_up(self):
        reply = "**OUTFIT:** red coat.\n\n1) First\n2. Second\n- Third\n# Notes\n```\nFourth"
        self.assertEqual(parse_shot_reply(reply), ("red coat", ["First", "Second", "Third", "Fourth"]))
        self.assertEqual(parse_shot_reply(reply, 2)[1], ["First", "Second"])


class KeyTest(unittest.TestCase):
    """Where the API key is found and saved, using a temporary folder instead of the real .env files."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.own, self.parent = root / "project" / ".env", root / ".env"
        self.own.parent.mkdir()
        self.patches = [mock.patch.object(config, "ENV_FILE", self.own),
                        mock.patch.object(config, "ENV_FILES", [self.own, self.parent]),
                        mock.patch.dict("os.environ", {}, clear=False)]
        for patch in self.patches:
            patch.start()
        os.environ.pop("AGNES_API_KEY", None)

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.tmp.cleanup()

    def test_the_project_file_wins_then_the_parent_then_the_environment(self):
        with self.assertRaises(ConfigError):
            config.load_api_key()
        os.environ["AGNES_API_KEY"] = "from-env"
        self.assertEqual(config.load_api_key(), "from-env")
        self.parent.write_text('export AGNES_API_KEY="from-parent"\n', encoding="utf-8")
        self.assertEqual(config.load_api_key(), "from-parent")
        self.own.write_text("AGNES_API_KEY=\n", encoding="utf-8")  # empty: keep looking
        self.assertEqual(config.load_api_key(), "from-parent")
        self.own.write_text("\ufeffAGNES_API_KEY=from-project\n", encoding="utf-8")
        self.assertEqual(config.load_api_key(), "from-project")

    def test_saving_replaces_only_the_key_line(self):
        self.own.write_text("OTHER=1\nAGNES_API_KEY=old\n", encoding="utf-8")
        self.assertEqual(config.save_api_key("  'sk-new'  "), self.own)
        self.assertEqual(self.own.read_text(encoding="utf-8"), "OTHER=1\nAGNES_API_KEY=sk-new\n")
        for bad in ("", "   ", "sk new"):
            with self.assertRaises(ConfigError):
                config.save_api_key(bad)


if __name__ == "__main__":
    unittest.main()
