"""The studio's local web server: a JSON API plus the files in studio/web/.

It only listens on 127.0.0.1 and rejects requests that did not come from the
studio's own pages, so other websites open in your browser can't drive it.
"""

import json
import mimetypes
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .errors import Busy, Invalid, NotFound, Stale

WEB = Path(__file__).resolve().parent / "web"
MAX_JSON = 1024 * 1024
MAX_BODY = 11 * 1024 * 1024  # an uploaded image, plus headroom

CSP = ("default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'self'; "
       "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")

mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("audio/mp4", ".m4a")  # reference sounds play in the studio
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("application/manifest+json", ".webmanifest")  # makes the studio installable as an app

ID = r"([a-z0-9-]{1,60})"
SHOT = r"(s[0-9a-z]{1,12})"
VIDEO = r"(v[0-9a-z]{1,12})"


class Handler(BaseHTTPRequestHandler):
    server_version = "VideoStudio"
    protocol_version = "HTTP/1.1"

    @property
    def studio(self):
        return self.server.studio

    def log_message(self, *args):
        pass

    # ---- replies --------------------------------------------------------------

    def send_bytes(self, code, data, content_type, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_security_headers()
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)

    def send_json(self, code, payload):
        self.send_bytes(code, json.dumps(payload).encode(), "application/json", {"Cache-Control": "no-store"})

    def fail(self, code, message):
        self.send_json(code, {"error": message})

    # ---- request handling -----------------------------------------------------

    def allowed(self):
        """Only requests addressed to the studio itself, from the studio's own pages."""
        host = self.headers.get("Host", "")
        if host not in self.server.allowed_hosts:
            return False
        if self.command in ("POST", "PUT", "DELETE"):
            if self.headers.get("X-Studio") != "1":
                return False
            origin = self.headers.get("Origin")
            if origin and origin not in {f"http://{h}" for h in self.server.allowed_hosts}:
                return False
        return True

    def read_body(self, limit):
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise Invalid("that request is too large")
        return self.rfile.read(length)

    def read_json(self):
        raw = self.read_body(MAX_JSON)
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            raise Invalid("the request is not valid JSON") from None

    def dispatch(self):
        try:
            if not self.allowed():
                return self.fail(403, "Forbidden")
            url = urlparse(self.path)
            path = unquote(url.path)
            if self.command in ("GET", "HEAD") and not path.startswith("/api/"):
                return self.serve_file(path)
            for method, pattern, handler in ROUTES:
                match = re.fullmatch(pattern, path)
                if match and method == self.command:
                    return handler(self, *match.groups(), query=parse_qs(url.query))
            self.fail(404, "Not found")
        except NotFound as error:
            self.fail(404, str(error))
        except Invalid as error:
            self.fail(400, str(error))
        except Busy as error:
            self.fail(409, str(error))
        except Stale as error:
            self.send_json(409, {"error": str(error), "stale": True})
        except ConnectionError:  # the browser hung up (a cancelled video seek, a reload): nothing to tell it
            self.close_connection = True
        except Exception as error:  # keep the server alive, tell the browser
            self.fail(500, f"Unexpected error: {error!r}")

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = dispatch

    # ---- files ----------------------------------------------------------------

    def serve_file(self, path):
        if path.startswith("/media/"):
            target = self.studio.store.resolve_media(path[len("/media/"):])
            cache = "private, max-age=86400"  # files are never rewritten under the same name
        else:
            name = "index.html" if path == "/" else path.lstrip("/")
            target = (WEB / name).resolve()
            folder = WEB.resolve() / "js" if name.startswith("js/") else WEB.resolve()  # web/ and web/js/ only
            if "/" in name.removeprefix("js/") or not target.is_file() or target.parent != folder:
                return self.fail(404, "Not found")
            cache = "no-cache"
        size = target.stat().st_size
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type += "; charset=utf-8"
        start, end, code = 0, size - 1, 200
        range_header = self.headers.get("Range")
        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
            if match and (match.group(1) or match.group(2)):
                if match.group(1):
                    start = int(match.group(1))
                    end = int(match.group(2)) if match.group(2) else size - 1
                else:  # the last N bytes
                    start = max(0, size - int(match.group(2)))
                end = min(end, size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                code = 206
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", cache)
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_security_headers()
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(target, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(64 * 1024, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


# ---- API routes -----------------------------------------------------------------


def status(h, query):
    h.send_json(200, h.studio.status())


def test_connection(h, query):
    h.read_body(MAX_JSON)
    h.send_json(200, h.studio.test_connection())


def list_projects(h, query):
    h.send_json(200, {"projects": h.studio.store.list_projects()})


def create_project(h, query):
    body = h.read_json()
    project = h.studio.store.create(body.get("title", ""), body.get("ratio", "16:9"))
    h.send_json(201, h.studio.view(project))


def get_project(h, pid, query):
    h.send_json(200, h.studio.view(h.studio.store.get(pid)))


def update_project(h, pid, query):
    h.send_json(200, h.studio.view(h.studio.store.update_editable(pid, h.read_json())))


def delete_project(h, pid, query):
    h.read_body(MAX_JSON)
    h.studio.store.trash(pid)
    h.send_json(200, {"ok": True})


def write_shots(h, pid, query):
    body = h.read_json()
    job = h.studio.start_write(pid, body.get("video"), body.get("scene"), body.get("idea"),
                               body.get("scenes", 1), body.get("shots", 4))
    h.send_json(202, job.public())


def make_still(h, pid, sid, query):
    h.read_body(MAX_JSON)
    h.send_json(202, h.studio.start_still(pid, sid).public())


def make_video(h, pid, sid, query):
    h.send_json(202, h.studio.start_video(pid, sid, h.read_json().get("mode", "keyframe")).public())


def chain(h, pid, sid, query):
    h.read_body(MAX_JSON)
    h.send_json(202, h.studio.start_chain(pid, sid).public())


def character_sheet(h, pid, query):
    h.read_body(MAX_JSON)
    h.send_json(202, h.studio.start_sheet(pid).public())


def animatic(h, pid, vid, query):
    h.read_body(MAX_JSON)
    h.send_json(202, h.studio.start_animatic(pid, vid).public())


def approve(h, pid, sid, query):
    body = h.read_json()
    h.send_json(200, h.studio.approve(pid, sid, body.get("what"), body.get("value", True) is not False))


def remake(h, pid, sid, query):
    body = h.read_json()
    h.send_json(202, h.studio.start_remake(pid, sid, body.get("index"), bool(body.get("new_seed"))).public())


def write_prompt(h, pid, sid, query):
    h.send_json(202, h.studio.start_prompt(pid, sid, h.read_json().get("mode", "start")).public())


def choose(h, pid, sid, query):
    body = h.read_json()
    h.send_json(200, h.studio.choose(pid, sid, body.get("kind", "still"), body.get("index"), body.get("file")))


def remove_media(h, pid, sid, query):
    body = h.read_json()
    h.send_json(200, h.studio.remove_media(pid, sid, body.get("kind"), body.get("index")))


def export_movie(h, pid, vid, query):
    h.read_body(MAX_JSON)
    h.send_json(202, h.studio.start_export(pid, vid).public())


def open_folder(h, pid, query):
    h.read_body(MAX_JSON)
    h.send_json(200, {"ok": True, "path": h.studio.open_folder(pid)})


def list_jobs(h, query):
    h.send_json(200, {"jobs": h.studio.jobs.listing()})


def cancel_job(h, jid, query):
    h.read_body(MAX_JSON)
    if not h.studio.jobs.cancel(jid):
        raise NotFound("that job is not running")
    h.send_json(200, {"ok": True})


def library(h, query):
    h.send_json(200, {"items": h.studio.store.library()})


def list_references(h, query):
    h.send_json(200, {"references": h.studio.store.references()})


def upload_reference(h, query):
    data = h.read_body(MAX_BODY)
    name = unquote(h.headers.get("X-Filename", "image"))
    h.send_json(201, {"path": h.studio.store.save_reference(name, data)})


ROUTES = [
    ("GET", r"/api/status", status),
    ("POST", r"/api/test", test_connection),
    ("GET", r"/api/projects", list_projects),
    ("POST", r"/api/projects", create_project),
    ("GET", rf"/api/projects/{ID}", get_project),
    ("PUT", rf"/api/projects/{ID}", update_project),
    ("DELETE", rf"/api/projects/{ID}", delete_project),
    ("POST", rf"/api/projects/{ID}/write", write_shots),
    ("POST", rf"/api/projects/{ID}/shots/{SHOT}/still", make_still),
    ("POST", rf"/api/projects/{ID}/shots/{SHOT}/video", make_video),
    ("POST", rf"/api/projects/{ID}/shots/{SHOT}/prompt", write_prompt),
    ("POST", rf"/api/projects/{ID}/shots/{SHOT}/remake", remake),
    ("POST", rf"/api/projects/{ID}/shots/{SHOT}/approve", approve),
    ("POST", rf"/api/projects/{ID}/shots/{SHOT}/chain", chain),
    ("POST", rf"/api/projects/{ID}/sheet", character_sheet),
    ("POST", rf"/api/projects/{ID}/shots/{SHOT}/choose", choose),
    ("POST", rf"/api/projects/{ID}/shots/{SHOT}/remove", remove_media),
    ("POST", rf"/api/projects/{ID}/videos/{VIDEO}/export", export_movie),
    ("POST", rf"/api/projects/{ID}/videos/{VIDEO}/animatic", animatic),
    ("POST", rf"/api/projects/{ID}/open-folder", open_folder),
    ("GET", r"/api/jobs", list_jobs),
    ("POST", r"/api/jobs/([0-9a-f]{10})/cancel", cancel_job),
    ("GET", r"/api/library", library),
    ("GET", r"/api/references", list_references),
    ("POST", r"/api/references", upload_reference),
]


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        """Stay quiet when the browser drops a connection; print anything else."""
        import sys
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)


def make_server(studio, port=8765, tries=10):
    """Bind to the first free port from `port`. Returns the server."""
    for candidate in range(port, port + tries):
        try:
            server = Server(("127.0.0.1", candidate), Handler)
        except OSError:
            continue
        server.daemon_threads = True
        server.studio = studio
        bound = server.server_port  # differs from candidate only when candidate is 0
        server.allowed_hosts = {f"127.0.0.1:{bound}", f"localhost:{bound}"}
        return server
    raise OSError(f"no free port between {port} and {port + tries - 1}")
