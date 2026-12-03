"""Short-lived, token-protected loopback handoff to the bundled browser extension."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
from urllib.parse import urlencode


class GeminiBrowserBridge:
    def __init__(self, request_id, prompt):
        self.request_id = request_id
        self.prompt = prompt
        self.token = secrets.token_hex(32)
        self._lock = threading.Lock()
        self._state = "waiting"
        self._message = ""
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, payload):
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def authorized(self):
                return (self.headers.get("Host") == f"127.0.0.1:{bridge.port}"
                        and secrets.compare_digest(self.headers.get("X-Studio-Token", ""), bridge.token))

            def do_GET(self):
                if not self.authorized():
                    self.reply(403, {"error": "Unauthorized"})
                elif self.path == "/job":
                    with bridge._lock:
                        self.reply(200, {"request_id": bridge.request_id, "prompt": bridge.prompt,
                                         "state": bridge._state})
                else:
                    self.reply(404, {"error": "Not found"})

            def do_POST(self):
                if not self.authorized():
                    self.reply(403, {"error": "Unauthorized"})
                    return
                if self.path != "/state":
                    self.reply(404, {"error": "Not found"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 4096:
                        raise ValueError()
                    data = json.loads(self.rfile.read(length))
                    if data.get("request_id") != bridge.request_id or data.get("state") not in {"claimed", "inserted", "submitted", "error"}:
                        raise ValueError()
                    with bridge._lock:
                        bridge._state = data["state"]
                        bridge._message = str(data.get("message", ""))[:300]
                    self.reply(200, {"ok": True})
                except (ValueError, AttributeError):
                    self.reply(400, {"error": "Invalid status"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self._thread.start()

    @property
    def url(self):
        return "https://gemini.google.com/app#" + urlencode({"khmer_studio_port": self.port, "khmer_studio_token": self.token})

    @property
    def state(self):
        with self._lock:
            return self._state, self._message

    def close(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
