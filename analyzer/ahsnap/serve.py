"""The analysis PC's small web server: the exported dashboard, and the call that starts an import.

GET serves <shared folder>/exports, read-only. POST /import, sent by a gaming PC's uploader when it has
copied a game file, runs `ahs.py import --if-new` and answers when it is done, so the PC can fetch the
new prices at once. The call carries no data and can start nothing else; the X-AHSnapshot header it needs
keeps web pages opened in a browser from making it."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

AHS = Path(__file__).resolve().parent.parent / "ahs.py"
TIMEOUT = 170                      # seconds; the uploader waits 180
_running = threading.Lock()
_waiting = threading.Semaphore(4)  # calls that may queue; the rest would find nothing new anyway


def run_import(extra: tuple[str, ...] = ()) -> tuple[bool, str]:
    """In its own process, so it always runs the code as it is now."""
    try:
        r = subprocess.run([sys.executable, str(AHS), "import", "--if-new", *extra], capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, "the import takes too long"
    return r.returncode == 0, (r.stdout + r.stderr).strip()


class Handler(SimpleHTTPRequestHandler):
    server_version = "ahs"
    importer = staticmethod(run_import)

    def do_POST(self) -> None:
        if self.path != "/import":
            return self._answer(404, {"error": "unknown address"})
        if self.headers.get("X-AHSnapshot") != "1":
            return self._answer(403, {"error": "only the uploader may call this"})
        if not _waiting.acquire(blocking=False):
            return self._answer(503, {"error": "busy"})
        try:
            with _running:
                ok, text = self.importer()
        finally:
            _waiting.release()
        print(f"import asked by {self.client_address[0]}: {'done' if ok else 'failed'}"
              + (f"\n{text}" if text else ", nothing new"), flush=True)
        self._answer(200 if ok else 500, {"imported": bool(text) and ok})

    def _answer(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:       # the dashboard is polled: no line for each request
        pass


def make_server(folder: Path, port: int, bind: str = "0.0.0.0", db: str | None = None) -> ThreadingHTTPServer:
    if db:
        Handler.importer = staticmethod(partial(run_import, ("--db", str(db))))
    return ThreadingHTTPServer((bind, port), partial(Handler, directory=str(folder)))
