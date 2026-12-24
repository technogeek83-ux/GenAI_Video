r"""Offline tests for the video command-line tool (cli/videos.py). Only --dry-run is used, so
nothing is sent anywhere.

    python test\test_cli.py -v
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cli import videos  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
JPG = b"\xff\xd8\xff" + b"\0" * 64


class VideoOptions(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.prompts = self.dir / "shots.txt"
        self.prompts.write_text("A cat on a windowsill\n", encoding="utf-8")
        for name, data in (("a.png", PNG), ("b.jpg", JPG), ("c.png", PNG), ("tone.mp3", b"ID3" + b"\0" * 32)):
            (self.dir / name).write_bytes(data)

    def run_tool(self, *options):
        """(exit code, printed text, payload or None) for a dry run with these options."""
        out = io.StringIO()
        argv = ["videos", str(self.prompts), "--dry-run", *options]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                videos.main()
                code = 0
            except SystemExit as stop:
                code = stop.code if isinstance(stop.code, int) else 1
                if isinstance(stop.code, str):
                    out.write(stop.code)
        text = out.getvalue() + err.getvalue()
        start, end = text.find("{"), text.rfind("}")
        return code, text, json.loads(text[start:end + 1]) if start >= 0 and code == 0 else None

    def file(self, name):
        return str(self.dir / name)

    def test_no_pictures_or_sounds_makes_a_video_from_text(self):
        code, _, payload = self.run_tool("--ratio", "9:16")
        self.assertEqual(code, 0)
        self.assertEqual((payload["mode"], payload["aspect_ratio"]), ("text", "9:16"))
        self.assertNotIn("seed", payload)

    def test_first_and_last_frames_with_a_seed(self):
        code, text, payload = self.run_tool("--first", self.file("a.png"), "--last", self.file("b.jpg"), "--seed", "7")
        self.assertEqual(code, 0)
        self.assertEqual((payload["mode"], payload["seed"]), ("keyframe", 7))
        self.assertTrue(payload["first_frame"].startswith("data:image/png;base64,"))
        self.assertTrue(payload["last_frame"].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("aspect_ratio", payload)
        self.assertIn("KB", payload["first_frame"])  # shortened for reading, not the whole file
        self.assertIn("shape of the first or last picture", text)

    def test_a_link_is_sent_as_it_is(self):
        _, _, payload = self.run_tool("--last", "https://example.com/end.png")
        self.assertEqual((payload["mode"], payload["last_frame"]), ("keyframe", "https://example.com/end.png"))
        self.assertNotIn("first_frame", payload)

    def test_reference_pictures_and_sounds(self):
        code, _, payload = self.run_tool("--image", self.file("a.png"), "--image", self.file("c.png"),
                                         "--audio", self.file("tone.mp3"))
        self.assertEqual(code, 0)
        self.assertEqual(payload["mode"], "reference")
        self.assertEqual(len(payload["images"]), 2)
        self.assertTrue(payload["audios"][0].startswith("data:audio/mpeg;base64,"))

    def assertRefused(self, options, words):
        code, text, _ = self.run_tool(*options)
        self.assertNotEqual(code, 0)
        self.assertIn(words, text)
        self.assertNotIn("POST", text)  # refused before anything would be sent

    def test_more_than_five_pictures_is_refused(self):
        self.assertRefused([arg for _ in range(6) for arg in ("--image", self.file("a.png"))], "at most 5")

    def test_more_than_three_sounds_is_refused(self):
        self.assertRefused([arg for _ in range(4) for arg in ("--audio", self.file("tone.mp3"))], "at most 3")

    def test_frames_and_references_together_are_refused(self):
        self.assertRefused(["--first", self.file("a.png"), "--image", self.file("c.png")], "not both")

    def test_a_sound_where_a_picture_belongs_is_refused(self):
        self.assertRefused(["--image", self.file("tone.mp3")], "PNG or JPG")
        self.assertRefused(["--audio", self.file("a.png")], "MP3, WAV or M4A")

    def test_a_missing_file_is_refused_by_name(self):
        self.assertRefused(["--first", self.file("nope.png")], "nope.png")

    def test_a_seed_outside_the_range_is_refused(self):
        self.assertRefused(["--seed", "-1"], "--seed")
        self.assertRefused(["--seed", str(2**31)], "--seed")


if __name__ == "__main__":
    unittest.main()
