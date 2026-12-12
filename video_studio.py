"""Start Video Studio, a local web app for making videos with the free Agnes models.

    python video_studio.py            opens http://127.0.0.1:8765 in your browser
    python video_studio.py --port 9000 --no-browser
"""

import argparse
import sys
import webbrowser

from studio.app import Studio
from studio.server import make_server
from studio.store import Store


def main():
    parser = argparse.ArgumentParser(description="Video Studio for the free Agnes models.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser")
    args = parser.parse_args()

    studio = Studio(Store())
    try:
        server = make_server(studio, args.port)
    except OSError as error:
        sys.exit(f"Could not start: {error}")
    studio.start()
    resumed = studio.resume_pending()

    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Video Studio is running at {url}")
    if resumed:
        print(f"Picking up {resumed} video(s) Agnes was still making.")
    print("Keep this window open while you work. Press Ctrl+C to stop.")
    if not args.no_browser:
        webbrowser.open(url)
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
