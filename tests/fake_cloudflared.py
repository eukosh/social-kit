"""A stand-in for `cloudflared tunnel`: never opens a real tunnel or touches the network beyond 127.0.0.1.

FAKE_CLOUDFLARED_MODE: `ok` registers and serves the hostname on --metrics; `exit` fails at once;
`silent` never registers. FAKE_CLOUDFLARED_RECORD names a JSON file that gets its argv, pid, the pid
of a child it starts in its process group, and the config file's contents.
"""

import http.server
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HOSTNAME = "fake-words.trycloudflare.com"


def main() -> None:
    argv = sys.argv[1:]
    mode = os.environ.get("FAKE_CLOUDFLARED_MODE", "ok")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    config = argv[argv.index("--config") + 1]
    record = {"argv": argv, "pid": os.getpid(), "child": child.pid, "config": Path(config).read_text()}
    Path(os.environ["FAKE_CLOUDFLARED_RECORD"]).write_text(json.dumps(record))
    if mode == "exit":
        print("ERR failed to request quick Tunnel: 429 Too Many Requests", file=sys.stderr, flush=True)
        child.kill()
        sys.exit(1)
    print("INF Requesting new quick Tunnel on trycloudflare.com...", file=sys.stderr, flush=True)
    if mode == "ok":
        host, port = argv[argv.index("--metrics") + 1].rsplit(":", 1)
        server = http.server.HTTPServer((host, int(port)), Metrics)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"INF {'Registered tunnel connection'} connIndex=0 location=fra01", file=sys.stderr, flush=True)
    time.sleep(600)


class Metrics(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = json.dumps({"hostname": HOSTNAME if self.path == "/quicktunnel" else None}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


if __name__ == "__main__":
    main()
