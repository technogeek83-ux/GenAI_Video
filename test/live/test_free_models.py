r"""Live tests for the Agnes AI models listed as free on the pricing page.

    python test\live\test_free_models.py -v              all tests
    python test\live\test_free_models.py -v -k text      only the text model
    python test\live\test_free_models.py -v -k image     only the image models
    python test\live\test_free_models.py -v -k video     only the video model (takes minutes)
"""

import json
import sys
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # the project folder, for the agnes package

from agnes import ConfigError, load_api_key

HOST = "https://apihub.agnes-ai.com"
VIDEO_MODEL = "agnes-video-2.5-flash"
VIDEO_TIMEOUT = 900  # seconds; the official app says a video takes 6-10 minutes
# Free accounts get about 1 video request per minute, and the free queue fills up.
POLL_EVERY = 30  # seconds
BUSY_WAIT = 65  # seconds to wait after "queue full" or "rate limited"
BUSY_TRIES = 5


class AgnesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.key = load_api_key()
        except ConfigError as e:
            raise unittest.SkipTest(f"no API key: {e}")

    def call(self, path, body=None, timeout=60, tries=1):
        """POST body as JSON, or GET if there is no body. Returns parsed JSON.

        With tries > 1, waits and retries while the free tier is busy, and
        skips the test (rather than failing it) if it stays busy.
        """
        request = urllib.request.Request(
            HOST + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self.key}",
                "Content-Type": "application/json",
                "User-Agent": "agnes-model-tests/1.0",
            },
        )
        for attempt in range(1, tries + 1):
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as e:
                detail = f"HTTP {e.code}: {e.read().decode(errors='replace')[:500]}"
                busy = e.code == 429 or "video_queue_full" in detail
                if not busy or tries == 1:
                    self.fail(detail)
                if attempt == tries:
                    self.skipTest(f"free tier still busy after {tries} tries. {detail}")
                print(f"\n  busy (HTTP {e.code}), try {attempt}/{tries}, waiting {BUSY_WAIT}s", flush=True)
                time.sleep(BUSY_WAIT)
            except (urllib.error.URLError, TimeoutError, ValueError) as e:
                self.fail(f"request to {path} failed: {e}")

    def check_image(self, model):
        data = self.call(
            "/v1/images/generations",
            {
                "model": model,
                "prompt": "A red apple on a white table",
                "size": "1024x1024",
                "extra_body": {"response_format": "url"},
            },
            timeout=360,
        )
        url = data["data"][0]["url"]
        self.assertTrue(url.startswith("http"), data)
        print(f"\n  {model}: {url}")

    def test_text_3_0_flash(self):
        data = self.call(
            "/v1/chat/completions",
            {
                "model": "agnes-3.0-flash",
                "messages": [{"role": "user", "content": "What is 2+3? Reply with the number only."}],
                "max_tokens": 1024,
            },
        )
        self.assertIn("5", data["choices"][0]["message"]["content"])

    def test_image_2_0_flash(self):
        self.check_image("agnes-image-2.0-flash")

    def test_image_2_1_flash(self):
        self.check_image("agnes-image-2.1-flash")

    def test_image_2_5_flash(self):
        self.check_image("agnes-image-2.5-flash")

    def test_video_2_5_flash(self):
        task = self.call(
            "/v1/videos",
            {
                "model": VIDEO_MODEL,
                "prompt": "A paper boat floating on a calm pond",
                "mode": "text",
                "seconds": "4",
                "size": "720P",
                "aspect_ratio": "16:9",
            },
            tries=BUSY_TRIES,
        )
        self.assertIn("video_id", task)
        query = urllib.parse.urlencode({"video_id": task["video_id"], "model_name": VIDEO_MODEL})

        print(f"\n  submitted video_id {task['video_id']}, usually takes 6-10 minutes", flush=True)
        start = time.monotonic()
        deadline = start + VIDEO_TIMEOUT
        while time.monotonic() < deadline:
            time.sleep(POLL_EVERY)
            result = self.call(f"/agnesapi?{query}", tries=BUSY_TRIES)
            if result.get("status") == "failed":
                self.fail(f"video generation failed: {result.get('error')}")
            if result.get("status") == "completed":
                self.assertTrue(result["url"].startswith("http"), result)
                print(f"\n  {VIDEO_MODEL}: {result['url']}")
                return
            elapsed = int(time.monotonic() - start)
            print(f"  {elapsed // 60}m{elapsed % 60:02d}s {result.get('status')} {result.get('progress')}%", flush=True)
        self.fail(f"video not finished after {VIDEO_TIMEOUT}s (video_id {task['video_id']})")


if __name__ == "__main__":
    unittest.main()
