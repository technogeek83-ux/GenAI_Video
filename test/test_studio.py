r"""Offline tests for Video Studio, using a fake Agnes server and a temporary project folder.

Nothing is sent to Agnes, nothing is billed, and your real projects are untouched:

    python test\test_studio.py -v
"""

import http.client
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agnes import ConfigError, data_uri, parse_breakdown, parse_shot_reply as parse_shots
from studio import app as studio_app
from studio.app import Studio
from studio.errors import Busy
from studio.export import concat_line
from studio.jobs import JobManager
from studio.server import make_server
from studio.store import Store, camera_key, compose_prompt, FRAMING_WORDS, MOVEMENT_WORDS, shot_references

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360f8cfc00000030101009f4d6bd10000000049454e44ae426082"
)
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 3000
MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 200
BREAKDOWN = """OUTFIT: A knee-length red cotton dress with short sleeves
SCENE: Grove | cherry trees at dusk, warm backlight
Wide | slow push in | She walks
Close-up | static | She turns
SCENE: Bridge | a stone bridge at golden hour
Medium | orbit | She smiles
Dutch angle | whip | She laughs"""

WRITTEN_PROMPT = """```
Format: 5 s, 16:9, one continuous shot, no cuts.
Camera: Start wide. Slow push in, ending on her face.
Action: She turns to the window and stops.
```"""


def shots_of(project):
    return [shot for video in project["videos"] for scene in video["scenes"] for shot in scene["shots"]]


def tree(project, change=None):
    """The editable tree the browser would send, after change(videos) has edited it."""
    videos = [{
        "id": v["id"], "title": v["title"], "idea": v["idea"], "ratio": v["ratio"], "seconds": v["seconds"],
        "scenes": [{
            "id": c["id"], "heading": c["heading"], "setting": c["setting"], "outfit": c["outfit"], "references": c["references"],
            "shots": [{"id": s["id"], "prompt": s["prompt"], "framing": s["framing"], "movement": s["movement"], "seconds": s["seconds"]}
                      for s in c["shots"]],
        } for c in v["scenes"]],
    } for v in project["videos"]]
    if change:
        change(videos)
    return videos


class FakeAgnes(BaseHTTPRequestHandler):
    seen = []  # (method, path, parsed JSON body)
    video_polls = 2  # how many "processing" answers before "completed"
    polls_left = 0
    stills_made = 0

    def log_message(self, *args):
        pass

    def reply(self, code, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def base(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append(("POST", self.path, body))
        if self.path == "/v1/chat/completions":
            writing_prompt = body["messages"][0]["content"].startswith("You write one prompt")
            self.reply(200, {"choices": [{"message": {"content": WRITTEN_PROMPT if writing_prompt else BREAKDOWN}}]})
        elif self.path == "/v1/images/generations":
            FakeAgnes.stills_made += 1  # every picture has its own link, like the real service
            self.reply(200, {"data": [{"url": f"{self.base()}/files/still.png?n={FakeAgnes.stills_made}"}]})
        elif self.path == "/v1/videos":
            if body.get("mode") == "keyframe" and "aspect_ratio" in body:  # the real service refuses this
                return self.reply(400, {"code": "invalid_request", "message": "keyframe mode cannot set aspect_ratio"})
            FakeAgnes.polls_left = FakeAgnes.video_polls
            self.reply(200, {"video_id": "vid_1"})
        else:
            self.reply(404, {})

    def do_GET(self):
        self.seen.append(("GET", self.path, None))
        if self.path.split("?")[0] == "/files/still.png":
            self.reply(200, PNG, "image/png")
        elif self.path == "/files/clip.mp4":
            self.reply(200, MP4, "video/mp4")
        elif self.path.startswith("/agnesapi"):
            if FakeAgnes.polls_left > 0:
                FakeAgnes.polls_left -= 1
                self.reply(200, {"status": "in_progress", "progress": 10})
            else:
                self.reply(200, {"status": "completed", "progress": 100, "url": self.base() + "/files/clip.mp4"})
        else:
            self.reply(404, {})


class StudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeAgnes)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.store = Store(cls.root)
        cls.studio = Studio(cls.store, key_provider=lambda: "SECRET-KEY", host=f"http://127.0.0.1:{cls.fake.server_port}",
                            timing={"poll_every": 0.02, "queue_wait": 0.02, "retry_wait": 0.02})
        cls.studio.start()
        cls.server = make_server(cls.studio, 0)
        cls.port = cls.server.server_port
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.studio.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.fake.shutdown()
        cls.fake.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        FakeAgnes.seen = []

    # ---- helpers --------------------------------------------------------------

    def call(self, method, path, body=None, headers=None, raw=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        send = {"Host": host or f"127.0.0.1:{self.port}"}
        if method != "GET":
            send["X-Studio"] = "1"
        send.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        if data is not None and raw is None:
            send["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=send)
        response = conn.getresponse()
        payload = response.read()
        conn.close()
        try:
            return response.status, json.loads(payload), response
        except ValueError:
            return response.status, payload, response

    def new_project(self, title="Test film", shots=2, **shot_fields):
        """A project whose first scene holds `shots` shots, s1a, s2a, ..."""
        _, project, _ = self.call("POST", "/api/projects", {"title": title})

        def fill(videos):
            videos[0]["scenes"][0]["shots"] = [{"id": f"s{n}a", "prompt": f"Shot s{n}a", **shot_fields} for n in range(1, shots + 1)]

        code, project, _ = self.call("PUT", f"/api/projects/{project['id']}", {
            "story": {"character": "A woman, 25", "outfit": "a red dress"}, "videos": tree(project, fill)})
        self.assertEqual(code, 200, project)
        return project

    def put_tree(self, project, change):
        code, data, _ = self.call("PUT", f"/api/projects/{project['id']}", {"videos": tree(project, change)})
        self.assertEqual(code, 200, data)
        return data

    def wait_job(self, job):
        deadline = time.time() + 20
        while time.time() < deadline:
            _, data, _ = self.call("GET", "/api/jobs")
            current = next(j for j in data["jobs"] if j["id"] == job["id"])
            if current["state"] not in ("queued", "running"):
                return current
            time.sleep(0.03)
        self.fail("job did not finish")

    def bodies(self, path):
        return [body for method, p, body in FakeAgnes.seen if p == path]

    # ---- security -------------------------------------------------------------

    def test_rejects_other_hosts_and_missing_header(self):
        self.assertEqual(self.call("GET", "/api/status", host="evil.example:80")[0], 403)
        self.assertEqual(self.call("POST", "/api/projects", {"title": "x"}, headers={"X-Studio": "0"})[0], 403)
        self.assertEqual(self.call("POST", "/api/projects", {"title": "x"}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.call("GET", "/api/status")[0], 200)

    def test_the_api_key_never_leaves_the_server(self):
        for path in ("/api/status", "/api/jobs", "/api/library"):
            self.assertNotIn(b"SECRET-KEY", json.dumps(self.call("GET", path)[1]).encode())
        self.assertTrue(self.call("GET", "/api/status")[1]["has_key"])

    def test_media_cannot_escape_the_project_folders(self):
        (self.root / "secret.txt").write_text("hidden")
        for path in ("/media/secret.txt", "/media/../secret.txt", "/media/%2e%2e/secret.txt", "/media/output"):
            self.assertIn(self.call("GET", path)[0], (400, 404), path)

    def test_security_headers_are_sent(self):
        _, _, response = self.call("GET", "/")
        self.assertIn("default-src 'self'", response.getheader("Content-Security-Policy"))
        self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")

    def test_the_page_scripts_load_from_the_js_folder_only(self):
        code, page, _ = self.call("GET", "/")
        self.assertIn(b'<script type="module" src="/js/main.js">', page)
        code, _, response = self.call("GET", "/js/main.js")
        self.assertEqual(code, 200)
        self.assertTrue(response.getheader("Content-Type").startswith("text/javascript"))
        for path in ("/js/../studio/server.py", "/js/x/main.js", "/studio/server.py"):
            self.assertEqual(self.call("GET", path)[0], 404, path)

    def test_the_studio_can_be_installed_as_an_app(self):
        code, page, _ = self.call("GET", "/")
        self.assertIn(b'rel="manifest" href="/manifest.webmanifest"', page)
        code, manifest, response = self.call("GET", "/manifest.webmanifest")
        self.assertEqual((code, response.getheader("Content-Type")), (200, "application/manifest+json"))
        self.assertEqual((manifest["start_url"], manifest["display"]), ("/", "standalone"))
        sizes = set()
        for icon in manifest["icons"]:
            code, data, response = self.call("GET", icon["src"])
            self.assertEqual((code, response.getheader("Content-Type"), data[:8]), (200, "image/png", PNG[:8]), icon["src"])
            sizes.add(icon["sizes"])
        self.assertTrue({"192x192", "512x512"} <= sizes)  # what browsers need before they offer "Install"

    def test_the_launcher_finds_a_running_studio(self):
        from studio.launch import running_studio
        self.assertTrue(running_studio(self.port))
        self.assertFalse(running_studio(self.fake.server_port))  # something else answers there
        with socket.socket() as spare:
            spare.bind(("127.0.0.1", 0))
            free = spare.getsockname()[1]
        self.assertFalse(running_studio(free))  # nothing answers there

    def test_reference_upload_checks_the_file(self):
        self.assertEqual(self.call("POST", "/api/references", raw=b"not an image", headers={"X-Filename": "a.png"})[0], 400)
        code, data, _ = self.call("POST", "/api/references", raw=PNG, headers={"X-Filename": "My Face!.png"})
        self.assertEqual(code, 201)
        self.assertTrue(data["path"].startswith("input/references/ref-"))

    # ---- projects and the tree ------------------------------------------------

    def test_a_new_project_has_one_video_with_one_scene(self):
        _, project, _ = self.call("POST", "/api/projects", {"title": "Fresh", "ratio": "9:16"})
        self.assertEqual(len(project["videos"]), 1)
        video = project["videos"][0]
        self.assertEqual((video["title"], video["ratio"], len(video["scenes"])), ("Main cut", "9:16", 1))
        self.assertEqual(video["scenes"][0]["shots"], [])
        status = self.call("GET", "/api/status")[1]
        self.assertIn(["close-up", "Close-up"], status["framings"])
        self.assertIn(["push-in", "Push in"], status["movements"])

    def test_validation_of_edits(self):
        project = self.new_project("Validation")
        url = f"/api/projects/{project['id']}"
        self.assertEqual(self.call("PUT", url, {"settings": {"ratio": "5:4"}})[0], 400)
        self.assertEqual(self.call("PUT", url, {"settings": {"seconds": 99}})[0], 400)
        self.assertEqual(self.call("PUT", url, {"settings": {"image_model": "agnes-image-9"}})[0], 400)
        self.assertEqual(self.call("PUT", url, {"references": [{"file": "../../secret.txt", "role": "face"}]})[0], 400)
        self.assertEqual(self.call("PUT", url, {"references": [{"file": "x", "role": "boss"}]})[0], 400)
        self.assertEqual(self.call("PUT", url, {"references": ["x"] * 6})[0], 400)
        self.assertEqual(self.call("GET", "/api/projects/nope")[0], 404)

        def scene(**changes):
            return lambda videos: videos[0]["scenes"][0].update(changes)

        def shot(**changes):
            return lambda videos: videos[0]["scenes"][0]["shots"][0].update(changes)

        bad = [
            lambda v: v.clear(),  # a project needs a video
            lambda v: v[0].update(ratio="5:4"),
            lambda v: v[0].update(seconds=3),
            lambda v: v[0].update(id="x1"),
            lambda v: v.append(dict(v[0])),  # the same video twice
            scene(id="../c"),
            lambda v: v[0]["scenes"].append({"id": "cnew", "shots": [{"id": "s1a"}]}),  # a shot in two scenes
            shot(id="../x"), shot(framing="dutch"), shot(movement="whip"), shot(seconds=13), shot(seconds="5"),
            scene(references=[{"file": "x", "role": "place"}]),
        ]
        for number, change in enumerate(bad):
            self.assertEqual(self.call("PUT", url, {"videos": tree(project, change)})[0], 400, f"bad edit {number}")
        ok = self.put_tree(project, shot(framing="close-up", movement="orbit", seconds=8))
        self.assertEqual({k: shots_of(ok)[0][k] for k in ("framing", "movement", "seconds")},
                         {"framing": "close-up", "movement": "orbit", "seconds": 8})
        self.assertIsNone(shots_of(self.put_tree(ok, shot(seconds=None)))[0]["seconds"])

    def test_projects_get_unique_names_and_delete_goes_to_trash(self):
        a = self.call("POST", "/api/projects", {"title": "Same name"})[1]
        b = self.call("POST", "/api/projects", {"title": "Same name"})[1]
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(self.call("DELETE", f"/api/projects/{a['id']}")[0], 200)
        self.assertNotIn(a["id"], [p["id"] for p in self.call("GET", "/api/projects")[1]["projects"]])
        self.assertTrue(any((self.root / "output" / "_trash").glob(f"{a['id']}-*")))
        self.assertFalse(any("_trash" in i["path"] for i in self.call("GET", "/api/library")[1]["items"]))

    def test_the_browser_cannot_overwrite_media(self):
        project = self.new_project("Media safe", shots=1)
        pid, sid = project["id"], shots_of(project)[0]["id"]
        self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/still")[1])

        def sneaky(videos):
            videos[0]["scenes"][0]["shots"][0].update(prompt="changed", stills=[], videos=[{"file": "x"}], take=3,
                                                       pending={"video_id": "x"})

        shot = shots_of(self.put_tree(project, sneaky))[0]
        self.assertEqual(shot["prompt"], "changed")
        self.assertEqual(len(shot["stills"]), 1)
        self.assertEqual((shot["videos"], shot["take"], shot["pending"]), ([], None, None))

    def test_a_window_with_an_old_copy_cannot_save_over_newer_work(self):
        project = self.new_project("Two windows", shots=1)
        url = f"/api/projects/{project['id']}"
        rev = project["rev"]
        first = self.call("PUT", url, {"rev": rev, "title": "From window A"})[1]
        self.assertEqual(first["rev"], rev + 1)
        code, data, _ = self.call("PUT", url, {"rev": rev, "title": "From window B"})  # B still holds rev
        self.assertEqual((code, data["stale"]), (409, True))
        self.assertEqual(self.call("GET", url)[1]["title"], "From window A")
        self.assertEqual(self.call("PUT", url, {"rev": first["rev"], "title": "B, after reloading"})[0], 200)
        media_rev = self.call("GET", url)[1]["rev"]
        self.wait_job(self.call("POST", f"{url}/shots/{shots_of(project)[0]['id']}/still")[1])
        self.assertEqual(self.call("GET", url)[1]["rev"], media_rev)  # a finished still doesn't make a window stale

    def test_shots_keep_their_media_when_moved_to_another_scene_or_video(self):
        project = self.new_project("Mover", shots=2)
        pid = project["id"]
        for shot in shots_of(project):
            self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{shot['id']}/still")[1])
        made = self.call("GET", f"/api/projects/{pid}")[1]

        def regroup(videos):
            first, second = videos[0]["scenes"][0]["shots"]
            videos[0]["scenes"][0]["shots"] = [first]
            videos[0]["scenes"].append({"id": "cbridge", "heading": "Bridge", "shots": []})
            videos.append({"id": "vreel", "title": "Reel", "ratio": "9:16", "scenes": [{"id": "creel", "shots": [second]}]})

        after = self.put_tree(made, regroup)
        self.assertEqual([v["title"] for v in after["videos"]], ["Main cut", "Reel"])
        self.assertEqual(after["videos"][1]["ratio"], "9:16")
        self.assertEqual(after["videos"][0]["scenes"][1]["heading"], "Bridge")
        moved = after["videos"][1]["scenes"][0]["shots"][0]
        self.assertEqual(moved["id"], "s2a")
        self.assertEqual(moved["stills"], shots_of(made)[1]["stills"])
        listed = next(p for p in self.call("GET", "/api/projects")[1]["projects"] if p["id"] == pid)
        self.assertEqual((listed["videos"], listed["shots"]), (2, 2))

    def test_an_old_flat_project_opens_as_one_video(self):
        project = self.new_project("Old flat", shots=1)
        path = self.root / "output" / project["id"] / "project.json"
        old = {"title": "Old flat", "settings": {"ratio": "9:16", "seconds": 7, "image_model": "agnes-image-2.1-flash"},
               "story": {"idea": "a walk", "character": "A man", "outfit": "", "style": "Film"},
               "reference": "input/references/old.png",
               "shots": [{"id": "sold1", "prompt": "He walks", "stills": [], "chosen": None, "videos": [{"file": "f.mp4"}], "pending": None}]}
        path.write_text(json.dumps(old), encoding="utf-8")
        opened = self.call("GET", f"/api/projects/{project['id']}")[1]
        self.assertNotIn("shots", opened)
        self.assertNotIn("reference", opened)
        self.assertNotIn("idea", opened["story"])
        self.assertEqual(opened["references"], [{"file": "input/references/old.png", "role": "face"}])
        video = opened["videos"][0]
        self.assertEqual((video["title"], video["idea"], video["ratio"], video["seconds"]), ("Main cut", "a walk", "9:16", 7))
        shot = video["scenes"][0]["shots"][0]
        self.assertEqual((shot["id"], shot["prompt"], shot["framing"], shot["take"]), ("sold1", "He walks", "", None))
        self.assertEqual(shot["videos"], [{"file": "f.mp4"}])
        again = self.call("GET", f"/api/projects/{project['id']}")[1]
        self.assertEqual(again["videos"][0]["id"], video["id"])  # stable ids until the first save
        self.assertEqual(again["videos"][0]["scenes"][0]["id"], video["scenes"][0]["id"])

    def test_full_prompts_layer_the_bible_scene_and_camera(self):
        project = self.new_project("Prompts", framing="close-up", movement="push-in")

        def dress(videos):
            videos[0]["scenes"][0].update(setting="a cherry grove at dusk", outfit="a white linen shirt")

        shots = shots_of(self.put_tree(project, dress))
        still, motion = shots[0]["full_prompt"], shots[0]["motion_prompt"]
        self.assertTrue(still.startswith("A woman, 25. Shot s1a. Setting: a cherry grove at dusk. Close-up."), still)
        self.assertIn("exactly the same design in every shot: a white linen shirt", still)
        self.assertNotIn("red dress", still)  # the scene's costume replaces the project's wardrobe
        self.assertNotIn("Camera:", still)  # a still can't move
        self.assertIn("Close-up. Camera: slow push in toward the subject.", motion)

    # ---- jobs that call Agnes -------------------------------------------------

    def test_write_a_video_prompt_and_use_it_in_its_mode(self):
        project = self.new_project("Prompt writer", shots=2, mode="text")
        pid = project["id"]
        url = f"/api/projects/{pid}/shots/s1a"
        clean = WRITTEN_PROMPT.strip("`").strip()

        done = self.wait_job(self.call("POST", f"{url}/prompt", {"mode": "text"})[1])
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(done["result"]["mode"], "text")
        system, user = (m["content"] for m in self.bodies("/v1/chat/completions")[-1]["messages"])
        self.assertIn("agnes-video-2.5-flash", system)
        self.assertIn("Never invent a tag or use @Image", system)
        self.assertIn("Mode: text", user)
        self.assertIn("The moment: Shot s1a", user)
        self.assertIn("Character: A woman, 25", user)
        self.assertIn("Outfit: a red dress", user)
        self.assertNotIn("<Picture", user)  # text mode sends no pictures, so none are named

        shot = shots_of(self.call("GET", f"/api/projects/{pid}")[1])[0]
        self.assertEqual((shot["video_prompt"], shot["video_prompt_mode"]), (clean, "text"))  # code fences dropped
        self.assertEqual((shot["motion_prompt"], shot["prompt_source"]), (clean, "written"))

        self.wait_job(self.call("POST", f"{url}/video", {"mode": "text"})[1])
        self.assertEqual(self.bodies("/v1/videos")[-1]["prompt"], clean)  # the written prompt is what Agnes gets

        def edit(videos, **fields):
            for shot in videos[0]["scenes"][0]["shots"]:
                if shot["id"] == "s1a":
                    shot.update(fields)
            return videos

        # A shot switched to another mode falls back to the built prompt, and says so.
        data = self.put_tree(project, lambda videos: edit(videos, mode="start"))
        shot = shots_of(data)[0]
        self.assertEqual(shot["prompt_source"], "stale")
        self.assertNotEqual(shot["motion_prompt"], clean)
        # Edits keep the mode it was written for; emptying the box goes back to the built prompt.
        data = self.put_tree(data, lambda videos: edit(videos, mode="text", video_prompt="Camera: locked off."))
        self.assertEqual([shots_of(data)[0][k] for k in ("video_prompt", "video_prompt_mode", "prompt_source")],
                         ["Camera: locked off.", "text", "written"])
        data = self.put_tree(data, lambda videos: edit(videos, video_prompt=""))
        self.assertEqual([shots_of(data)[0][k] for k in ("video_prompt_mode", "prompt_source")], [None, "built"])
        # A prompt typed by hand has no mode, so it is used in every mode.
        data = self.put_tree(data, lambda videos: edit(videos, mode="start", video_prompt="My own prompt."))
        self.assertEqual((shots_of(data)[0]["motion_prompt"], shots_of(data)[0]["prompt_source"]), ("My own prompt.", "written"))

        # A mode that can't run yet, or a shot with no moment, is refused before anything is sent.
        self.assertEqual(self.call("POST", f"{url}/prompt", {"mode": "start"})[0], 400)  # no still or start frame
        self.assertEqual(self.call("POST", f"{url}/prompt", {"mode": "sideways"})[0], 400)
        data = self.put_tree(data, lambda videos: edit(videos, prompt=""))
        self.assertEqual(self.call("POST", f"{url}/prompt", {"mode": "text"})[0], 400)

    def test_takes_keep_a_recipe_and_can_be_remade(self):
        project = self.new_project("Recipes", shots=1, mode="text", seed=42)
        pid = project["id"]
        url = f"/api/projects/{pid}/shots/s1a"
        self.wait_job(self.call("POST", f"{url}/still")[1])
        still = shots_of(self.store.get(pid))[0]["stills"][0]
        self.assertEqual((still["provider"], still["model"]), ("agnes", "agnes-image-2.5-flash"))
        self.assertIn("Shot s1a", still["prompt"])
        self.assertTrue((self.root / still["file"]).with_suffix(".json").is_file())  # the recipe travels with the file

        self.assertEqual(self.wait_job(self.call("POST", f"{url}/video", {"mode": "reference"})[1])["state"], "done")
        take = shots_of(self.store.get(pid))[0]["videos"][0]
        sent = self.bodies("/v1/videos")[-1]
        self.assertEqual(take["prompt"], sent["prompt"])  # the record is what was sent, not a rebuild
        self.assertEqual((take["mode"], take["seed"], take["seconds"], take["ratio"]), ("reference", 42, 5, "16:9"))
        self.assertEqual(take["files"], {"images": [still["file"]], "audios": []})
        self.assertEqual(len(take["fingerprints"][still["file"]]), 16)
        sidecar = json.loads((self.root / take["file"]).with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["prompt"], take["prompt"])

        # Change the shot: Remake exactly still sends the recipe, not the new text.
        self.put_tree(self.store.get(pid), lambda videos: videos[0]["scenes"][0]["shots"][0].update(prompt="Something else"))
        self.assertEqual(self.wait_job(self.call("POST", f"{url}/remake", {"index": 0})[1])["state"], "done")
        again = self.bodies("/v1/videos")[-1]
        self.assertEqual((again["prompt"], again["seed"], again["mode"]), (sent["prompt"], 42, "reference"))
        self.assertEqual(again["images"], sent["images"])
        done = self.wait_job(self.call("POST", f"{url}/remake", {"index": 0, "new_seed": True})[1])
        self.assertEqual(done["state"], "done")
        reseeded = self.bodies("/v1/videos")[-1]
        self.assertEqual(reseeded["prompt"], sent["prompt"])
        self.assertTrue(0 <= reseeded["seed"] <= 2**31 - 1)
        self.assertEqual(len(shots_of(self.store.get(pid))[0]["videos"]), 3)

        # Takes from before recipes, or that don't exist, are refused.
        def old_take(p):
            shots_of(p)[0]["videos"][0].pop("prompt")
        self.store.mutate(pid, old_take)
        self.assertEqual(self.call("POST", f"{url}/remake", {"index": 0})[0], 400)
        self.assertEqual(self.call("POST", f"{url}/remake", {"index": 9})[0], 400)

    def test_approvals_follow_the_chosen_still_and_take(self):
        project = self.new_project("Approvals", shots=1, mode="text")
        pid = project["id"]
        url = f"/api/projects/{pid}/shots/s1a"
        stage = lambda: shots_of(self.call("GET", f"/api/projects/{pid}")[1])[0]["stage"]
        self.assertEqual(stage(), "empty")
        self.assertEqual(self.call("POST", f"{url}/approve", {"what": "still"})[0], 400)  # nothing to approve
        for _ in range(2):
            self.wait_job(self.call("POST", f"{url}/still")[1])
        self.assertEqual(stage(), "still")
        code, data, _ = self.call("POST", f"{url}/approve", {"what": "still"})
        self.assertEqual((code, shots_of(data)[0]["stage"]), (200, "ready"))
        self.call("POST", f"{url}/choose", {"kind": "still", "index": 0})  # another still: the approval no longer applies
        self.assertEqual(stage(), "still")
        self.call("POST", f"{url}/choose", {"kind": "still", "index": 1})
        self.assertEqual(stage(), "ready")
        self.wait_job(self.call("POST", f"{url}/video", {"mode": "text"})[1])
        self.assertEqual(stage(), "take")
        self.call("POST", f"{url}/approve", {"what": "take"})
        self.assertEqual(stage(), "approved")
        self.call("POST", f"{url}/approve", {"what": "take", "value": False})
        self.assertEqual(stage(), "take")
        self.assertEqual(self.call("POST", f"{url}/approve", {"what": "sideways"})[0], 400)

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_chain_starts_the_next_shot_on_the_last_frame(self):
        project = self.new_project("Chain", shots=2, mode="text")
        pid = project["id"]
        clip = self.root / "output" / pid / "videos" / "real.mp4"  # a real 1-second clip, since the fake one is not a video
        clip.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=64x36:d=1", str(clip)], check=True)

        def give_take(p):
            shots_of(p)[0]["videos"].append({"file": f"output/{pid}/videos/real.mp4", "at": 1, "mode": "text"})
        self.store.mutate(pid, give_take)
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/shots/s2a/chain")[0], 400)  # no take, and last shot
        before = self.store.get(pid)["rev"]
        done = self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/s1a/chain")[1])
        self.assertEqual(done["state"], "done", done)
        project = self.store.get(pid)
        nxt = shots_of(project)[1]
        self.assertEqual(done["result"]["shot"], "s2a")
        self.assertEqual(nxt["start_frame"], done["result"]["file"])
        self.assertEqual((nxt["mode"], nxt["chosen"], nxt["stills"][0]["from_take"]), ("start", 0, f"output/{pid}/videos/real.mp4"))
        self.assertTrue((self.root / nxt["start_frame"]).read_bytes().startswith(b"\x89PNG"))
        self.assertEqual(project["rev"], before + 1)  # open windows reload instead of saving the old mode over it

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_animatic_holds_stills_fills_gaps_and_adds_music(self):
        project = self.new_project("Animatic", shots=3, mode="text", seconds=4)
        pid, vid = project["id"], project["videos"][0]["id"]
        folder = self.root / "output" / pid / "videos"
        folder.mkdir(parents=True, exist_ok=True)
        make = lambda *args: subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)
        make("-f", "lavfi", "-i", "color=c=red:s=64x36:d=1", str(folder / "take.mp4"))  # shorter than its shot: held
        song = self.root / "input" / "references" / "song.wav"
        song.parent.mkdir(parents=True, exist_ok=True)
        make("-f", "lavfi", "-i", "sine=frequency=440:duration=20", str(song))
        self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/s2a/still")[1])
        still = self.root / shots_of(self.store.get(pid))[1]["stills"][0]["file"]
        make("-f", "lavfi", "-i", "color=c=blue:s=64x36", "-frames:v", "1", str(still))  # the fake server's PNG is not decodable

        def give_take(p):
            shots_of(p)[0]["videos"].append({"file": f"output/{pid}/videos/take.mp4", "at": 1, "mode": "text"})
        self.store.mutate(pid, give_take)
        data = self.put_tree(self.store.get(pid), lambda videos: videos[0].update(music="input/references/song.wav", tempo=120))
        self.assertEqual((data["videos"][0]["music"], data["videos"][0]["tempo"]), ("input/references/song.wav", 120.0))
        bad = self.call("PUT", f"/api/projects/{pid}", {"videos": tree(data, lambda v: v[0].update(tempo=999))})
        self.assertEqual(bad[0], 400)

        done = self.wait_job(self.call("POST", f"/api/projects/{pid}/videos/{vid}/animatic")[1])
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(done["result"]["shots"], 3)  # a take, a still, and a slate for the empty shot
        movie = self.root / done["result"]["file"]
        probe = lambda entry: subprocess.run(["ffprobe", "-v", "error", "-show_entries", entry, "-of", "csv=p=0", str(movie)],
                                             capture_output=True, text=True).stdout.split()
        self.assertAlmostEqual(float(probe("format=duration")[0]), 12, delta=0.3)  # 3 shots of 4 s, music cut to fit
        self.assertEqual(sorted(probe("stream=codec_type")), ["audio", "video"])
        self.assertEqual(probe("stream=width,height")[0], "1280,720")
        self.assertEqual(list(movie.parent.glob(".animatic-*")), [])  # the working folder is cleaned up

    def test_character_sheet_becomes_the_first_cast_reference(self):
        project = self.new_project("Sheet", shots=1)
        pid = project["id"]
        done = self.wait_job(self.call("POST", f"/api/projects/{pid}/sheet")[1])
        self.assertEqual(done["state"], "done", done)
        refs = self.store.get(pid)["references"]
        self.assertEqual(refs[0], {"file": done["result"]["file"], "role": "sheet"})
        sent = self.bodies("/v1/images/generations")[-1]
        self.assertIn("Character reference sheet", sent["prompt"])
        self.assertIn("A woman, 25", sent["prompt"])
        self.assertIn("a red dress", sent["prompt"])
        again = self.wait_job(self.call("POST", f"/api/projects/{pid}/sheet")[1])  # a new sheet replaces the old one
        self.assertEqual([r["role"] for r in self.store.get(pid)["references"]], ["sheet"])
        self.assertEqual(self.store.get(pid)["references"][0]["file"], again["result"]["file"])

    def test_a_written_prompt_names_the_reference_pictures(self):
        project = self.new_project("Prompt refs", shots=1, mode="reference")
        pid = project["id"]
        self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/s1a/still")[1])  # becomes <Picture 1>
        done = self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/s1a/prompt", {"mode": "reference"})[1])
        self.assertEqual(done["state"], "done", done)
        user = self.bodies("/v1/chat/completions")[-1]["messages"][1]["content"]
        self.assertIn("Mode: reference", user)
        self.assertIn("<Picture 1> is this shot's own picture", user)

    def test_write_a_breakdown_of_scenes_and_shots(self):
        project = self.new_project("Writer")
        pid, video = project["id"], project["videos"][0]
        url = f"/api/projects/{pid}/write"
        code, job, _ = self.call("POST", url, {"video": video["id"], "idea": "a walk", "scenes": 2, "shots": 2})
        self.assertEqual(code, 202)
        done = self.wait_job(job)
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(done["result"], {"video": video["id"], "scene": None, "scenes": 2, "shots": 4})
        # The job wrote the shots into the project itself, so every window sees the same ids.
        saved = self.call("GET", f"/api/projects/{pid}")[1]
        self.assertEqual(saved["rev"], project["rev"] + 1)
        self.assertEqual(saved["story"]["outfit"], "a red dress")  # an outfit the user gave is kept
        scenes = saved["videos"][0]["scenes"]
        self.assertEqual([(c["heading"], c["setting"]) for c in scenes],
                         [("Grove", "cherry trees at dusk, warm backlight"), ("Bridge", "a stone bridge at golden hour")])
        camera = [[(s["prompt"], s["framing"], s["movement"]) for s in c["shots"]] for c in scenes]
        self.assertEqual(camera[0], [("She walks", "wide", "push-in"), ("She turns", "close-up", "static")])
        self.assertEqual(camera[1][1], ("Dutch angle. whip. She laughs", "", ""))  # nothing lost
        self.assertEqual(len({s["id"] for s in shots_of(saved)}), 4)
        request = self.bodies("/v1/chat/completions")[0]["messages"]
        self.assertIn("exactly 2 scene(s) with exactly 2 shot(s) each", request[0]["content"])
        self.assertIn("Character: A woman, 25", request[1]["content"])
        for shot in shots_of(saved):  # the new shots can be shot right away
            self.assertEqual(self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{shot['id']}/still")[1])["state"], "done")

        scene = scenes[1]
        done = self.wait_job(self.call("POST", url, {"video": video["id"], "scene": scene["id"], "idea": "a walk", "shots": 1})[1])
        self.assertEqual(done["result"], {"video": video["id"], "scene": scene["id"], "scenes": 1, "shots": 1})
        self.assertIn("Write only this scene: Bridge", self.bodies("/v1/chat/completions")[1]["messages"][1]["content"])
        after = self.call("GET", f"/api/projects/{pid}")[1]["videos"][0]["scenes"]
        self.assertEqual([len(c["shots"]) for c in after], [2, 1])  # only that scene changed
        self.assertEqual(after[0]["shots"][0]["id"], scenes[0]["shots"][0]["id"])
        self.assertEqual(len(after[0]["shots"][0]["stills"]), 1)

        for body in ({"video": video["id"], "idea": " "}, {"video": video["id"], "idea": "x", "scenes": 9},
                     {"video": video["id"], "idea": "x", "shots": 0}, {"video": video["id"], "idea": "x", "scenes": True}):
            self.assertEqual(self.call("POST", url, body)[0], 400, body)
        self.assertEqual(self.call("POST", url, {"video": "vnope", "idea": "x"})[0], 404)
        self.assertEqual(self.call("POST", url, {"video": video["id"], "scene": "cnope", "idea": "x"})[0], 404)

    def test_still_uses_the_reference_image_and_the_video_shape(self):
        _, ref, _ = self.call("POST", "/api/references", raw=PNG, headers={"X-Filename": "face.png"})
        project = self.new_project("Reference", shots=1)
        self.call("PUT", f"/api/projects/{project['id']}", {"references": [{"file": ref["path"], "role": "face"}]})
        self.put_tree(project, lambda videos: videos[0].update(ratio="9:16"))
        sid = shots_of(project)[0]["id"]
        done = self.wait_job(self.call("POST", f"/api/projects/{project['id']}/shots/{sid}/still")[1])
        self.assertEqual(done["state"], "done", done)
        self.assertIn("Main cut · shot 1.1", done["label"])
        body = self.bodies("/v1/images/generations")[0]
        self.assertTrue(body["extra_body"]["image"][0].startswith("data:image/png;base64,"))
        self.assertTrue(body["prompt"].startswith("Reference images: image 1 is the person's face"))
        self.assertEqual(body["ratio"], "9:16")
        saved = shots_of(self.call("GET", f"/api/projects/{project['id']}")[1])[0]
        self.assertEqual(saved["chosen"], 0)
        self.assertEqual(self.call("GET", "/media/" + saved["stills"][0]["file"])[1], PNG)

    def test_a_still_sends_at_most_three_references_the_free_limit(self):
        refs = [self.call("POST", "/api/references", raw=PNG, headers={"X-Filename": f"p{n}.png"})[1]["path"] for n in range(6)]
        project = self.new_project("Places", shots=1)
        url = f"/api/projects/{project['id']}"
        self.call("PUT", url, {"references": [{"file": refs[0], "role": "face"}, {"file": refs[1], "role": "outfit"},
                                              {"file": refs[2], "role": "style"}]})
        self.put_tree(project, lambda videos: videos[0]["scenes"][0].update(
            references=[{"file": r, "role": "place"} for r in refs[3:6]]))
        sid = shots_of(project)[0]["id"]
        done = self.wait_job(self.call("POST", f"{url}/shots/{sid}/still")[1])
        self.assertEqual(done["state"], "done", done)
        body = self.bodies("/v1/images/generations")[0]
        self.assertEqual(len(body["extra_body"]["image"]), 3)  # the 4th and later would cost money
        self.assertIn("image 3", body["prompt"])
        self.assertNotIn("image 4", body["prompt"])
        saved = self.call("GET", url)[1]
        scene = saved["videos"][0]["scenes"][0]
        chosen, left_out = shot_references(saved, scene, limit=3)
        self.assertEqual(([r["file"] for r in chosen], left_out), (refs[:3], 3))
        chosen, left_out = shot_references(saved, scene)  # a video still takes 5: the cast, then places
        self.assertEqual(([r["file"] for r in chosen], left_out), (refs[:5], 1))

    def test_video_from_a_still_and_from_text(self):
        project = self.new_project("Videos", shots=1)
        pid, sid = project["id"], shots_of(project)[0]["id"]
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "keyframe"})[0], 400)  # no still yet
        self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/still")[1])
        done = self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "keyframe"})[1])
        self.assertEqual(done["state"], "done", done)
        payload = self.bodies("/v1/videos")[0]
        self.assertEqual((payload["mode"], payload["size"], payload["seconds"]), ("keyframe", "720P", "5"))
        self.assertTrue(payload["first_frame"].startswith("data:image/png;base64,"))  # the local file, not a link
        self.assertNotIn("aspect_ratio", payload)
        done = self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "text"})[1])
        self.assertEqual(done["state"], "done", done)
        shot = shots_of(self.call("GET", f"/api/projects/{pid}")[1])[0]
        self.assertEqual([v["mode"] for v in shot["videos"]], ["start", "text"])  # "keyframe" is saved as "start"
        self.assertIsNone(shot["pending"])
        self.assertEqual(self.call("GET", "/media/" + shot["videos"][0]["file"])[1], MP4)

    def test_a_video_uses_the_shot_length_and_camera_move(self):
        project = self.new_project("Camera", shots=1, framing="wide", movement="orbit", seconds=8)
        self.put_tree(project, lambda videos: videos[0].update(ratio="21:9", seconds=4))
        pid, sid = project["id"], shots_of(project)[0]["id"]
        done = self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "text"})[1])
        self.assertEqual(done["state"], "done", done)
        payload = self.bodies("/v1/videos")[0]
        self.assertEqual((payload["seconds"], payload["aspect_ratio"]), ("8", "21:9"))
        self.assertIn("Wide shot. Camera: slow orbit around the subject.", payload["prompt"])
        self.assertEqual(shots_of(self.call("GET", f"/api/projects/{pid}")[1])[0]["videos"][0]["seconds"], 8)

    def test_several_references_reach_the_still_with_their_roles(self):
        refs = [self.call("POST", "/api/references", raw=PNG, headers={"X-Filename": f"r{n}.png"})[1]["path"] for n in range(2)]
        project = self.new_project("Many refs", shots=1)
        url = f"/api/projects/{project['id']}"
        saved = self.call("PUT", url, {"references": [{"file": refs[0], "role": "face"}, {"file": refs[1], "role": "outfit"}]})[1]
        self.assertEqual([r["role"] for r in saved["references"]], ["face", "outfit"])
        self.assertEqual(self.call("PUT", url, {"references": [{"file": refs[0], "role": "face"}] * 2})[0], 400)
        sid = shots_of(project)[0]["id"]
        done = self.wait_job(self.call("POST", f"{url}/shots/{sid}/still")[1])
        self.assertEqual(done["state"], "done", done)
        body = self.bodies("/v1/images/generations")[0]
        self.assertEqual(len(body["extra_body"]["image"]), 2)
        self.assertIn("image 2 is the outfit: wear exactly this design", body["prompt"])

    # ---- every video mode ------------------------------------------------------

    def upload(self, data, name):
        code, body, _ = self.call("POST", "/api/references", raw=data, headers={"X-Filename": name})
        self.assertEqual(code, 201, body)
        return body["path"]

    def video(self, pid, sid, mode):
        code, job, _ = self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": mode})
        self.assertEqual(code, 202, job)
        done = self.wait_job(job)
        self.assertEqual(done["state"], "done", done)
        return self.bodies("/v1/videos")[-1]

    def test_old_shots_get_the_new_fields(self):
        project = self.new_project("Old shot", shots=1)

        def strip(p):
            for field in ("start_frame", "end_frame", "seed", "mode"):
                shots_of(p)[0].pop(field, None)

        self.store.save(project["id"], strip(project) or project)
        shot = shots_of(self.store.get(project["id"]))[0]
        self.assertEqual((shot["start_frame"], shot["end_frame"], shot["seed"], shot["mode"]), (None, None, None, "start"))

    def stills_on(self, pid, sid, count):
        for _ in range(count):
            self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/still")[1])
        shot = next(s for s in shots_of(self.store.get(pid)) if s["id"] == sid)
        return [still["file"] for still in shot["stills"]]

    def test_old_end_index_becomes_end_frame(self):
        project = self.new_project("Old end", shots=2)
        pid = project["id"]
        f0, f1 = self.stills_on(pid, "s1a", 2)
        self.stills_on(pid, "s2a", 1)
        old = self.store.get(pid)
        first, second = shots_of(old)
        for shot, end in ((first, 1), (second, 7)):
            shot.pop("start_frame"), shot.pop("end_frame")
            shot["end"] = end
        self.store.save(pid, old)
        first, second = shots_of(self.call("GET", f"/api/projects/{pid}")[1])
        self.assertEqual((first["end_frame"], first["start_frame"]), (f1, None))
        self.assertIsNone(second["end_frame"])  # index 7 pointed at nothing
        self.assertNotIn("end", first)

    def test_saving_text_keeps_the_frames(self):
        project = self.new_project("Keep", shots=1)
        pid = project["id"]
        f0, f1 = self.stills_on(pid, "s1a", 2)
        stored = self.store.get(pid)
        shots_of(stored)[0].update(start_frame=f1, end_frame=f0)
        self.store.save(pid, stored)
        saved = self.put_tree(self.call("GET", f"/api/projects/{pid}")[1],
                              lambda videos: videos[0]["scenes"][0]["shots"][0].update(prompt="new words", start_frame=None))
        self.assertEqual((shots_of(saved)[0]["start_frame"], shots_of(saved)[0]["end_frame"]), (f1, f0))

    def test_seed_and_mode_are_editable(self):
        project = self.new_project("Seed", shots=1)
        saved = self.put_tree(project, lambda videos: videos[0]["scenes"][0]["shots"][0].update(seed=42, mode="end"))
        self.assertEqual((shots_of(saved)[0]["seed"], shots_of(saved)[0]["mode"]), (42, "end"))
        for bad in ({"seed": -1}, {"seed": "x"}, {"seed": True}, {"mode": "sideways"}):
            body = {"videos": tree(saved, lambda videos: videos[0]["scenes"][0]["shots"][0].update(bad))}
            self.assertEqual(self.call("PUT", f"/api/projects/{project['id']}", body)[0], 400, bad)
        cleared = self.put_tree(saved, lambda videos: videos[0]["scenes"][0]["shots"][0].update(seed=None))
        self.assertIsNone(shots_of(cleared)[0]["seed"])

    def test_sound_upload_and_references(self):
        sound = self.upload(MP3, "theme.mp3")
        self.assertTrue(sound.endswith(".mp3"))
        listed = {r["path"]: r["kind"] for r in self.call("GET", "/api/references")[1]["references"]}
        self.assertEqual(listed[sound], "sound")
        self.assertEqual(self.call("POST", "/api/references", raw=b"not audio", headers={"X-Filename": "a.mp3"})[0], 400)
        photos = [self.upload(PNG, f"p{n}.png") for n in range(6)]
        sounds = [self.upload(MP3, f"s{n}.mp3") for n in range(4)]
        url = f"/api/projects/{self.new_project('Sounds', shots=1)['id']}"
        for refs in ([{"file": sound, "role": "face"}], [{"file": photos[0], "role": "sound"}],
                     [{"file": p, "role": "place"} for p in photos], [{"file": s, "role": "sound"} for s in sounds]):
            self.assertEqual(self.call("PUT", url, {"references": refs})[0], 400, refs)
        both = [{"file": p, "role": "place"} for p in photos[:5]] + [{"file": s, "role": "sound"} for s in sounds[:3]]
        code, saved, _ = self.call("PUT", url, {"references": both})
        self.assertEqual((code, len(saved["references"])), (200, 8))
        scene = saved["videos"][0]["scenes"][0]
        self.assertEqual([r["role"] for r in shot_references(saved, scene, kind="sound")[0]], ["sound"] * 3)
        self.assertEqual(len(shot_references(saved, scene)[0]), 5)
        self.assertNotIn("sound", [r["role"] for r in shot_references(saved, scene)[0]])

    def test_a_still_never_sends_sounds(self):
        sound = self.upload(MP3, "hum.mp3")
        project = self.new_project("Quiet still", shots=1)
        self.call("PUT", f"/api/projects/{project['id']}", {"references": [{"file": sound, "role": "sound"}]})
        done = self.wait_job(self.call("POST", f"/api/projects/{project['id']}/shots/s1a/still")[1])
        self.assertEqual(done["state"], "done", done)
        self.assertNotIn("image", self.bodies("/v1/images/generations")[0]["extra_body"])

    def test_every_video_mode_sends_local_files(self):
        project = self.new_project("Modes", shots=1)
        pid, url = project["id"], f"/api/projects/{project['id']}/shots/s1a"
        self.put_tree(project, lambda videos: videos[0]["scenes"][0]["shots"][0].update(seed=7))
        for _ in range(2):
            self.wait_job(self.call("POST", f"{url}/still")[1])
        self.call("POST", f"{url}/choose", {"kind": "still", "index": 0})
        self.call("POST", f"{url}/choose", {"kind": "end_frame", "file": shots_of(self.store.get(pid))[0]["stills"][1]["file"]})
        start = self.video(pid, "s1a", "start")
        self.assertTrue(start["first_frame"].startswith("data:image/png;base64,"))
        self.assertNotIn("last_frame", start)
        end = self.video(pid, "s1a", "end")
        self.assertTrue(end["last_frame"].startswith("data:image/png;base64,"))
        self.assertNotIn("first_frame", end)
        both = self.video(pid, "s1a", "start_end")
        self.assertTrue(both["first_frame"].startswith("data:") and both["last_frame"].startswith("data:"))
        text_only = self.video(pid, "s1a", "text")
        for payload in (start, end, both, text_only):
            self.assertEqual(payload["seed"], 7)
        self.assertEqual([p["mode"] for p in (start, end, both, text_only)], ["keyframe", "keyframe", "keyframe", "text"])
        takes = shots_of(self.call("GET", f"/api/projects/{pid}")[1])[0]["videos"]
        self.assertEqual([(t["mode"], t["seed"]) for t in takes],
                         [("start", 7), ("end", 7), ("start_end", 7), ("text", 7)])

    def choose_frame(self, pid, sid, kind, file):
        return self.call("POST", f"/api/projects/{pid}/shots/{sid}/choose", {"kind": kind, "file": file})

    def sent(self, file):
        return data_uri(self.store.resolve_media(file))

    def test_frames_come_from_any_shot(self):
        pid = self.new_project("Borrow", shots=2)["id"]
        f_a, f_b = self.stills_on(pid, "s1a", 2)
        self.stills_on(pid, "s2a", 1)
        self.assertEqual(self.choose_frame(pid, "s2a", "start_frame", f_a)[0], 200)
        shot = shots_of(self.choose_frame(pid, "s2a", "end_frame", f_b)[1])[1]
        self.assertEqual((shot["start_frame"], shot["end_frame"]), (f_a, f_b))
        both = self.video(pid, "s2a", "start_end")
        self.assertEqual((both["first_frame"], both["last_frame"]), (self.sent(f_a), self.sent(f_b)))
        take = shots_of(self.store.get(pid))[1]["videos"][-1]
        self.assertEqual((take["start_frame"], take["end_frame"]), (f_a, f_b))

    def test_no_start_frame_means_the_chosen_still(self):
        pid = self.new_project("Own", shots=1)["id"]
        f0, f1 = self.stills_on(pid, "s1a", 2)
        self.call("POST", f"/api/projects/{pid}/shots/s1a/choose", {"kind": "still", "index": 0})
        self.assertEqual(self.video(pid, "s1a", "start")["first_frame"], self.sent(f0))
        take = shots_of(self.store.get(pid))[0]["videos"][-1]
        self.assertEqual((take["start_frame"], take["end_frame"]), (f0, None))

    def test_choose_frame_refuses_files_outside_the_project(self):
        other = self.new_project("Other", shots=1)["id"]
        theirs = self.stills_on(other, "s1a", 1)[0]
        pid = self.new_project("Mine", shots=1)["id"]
        mine = self.stills_on(pid, "s1a", 1)[0]
        for bad in ("../../agnes/config.py", theirs, mine.replace(".png", "-none.png"), 5, ""):
            self.assertEqual(self.choose_frame(pid, "s1a", "start_frame", bad)[0], 400, bad)
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/shots/s1a/choose", {"kind": "end", "index": 0})[0], 400)

    def test_clearing_a_frame(self):
        pid = self.new_project("Clear", shots=1)["id"]
        f0 = self.stills_on(pid, "s1a", 1)[0]
        self.choose_frame(pid, "s1a", "end_frame", f0)
        self.assertIsNone(shots_of(self.choose_frame(pid, "s1a", "end_frame", None)[1])[0]["end_frame"])

    def test_a_borrowed_frame_outlives_its_still_and_its_shot(self):
        project = self.new_project("Outlive", shots=2)
        pid = project["id"]
        f_a = self.stills_on(pid, "s1a", 1)[0]
        self.choose_frame(pid, "s2a", "end_frame", f_a)
        self.call("POST", f"/api/projects/{pid}/shots/s1a/remove", {"kind": "still", "index": 0})
        self.assertEqual(self.video(pid, "s2a", "end")["last_frame"], self.sent(f_a))
        current = self.call("GET", f"/api/projects/{pid}")[1]
        self.put_tree(current, lambda videos: videos[0]["scenes"][0]["shots"].pop(0))
        self.assertEqual(self.video(pid, "s2a", "end")["last_frame"], self.sent(f_a))

    def test_a_frame_whose_file_is_deleted_is_refused_before_queuing(self):
        pid = self.new_project("Gone", shots=2)["id"]
        f_a = self.stills_on(pid, "s1a", 1)[0]
        self.choose_frame(pid, "s2a", "end_frame", f_a)
        self.store.resolve_media(f_a).unlink()
        code, body, _ = self.call("POST", f"/api/projects/{pid}/shots/s2a/video", {"mode": "end"})
        self.assertEqual(code, 400)
        self.assertIn("end frame's file is gone", body["error"])

    def test_modes_refuse_missing_inputs(self):
        project = self.new_project("Missing", shots=1)
        pid, url = project["id"], f"/api/projects/{project['id']}/shots/s1a"
        for mode in ("start", "end", "start_end", "reference"):
            code, body, _ = self.call("POST", f"{url}/video", {"mode": mode})
            self.assertEqual(code, 400, mode)
            self.assertTrue(body.get("error"), body)
        self.wait_job(self.call("POST", f"{url}/still")[1])
        self.assertEqual(self.call("POST", f"{url}/video", {"mode": "end"})[0], 400)  # a still, but no end still
        self.assertEqual(self.call("POST", f"{url}/video", {"mode": "start_end"})[0], 400)
        self.assertEqual(self.call("POST", f"{url}/video", {"mode": "sideways"})[0], 400)

    def test_reference_video_uses_my_photos_and_sounds(self):
        face, sound = self.upload(PNG, "me.png"), self.upload(MP3, "song.mp3")
        project = self.new_project("Mine", shots=1)
        pid = project["id"]
        self.call("PUT", f"/api/projects/{pid}", {"references": [{"file": face, "role": "face"}, {"file": sound, "role": "sound"}]})
        alone = self.video(pid, "s1a", "reference")  # no still yet: my own photo is enough
        self.assertEqual((alone["mode"], len(alone["images"]), len(alone["audios"])), ("reference", 1, 1))
        self.assertIn("<Picture 1> is the person's face", alone["prompt"])
        self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/s1a/still")[1])
        payload = self.video(pid, "s1a", "reference")
        self.assertEqual(len(payload["images"]), 2)
        self.assertTrue(all(i.startswith("data:image/png;base64,") for i in payload["images"]))
        self.assertEqual(len(payload["audios"]), 1)
        self.assertTrue(payload["audios"][0].startswith("data:audio/mpeg;base64,"))
        self.assertNotIn("first_frame", payload)
        self.assertIn("<Picture 1> is this shot's own picture", payload["prompt"])
        self.assertIn("<Picture 2> is the person's face", payload["prompt"])
        self.assertIn("<Audio 1> is the sound", payload["prompt"])
        self.assertEqual(shots_of(self.call("GET", f"/api/projects/{pid}")[1])[0]["videos"][-1]["mode"], "reference")

    def test_pending_videos_resume_after_a_restart(self):
        project = self.new_project("Resume", shots=1)
        pid, sid = project["id"], shots_of(project)[0]["id"]

        def set_pending(p):
            shots_of(p)[0]["pending"] = {"video_id": "vid_1", "mode": "text", "seconds": 5, "since": 1}

        self.store.mutate(pid, set_pending)
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "text"})[0], 400)  # already waiting
        FakeAgnes.polls_left = 0
        self.assertGreaterEqual(self.studio.resume_pending(), 1)
        deadline = time.time() + 20
        while time.time() < deadline and shots_of(self.store.get(pid))[0]["pending"]:
            time.sleep(0.05)
        shot = shots_of(self.store.get(pid))[0]
        self.assertIsNone(shot["pending"])
        self.assertEqual(len(shot["videos"]), 1)

    def test_range_requests_for_video_seeking(self):
        project = self.new_project("Range", shots=1)
        pid, sid = project["id"], shots_of(project)[0]["id"]
        self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "text"})[1])
        media = "/media/" + shots_of(self.call("GET", f"/api/projects/{pid}")[1])[0]["videos"][0]["file"]
        code, body, response = self.call("GET", media, headers={"Range": "bytes=4-7"})
        self.assertEqual((code, body), (206, b"ftyp"))
        self.assertEqual(response.getheader("Content-Range"), f"bytes 4-7/{len(MP4)}")
        self.assertEqual(self.call("GET", media, headers={"Range": "bytes=99999-"})[0], 416)

    def test_choose_and_remove_stills(self):
        project = self.new_project("Stills", shots=1)
        pid, sid = project["id"], shots_of(project)[0]["id"]
        for _ in range(3):
            self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/still")[1])
            time.sleep(1.1)  # file names carry the time to the second
        shot = shots_of(self.call("GET", f"/api/projects/{pid}")[1])[0]
        self.assertEqual((len(shot["stills"]), shot["chosen"]), (3, 2))
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/shots/{sid}/choose", {"index": 7})[0], 400)
        self.call("POST", f"/api/projects/{pid}/shots/{sid}/choose", {"index": 0})
        shot = shots_of(self.call("POST", f"/api/projects/{pid}/shots/{sid}/remove", {"kind": "still", "index": 0})[1])[0]
        self.assertEqual((len(shot["stills"]), shot["chosen"]), (2, 1))
        self.assertTrue(any(i["path"] == shot["stills"][0]["file"] for i in self.call("GET", "/api/library")[1]["items"]))

    def test_takes_choose_what_goes_into_the_cut(self):
        project = self.new_project("Cut", shots=2)
        pid = project["id"]
        a, b = (s["id"] for s in shots_of(project))
        for sid in (a, a, b):
            self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "text"})[1])
            time.sleep(1.1)  # file names carry the time to the second
        url = f"/api/projects/{pid}/shots/{a}"
        self.assertEqual(self.call("POST", f"{url}/choose", {"kind": "video", "index": 2})[0], 400)
        self.assertEqual(self.call("POST", f"{url}/choose", {"kind": "audio", "index": 0})[0], 400)
        shot = shots_of(self.call("POST", f"{url}/choose", {"kind": "video", "index": 0})[1])[0]
        self.assertEqual(shot["take"], 0)
        first_take, second_take = (v["file"] for v in shot["videos"])
        b_take = shots_of(self.call("GET", f"/api/projects/{pid}")[1])[1]["videos"][0]["file"]

        joined = {}

        def fake_join(job, clips, folder, stem):
            joined.update(clips=[self.store.rel(c) for c in clips], stem=stem)
            target = folder / f"{stem}-x.mp4"
            folder.mkdir(exist_ok=True)
            target.write_bytes(MP4)
            return target

        vid = project["videos"][0]["id"]
        with mock.patch.object(studio_app.export, "join_clips", fake_join), \
                mock.patch.object(studio_app.export, "check_available", lambda: None):
            done = self.wait_job(self.call("POST", f"/api/projects/{pid}/videos/{vid}/export")[1])
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(joined, {"clips": [first_take, b_take], "stem": "main-cut"})
        self.assertTrue(done["result"]["file"].endswith("export/main-cut-x.mp4"))

        shot = shots_of(self.call("POST", f"{url}/remove", {"kind": "video", "index": 0})[1])[0]
        self.assertEqual((shot["take"], [v["file"] for v in shot["videos"]]), (None, [second_take]))  # back to "the newest"
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/videos/vnope/export")[0], 404)

    # ---- units ----------------------------------------------------------------

    def test_job_manager_refuses_duplicates_and_can_cancel(self):
        jobs = JobManager()
        jobs.start()
        started = threading.Event()

        def slow(job):
            started.set()
            job.sleep(30)

        first = jobs.submit("video", "video", "p", "s1", "slow", slow)
        started.wait(5)
        with self.assertRaises(Busy):
            jobs.submit("video", "video", "p", "s1", "again", slow)
        queued = jobs.submit("video", "video", "p", "s2", "waiting", slow)
        self.assertTrue(jobs.cancel(queued.id))
        self.assertEqual(queued.state, "cancelled")
        self.assertTrue(jobs.cancel(first.id))
        first.finished = None
        deadline = time.time() + 5
        while first.state == "running" and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(first.state, "cancelled")
        jobs.stop()

    def test_a_missing_api_key_is_reported_not_raised(self):
        def no_key():
            raise ConfigError("AGNES_API_KEY is missing")

        studio = Studio(self.store, key_provider=no_key)
        self.assertFalse(studio.status()["has_key"])
        self.assertEqual(studio.test_connection(), {"ok": False, "message": "AGNES_API_KEY is missing"})

    def test_parse_shots_handles_messy_replies(self):
        outfit, shots = parse_shots("**OUTFIT:** a blue coat.\n\n1. First\n- Second\n```\nThird\nFourth", 3)
        self.assertEqual(outfit, "a blue coat")
        self.assertEqual(shots, ["First", "Second", "Third"])
        self.assertEqual(parse_shots("", 3), ("", []))

    def test_parse_breakdown_handles_messy_replies(self):
        reply = ("Here is your film:\n**OUTFIT:** a blue coat.\n## Scene 1: Harbour | foggy dawn\n"
                 "1. **Shot 1:** Wide | Static | She waits\n- Close-up | She breathes\n```\n"
                 "**SCENE 2 - Market**\nShot 2. She walks | slowly | past stalls\n")
        outfit, scenes = parse_breakdown(reply)
        self.assertEqual(outfit, "a blue coat")
        self.assertEqual([(c["heading"], c["setting"]) for c in scenes], [("Harbour", "foggy dawn"), ("Market", "")])
        self.assertEqual(scenes[0]["shots"][0], {"framing": "Wide", "movement": "Static", "prompt": "She waits"})
        self.assertEqual(scenes[0]["shots"][1], {"framing": "Close-up", "movement": "", "prompt": "She breathes"})
        self.assertEqual(len(scenes[0]["shots"]), 2)  # the lead-in line is not a shot
        self.assertEqual(scenes[1]["shots"][0]["prompt"], "past stalls")
        outfit, scenes = parse_breakdown("She walks\nShe turns")  # no scenes at all
        self.assertEqual([s["prompt"] for s in scenes[0]["shots"]], ["She walks", "She turns"])
        self.assertEqual(parse_breakdown(""), ("", []))

    def test_camera_words_map_to_the_studio_vocabulary(self):
        cases = [("Extreme close-up", FRAMING_WORDS, "extreme-close"), ("MCU", FRAMING_WORDS, "medium-close"),
                 ("establishing shot", FRAMING_WORDS, "wide"), ("over the shoulder", FRAMING_WORDS, "over-shoulder"),
                 ("Dutch angle", FRAMING_WORDS, ""), ("Slow push-in", MOVEMENT_WORDS, "push-in"),
                 ("pan left across the room", MOVEMENT_WORDS, "pan-left"), ("follows her", MOVEMENT_WORDS, "tracking"),
                 ("whip", MOVEMENT_WORDS, ""), ("", MOVEMENT_WORDS, "")]
        for words, table, key in cases:
            self.assertEqual(camera_key(words, table), key, words)

    def test_compose_prompt(self):
        project = {"story": {"character": "A man.", "style": "Film", "outfit": "grey suit."}}
        scene = {"setting": "", "outfit": ""}
        self.assertEqual(compose_prompt(project, scene, {"prompt": "He runs", "framing": "", "movement": "orbit"}),
                         "A man. He runs. Film. Outfit, exactly the same design in every shot: grey suit.")
        empty = {"story": {"character": "", "style": "", "outfit": ""}}
        self.assertEqual(compose_prompt(empty, scene, {"prompt": "", "framing": "", "movement": ""}, motion=True), "")

    def test_concat_line_escapes_quotes(self):
        self.assertEqual(concat_line(Path("C:/a b/it's.mp4")), "file 'C:/a b/it'\\''s.mp4'")


if __name__ == "__main__":
    unittest.main()
