"""Send one small request to Agnes AI to confirm the API key works.

Reads AGNES_API_KEY the same way the studio does: .env in this project, then the folder above.
Uses only the Python standard library.
"""

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # the project folder, for the agnes package

from agnes import MODEL, URL, ConfigError, load_api_key


def main():
    body = {
        "model": MODEL,
        "messages": [{"role": "user", "content": "Reply with the single word: OK"}],
        "max_tokens": 1024,
    }
    try:
        key = load_api_key()
    except ConfigError as e:
        sys.exit(f"FAIL: {e}")
    request = urllib.request.Request(
        URL,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "agnes-connection-test/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.load(response)
        reply = data["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        sys.exit(f"FAIL: HTTP {e.code}: {e.read().decode(errors='replace')[:500]}")
    except urllib.error.URLError as e:
        sys.exit(f"FAIL: could not reach {URL}: {e.reason}")
    except (ValueError, KeyError, IndexError, TypeError, TimeoutError) as e:
        sys.exit(f"FAIL: unexpected response: {e!r}")
    print(f"OK: {MODEL} replied: {reply!r}")


if __name__ == "__main__":
    main()
