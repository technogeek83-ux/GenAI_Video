r"""Offline tests for Video Studio, using a fake Agnes server and a temporary project folder.

Nothing is sent to Agnes, nothing is billed, and your real projects are untouched:

    python test\test_studio.py -v
"""

import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agnes import ConfigError, parse_shot_reply as parse_shots
from studio.app import Studio
from studio.errors import Busy
from studio.export import concat_line
from studio.jobs import JobManager
from studio.server import make_server
from studio.store import Store, compose_prompt

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360f8cfc00000030101009f4d6bd10000000049454e44ae426082"
)
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 3000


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
            text = "OUTFIT: A knee-length red cotton dress with short sleeves\nShe walks\nShe turns\nShe smiles"
            self.reply(200, {"choices": [{"message": {"content": text}}]})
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

    def new_project(self, title="Test film", shots=2):
        _, project, _ = self.call("POST", "/api/projects", {"title": title})
        ids = [f"s{n}a" for n in range(1, shots + 1)]
        _, project, _ = self.call("PUT", f"/api/projects/{project['id']}", {
            "story": {"character": "A woman, 25", "outfit": "a red dress"},
            "shots": [{"id": i, "prompt": f"Shot {i}"} for i in ids]})
        return project

    def wait_job(self, job):
        deadline = time.time() + 20
        while time.time() < deadline:
            _, data, _ = self.call("GET", "/api/jobs")
            current = next(j for j in data["jobs"] if j["id"] == job["id"])
            if current["state"] not in ("queued", "running"):
                return current
            time.sleep(0.03)
        self.fail("job did not finish")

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

    def test_reference_upload_checks_the_file(self):
        self.assertEqual(self.call("POST", "/api/references", raw=b"not an image", headers={"X-Filename": "a.png"})[0], 400)
        code, data, _ = self.call("POST", "/api/references", raw=PNG, headers={"X-Filename": "My Face!.png"})
        self.assertEqual(code, 201)
        self.assertTrue(data["path"].startswith("input/references/ref-"))

    # ---- projects -------------------------------------------------------------

    def test_validation_of_edits(self):
        project = self.new_project("Validation")
        url = f"/api/projects/{project['id']}"
        self.assertEqual(self.call("PUT", url, {"settings": {"ratio": "5:4"}})[0], 400)
        self.assertEqual(self.call("PUT", url, {"settings": {"seconds": 99}})[0], 400)
        self.assertEqual(self.call("PUT", url, {"settings": {"image_model": "agnes-image-9"}})[0], 400)
        self.assertEqual(self.call("PUT", url, {"shots": [{"id": "../x", "prompt": ""}]})[0], 400)
        self.assertEqual(self.call("PUT", url, {"shots": [{"id": "s1", "prompt": ""}, {"id": "s1", "prompt": ""}]})[0], 400)
        self.assertEqual(self.call("PUT", url, {"references": [{"file": "../../secret.txt", "role": "face"}]})[0], 400)
        self.assertEqual(self.call("PUT", url, {"references": [{"file": "x", "role": "boss"}]})[0], 400)
        self.assertEqual(self.call("PUT", url, {"references": ["x"] * 6})[0], 400)
        self.assertEqual(self.call("GET", "/api/projects/nope")[0], 404)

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
        sid = project["shots"][0]["id"]
        self.wait_job(self.call("POST", f"/api/projects/{project['id']}/shots/{sid}/still")[1])
        _, after, _ = self.call("PUT", f"/api/projects/{project['id']}", {
            "shots": [{"id": sid, "prompt": "changed", "stills": [], "videos": [{"file": "x"}], "pending": {"video_id": "x"}}]})
        self.assertEqual(after["shots"][0]["prompt"], "changed")
        self.assertEqual(len(after["shots"][0]["stills"]), 1)
        self.assertEqual(after["shots"][0]["videos"], [])
        self.assertIsNone(after["shots"][0]["pending"])

    def test_full_prompt_puts_the_outfit_in_every_shot(self):
        project = self.new_project("Prompts")
        prompts = [s["full_prompt"] for s in project["shots"]]
        self.assertTrue(all("A woman, 25." in p and "a red dress" in p for p in prompts))
        self.assertIn("Shot s1a", prompts[0])

    # ---- jobs that call Agnes -------------------------------------------------

    def test_write_shots(self):
        project = self.new_project("Writer")
        code, job, _ = self.call("POST", f"/api/projects/{project['id']}/write",
                                 {"idea": "a walk", "character": "A woman", "outfit": "", "count": 3})
        self.assertEqual(code, 202)
        done = self.wait_job(job)
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(done["result"]["shots"], ["She walks", "She turns", "She smiles"])
        self.assertIn("red cotton dress", done["result"]["outfit"])
        self.assertEqual(self.call("POST", f"/api/projects/{project['id']}/write", {"idea": " ", "count": 3})[0], 400)

    def test_still_uses_the_reference_image(self):
        _, ref, _ = self.call("POST", "/api/references", raw=PNG, headers={"X-Filename": "face.png"})
        project = self.new_project("Reference", shots=1)
        self.call("PUT", f"/api/projects/{project['id']}", {"references": [{"file": ref["path"], "role": "face"}],
                                                            "settings": {"ratio": "9:16"}})
        sid = project["shots"][0]["id"]
        done = self.wait_job(self.call("POST", f"/api/projects/{project['id']}/shots/{sid}/still")[1])
        self.assertEqual(done["state"], "done", done)
        body = [b for m, p, b in FakeAgnes.seen if p == "/v1/images/generations"][0]
        self.assertTrue(body["extra_body"]["image"][0].startswith("data:image/png;base64,"))
        self.assertTrue(body["prompt"].startswith("Reference images: image 1 is the person's face"))
        self.assertEqual(body["ratio"], "9:16")
        saved = self.call("GET", f"/api/projects/{project['id']}")[1]["shots"][0]
        self.assertEqual(saved["chosen"], 0)
        self.assertEqual(self.call("GET", "/media/" + saved["stills"][0]["file"])[1], PNG)

    def test_video_from_a_still_and_from_text(self):
        project = self.new_project("Videos", shots=1)
        pid, sid = project["id"], project["shots"][0]["id"]
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "keyframe"})[0], 400)  # no still yet
        self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/still")[1])
        done = self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "keyframe"})[1])
        self.assertEqual(done["state"], "done", done)
        payload = [b for m, p, b in FakeAgnes.seen if p == "/v1/videos"][0]
        self.assertEqual((payload["mode"], payload["size"], payload["seconds"]), ("keyframe", "720P", "5"))
        self.assertIn("/files/still.png", payload["first_frame"])
        self.assertNotIn("aspect_ratio", payload)
        done = self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "text"})[1])
        self.assertEqual(done["state"], "done", done)
        shot = self.call("GET", f"/api/projects/{pid}")[1]["shots"][0]
        self.assertEqual([v["mode"] for v in shot["videos"]], ["keyframe", "text"])
        self.assertIsNone(shot["pending"])
        self.assertEqual(self.call("GET", "/media/" + shot["videos"][0]["file"])[1], MP4)

    def test_several_references_reach_the_still_with_their_roles(self):
        refs = [self.call("POST", "/api/references", raw=PNG, headers={"X-Filename": f"r{n}.png"})[1]["path"] for n in range(2)]
        project = self.new_project("Many refs", shots=1)
        url = f"/api/projects/{project['id']}"
        saved = self.call("PUT", url, {"references": [{"file": refs[0], "role": "face"}, {"file": refs[1], "role": "outfit"}]})[1]
        self.assertEqual([r["role"] for r in saved["references"]], ["face", "outfit"])
        self.assertEqual(self.call("PUT", url, {"references": [{"file": refs[0], "role": "face"}] * 2})[0], 400)
        sid = project["shots"][0]["id"]
        done = self.wait_job(self.call("POST", f"{url}/shots/{sid}/still")[1])
        self.assertEqual(done["state"], "done", done)
        body = [b for m, p, b in FakeAgnes.seen if p == "/v1/images/generations"][0]
        self.assertEqual(len(body["extra_body"]["image"]), 2)
        self.assertIn("image 2 is the outfit: wear exactly this design", body["prompt"])

    def test_an_old_project_with_one_reference_still_opens(self):
        project = self.new_project("Old", shots=1)
        path = self.root / "output" / project["id"] / "project.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.pop("references", None)
        data["reference"] = "input/references/old.png"
        path.write_text(json.dumps(data), encoding="utf-8")
        opened = self.call("GET", f"/api/projects/{project['id']}")[1]
        self.assertEqual(opened["references"], [{"file": "input/references/old.png", "role": "face"}])
        self.assertNotIn("reference", opened)

    def test_video_from_references_uses_generated_stills_only(self):
        uploaded = self.call("POST", "/api/references", raw=PNG, headers={"X-Filename": "mine.png"})[1]["path"]
        project = self.new_project("Video refs", shots=2)
        pid, a, b = project["id"], project["shots"][0]["id"], project["shots"][1]["id"]
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/shots/{a}/video", {"mode": "reference"})[0], 400)  # nothing to show Agnes
        for sid in (a, b):
            self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/still")[1])
        made = self.call("GET", f"/api/projects/{pid}")[1]
        outfit_still = made["shots"][1]["stills"][0]["file"]
        self.call("PUT", f"/api/projects/{pid}", {"references": [
            {"file": uploaded, "role": "face"}, {"file": outfit_still, "role": "outfit"}]})
        done = self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{a}/video", {"mode": "reference"})[1])
        self.assertEqual(done["state"], "done", done)
        payload = [x for m, p, x in FakeAgnes.seen if p == "/v1/videos"][0]
        self.assertEqual(payload["mode"], "reference")
        self.assertEqual(payload["images"], [made["shots"][0]["stills"][0]["url"], made["shots"][1]["stills"][0]["url"]])
        self.assertNotIn("first_frame", payload)
        self.assertIn("<Picture 2> is the outfit", payload["prompt"])
        self.assertIn("<Picture 1> is this shot's own picture", payload["prompt"])
        self.assertEqual(self.call("GET", f"/api/projects/{pid}")[1]["shots"][0]["videos"][0]["mode"], "reference")

    def test_pending_videos_resume_after_a_restart(self):
        project = self.new_project("Resume", shots=1)
        pid, sid = project["id"], project["shots"][0]["id"]

        def set_pending(p):
            p["shots"][0]["pending"] = {"video_id": "vid_1", "mode": "text", "seconds": 5, "since": 1}

        self.store.mutate(pid, set_pending)
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "text"})[0], 400)  # already waiting
        FakeAgnes.polls_left = 0
        self.assertGreaterEqual(self.studio.resume_pending(), 1)
        deadline = time.time() + 20
        while time.time() < deadline and self.store.get(pid)["shots"][0]["pending"]:
            time.sleep(0.05)
        shot = self.store.get(pid)["shots"][0]
        self.assertIsNone(shot["pending"])
        self.assertEqual(len(shot["videos"]), 1)

    def test_range_requests_for_video_seeking(self):
        project = self.new_project("Range", shots=1)
        pid, sid = project["id"], project["shots"][0]["id"]
        self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/video", {"mode": "text"})[1])
        media = "/media/" + self.call("GET", f"/api/projects/{pid}")[1]["shots"][0]["videos"][0]["file"]
        code, body, response = self.call("GET", media, headers={"Range": "bytes=4-7"})
        self.assertEqual((code, body), (206, b"ftyp"))
        self.assertEqual(response.getheader("Content-Range"), f"bytes 4-7/{len(MP4)}")
        self.assertEqual(self.call("GET", media, headers={"Range": "bytes=99999-"})[0], 416)

    def test_choose_and_remove_stills(self):
        project = self.new_project("Stills", shots=1)
        pid, sid = project["id"], project["shots"][0]["id"]
        for _ in range(3):
            self.wait_job(self.call("POST", f"/api/projects/{pid}/shots/{sid}/still")[1])
            time.sleep(1.1)  # file names carry the time to the second
        shot = self.call("GET", f"/api/projects/{pid}")[1]["shots"][0]
        self.assertEqual((len(shot["stills"]), shot["chosen"]), (3, 2))
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/shots/{sid}/choose", {"index": 7})[0], 400)
        self.call("POST", f"/api/projects/{pid}/shots/{sid}/choose", {"index": 0})
        shot = self.call("POST", f"/api/projects/{pid}/shots/{sid}/remove", {"kind": "still", "index": 0})[1]["shots"][0]
        self.assertEqual((len(shot["stills"]), shot["chosen"]), (2, 1))
        self.assertTrue(any(i["path"] == shot["stills"][0]["file"] for i in self.call("GET", "/api/library")[1]["items"]))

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

    def test_compose_prompt(self):
        project = {"story": {"character": "A man.", "style": "Film", "outfit": "grey suit."}}
        self.assertEqual(compose_prompt(project, {"prompt": "He runs"}),
                         "A man. He runs. Film. Outfit, exactly the same design in every shot: grey suit.")
        self.assertEqual(compose_prompt({"story": {"character": "", "style": "", "outfit": ""}}, {"prompt": ""}), "")

    def test_concat_line_escapes_quotes(self):
        self.assertEqual(concat_line(Path("C:/a b/it's.mp4")), "file 'C:/a b/it'\\''s.mp4'")


if __name__ == "__main__":
    unittest.main()
