#!/usr/bin/env python3
"""Night Watch HTTP service.

Stdlib-only: no third-party dependencies, so the deployed service has
nothing to install and starts in well under a second.

Endpoints:
  GET  /health  -> {"status": "ok"}
  POST /decide  -> one event in, one decision out (see README)
"""
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from nightwatch.engine import ENGINE

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nightwatch")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep stdout readable
        log.info("%s - %s", self.address_string(), fmt % args)

    def _send_json(self, status, body):
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health" or self.path == "/health/":
            self._send_json(200, {"status": "ok"})
        else:
            self._send_json(404, {"error": "NOT_FOUND"})

    def do_POST(self):
        if self.path not in ("/decide", "/decide/"):
            self._send_json(404, {"error": "NOT_FOUND"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            status, body = ENGINE.handle(raw)
        except Exception as exc:  # never let one request kill the night
            log.exception("unhandled error handling /decide: %r", exc)
            status, body = 500, {"error": "INTERNAL"}
        self._send_json(status, body)

    def do_PUT(self):
        self._send_json(404, {"error": "NOT_FOUND"})

    def do_DELETE(self):
        self._send_json(404, {"error": "NOT_FOUND"})


class Server(ThreadingHTTPServer):
    # Bursts of ~30 simultaneous connections (Problem Statement SS12);
    # the default listen backlog of 5 would drop some of them.
    request_queue_size = 128
    daemon_threads = True


def main():
    port = int(os.environ.get("PORT", "8000"))
    server = Server(("0.0.0.0", port), Handler)
    log.info("Night Watch listening on 0.0.0.0:%d", port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
