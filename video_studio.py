"""Start Video Studio, a local web app for making videos with the free Agnes models.

    python video_studio.py               opens the studio in its own app window
    python video_studio.py --tab         opens it in a normal browser tab instead
    python video_studio.py --port 9000 --no-browser

The app window is Microsoft Edge in app mode: no tabs or address bar, its own
taskbar icon. If the studio is already running, this just opens another window onto it.
"""

import argparse
import getpass
import http.client
import json
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from agnes import ConfigError, load_api_key, save_api_key
from studio.app import Studio
from studio.server import make_server
from studio.store import Store

ALREADY_RUNNING = 3  # exit code start_studio.bat uses to close its window straight away


def find_edge():
    """Path to Microsoft Edge, which comes with Windows and can open a page as an app window."""
    found = shutil.which("msedge")
    if found:
        return found
    for base in filter(None, (os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"))):
        path = Path(base) / r"Microsoft\Edge\Application\msedge.exe"
        if path.is_file():
            return str(path)
    return None


def open_window(url, tab=False):
    """Open the studio as an Edge app window, or with tab=True in the default browser."""
    browser = None if tab else find_edge()
    if browser:
        try:
            subprocess.Popen([browser, f"--app={url}", "--window-size=1440,920"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    webbrowser.open(url)


def running_studio(port):
    """True if a Video Studio already answers on this port."""
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
        conn.request("GET", "/api/status", headers={"Host": f"127.0.0.1:{port}"})
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response.getheader("Server", "").startswith("VideoStudio") and "has_key" in json.loads(body)
    except (OSError, ValueError):
        return False


def ask_for_key():
    """First start after cloning: ask for the Agnes API key once and save it in the project's .env."""
    try:
        load_api_key()
        return
    except ConfigError:
        pass
    if not sys.stdin or not sys.stdin.isatty():
        return  # not started from a console; the studio's Settings page explains what to do
    print("No Agnes API key yet. Get one at https://apihub.agnes-ai.com, then paste it here.")
    print("(Typing is hidden. Press Enter to skip; the studio still opens, but can't make anything.)")
    while True:
        key = getpass.getpass("Agnes API key: ").strip()
        if not key:
            print("Skipped. Paste it next time, or put AGNES_API_KEY=... in the .env file in this folder.")
            return
        try:
            print(f"Saved in {save_api_key(key)} (git never uploads this file).")
            return
        except ConfigError as error:
            print(f"{error}. Please try again.")


def main():
    parser = argparse.ArgumentParser(description="Video Studio for the free Agnes models.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--tab", action="store_true", help="open in a normal browser tab, not an app window")
    parser.add_argument("--no-browser", action="store_true", help="don't open a window")
    args = parser.parse_args()

    if running_studio(args.port):  # one studio at a time: two would run the same jobs twice
        url = f"http://127.0.0.1:{args.port}/"
        print(f"Video Studio is already running at {url}")
        if not args.no_browser:
            open_window(url, args.tab)
            print("Opened another window onto it.")
        sys.exit(ALREADY_RUNNING)

    ask_for_key()
    if not shutil.which("ffmpeg"):
        print("ffmpeg was not found, so 'Export cut' is off. start_studio.bat installs it (winget install Gyan.FFmpeg).")
    studio = Studio(Store())
    try:
        server = make_server(studio, args.port)
    except OSError as error:
        sys.exit(f"Could not start: {error}")
    studio.start()
    resumed = studio.resume_pending()

    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Video Studio is running at {url}")
    if server.server_port != args.port:
        print(f"Port {args.port} was busy. An installed Video Studio app looks for {args.port}, so use this window.")
    if resumed:
        print(f"Picking up {resumed} video(s) Agnes was still making.")
    print("Keep this window open while you work. Press Ctrl+C to stop.")
    if not args.no_browser:
        open_window(url, args.tab)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping. Videos Agnes already accepted are remembered and resume next time.")
    finally:
        studio.stop()
        server.server_close()


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    main()
