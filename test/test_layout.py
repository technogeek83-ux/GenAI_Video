r"""Keeps the project tidy (5S: Sustain). Free, offline:

    python test\test_layout.py -v

Fails when a new top-level item appears without being added to ALLOWED (and so to the
README), when a stray file lands where only folders belong, or when a folder named in
agnes/config.py is missing from the README.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agnes

ROOT = agnes.PROJECT
README = (ROOT / "README.md").read_text(encoding="utf-8")

ALLOWED = {  # everything that may sit at the top of the project, and why
    "README.md", ".env.example", "start_studio.bat",  # open these
    "agnes", "cli", "studio",  # code: python -m cli ..., python -m studio
    "setup", "docs", "test", "input", "output",  # the rest
}
IGNORED = {"__pycache__", ".git", ".gitignore", ".claude", ".superpowers", ".venv", ".env"}
KEEP = ".gitkeep"  # an empty file that keeps an empty folder in git


class LayoutTest(unittest.TestCase):
    def test_nothing_unexpected_at_the_top(self):
        found = {p.name for p in ROOT.iterdir()} - IGNORED
        self.assertEqual(sorted(found - ALLOWED), [], "new top-level item: add it to ALLOWED and the README")
        self.assertEqual(sorted(ALLOWED - found), [], "listed in ALLOWED but missing")

    def test_input_holds_only_launchers_and_the_known_folders(self):
        known = {"prompts", "briefs", "references", "_archive"}
        for item in agnes.INPUT.iterdir():
            if item.name == KEEP:
                continue
            if item.is_dir():
                self.assertIn(item.name, known, f"input/{item.name} is not a known folder")
            else:
                self.assertEqual(item.suffix, ".bat", f"input/{item.name}: prompt files belong in input/prompts")

    def test_output_holds_only_folders(self):
        for item in agnes.OUTPUT.iterdir():
            if item.name == KEEP:
                continue
            self.assertTrue(item.is_dir(), f"output/{item.name}: results belong in a project or output/batch folder")

    def test_prompt_files_are_text(self):
        for item in agnes.PROMPTS.iterdir():
            if item.name == KEEP:
                continue
            self.assertEqual(item.suffix, ".txt", f"input/prompts/{item.name}")

    def test_every_top_level_folder_is_in_the_readme(self):
        for name in ALLOWED:
            if (ROOT / name).is_dir():
                self.assertIn(f"`{name}\\`", README, f"README does not mention {name}\\")

    def test_the_readme_names_the_configured_folders(self):
        for folder in (agnes.PROMPTS, agnes.BRIEFS, agnes.REFERENCES, agnes.BATCH):
            rel = str(folder.relative_to(ROOT)).replace("/", "\\")
            self.assertIn(rel, README)

    def test_launchers_call_tools_that_exist(self):
        from cli.__main__ import TOOLS
        for bat, tool in (("generate_images.bat", "images"), ("generate_videos.bat", "videos")):
            text = (agnes.INPUT / bat).read_text(encoding="utf-8")
            self.assertIn(f"-m cli {tool}", text)
            self.assertIn(tool, TOOLS)
            self.assertIn("setup\\python.bat", text)
        studio = (ROOT / "start_studio.bat").read_text(encoding="utf-8")
        self.assertIn("-m studio", studio)
        for helper in ("python.bat", "ffmpeg.bat"):
            self.assertIn(f"setup\\{helper}", studio)
            self.assertTrue((ROOT / "setup" / helper).is_file())
        self.assertTrue((ROOT / "studio" / "web" / "index.html").is_file())

    def test_the_example_settings_file_is_kept_by_git(self):
        self.assertIn("!.env.example", (ROOT / ".gitignore").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
