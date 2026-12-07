#!/usr/bin/env python3
"""Private route-key-protected Telegram API relay for a Render web service."""

import hmac
import os
import re
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


ROUTE_KEY = os.environ.get("GATEWAY_ROUTE_KEY", "")
MAX_BODY = 20 * 1024 * 1024
API_PATH = re.compile(r"/bot[0-9]+:[A-Za-z0-9_-]+/[A-Za-z][A-Za-z0-9]*\Z")
FILE_PATH = re.compile(r"/file/bot[0-9]+:[A-Za-z0-9_-]+/[A-Za-z0-9_./-]+\Z")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Telegram credentials occur in the URL; never put request paths in logs.
        return

    def do_GET(self):
        self.forward()

    def do_POST(self):
        self.forward()

    def forward(self):
        path = urlsplit(self.path)
        if path.path == "/health" and self.command == "GET":
            self.reply(200, b"ok", "text/plain")
            return
        parts = path.path.split("/", 2)
        if len(parts) != 3 or not ROUTE_KEY or not hmac.compare_digest(parts[1], ROUTE_KEY):
            self.reply(404, b"not found", "text/plain")
            return
        api_path = "/" + parts[2]
        is_file = self.command == "GET" and FILE_PATH.fullmatch(api_path) and ".." not in api_path.split("/")
        if not API_PATH.fullmatch(api_path) and not is_file:
            self.reply(404, b"not found", "text/plain")
            return
        try:
            body = self.read_body() if self.command == "POST" else None
        except ValueError:
            self.reply(400, b"bad request", "text/plain")
            return
        except OverflowError:
            self.reply(413, b"request too large", "text/plain")
            return
        url = "https://api.telegram.org" + api_path + ("?" + path.query if path.query else "")
        headers = {}
        if self.headers.get("Content-Type"):
            headers["Content-Type"] = self.headers["Content-Type"]
        request = urllib.request.Request(url, data=body, headers=headers, method=self.command)
        try:
            with urllib.request.urlopen(request, timeout=70) as response:
                self.reply(response.status, response.read(), response.headers.get("Content-Type", "application/json"))
        except urllib.error.HTTPError as error:
            self.reply(error.code, error.read(), error.headers.get("Content-Type", "application/json"))
        except (OSError, TimeoutError):
            self.reply(502, b'{"ok":false,"description":"upstream unavailable"}', "application/json")

    def read_body(self):
        transfer = self.headers.get("Transfer-Encoding", "").lower().strip()
        if transfer:
            if transfer != "chunked" or self.headers.get("Content-Length"):
                raise ValueError("unsupported transfer encoding")
            chunks, total = [], 0
            while True:
                line = self.rfile.readline(128)
                if not line.endswith(b"\r\n"):
                    raise ValueError("invalid chunk")
                size = int(line.split(b";", 1)[0].strip(), 16)
                if size < 0:
                    raise ValueError("invalid chunk")
                if size == 0:
                    while True:
                        trailer = self.rfile.readline(8192)
                        if trailer == b"\r\n":
                            return b"".join(chunks)
                        if not trailer or not trailer.endswith(b"\r\n"):
                            raise ValueError("invalid trailer")
                total += size
                if total > MAX_BODY:
                    raise OverflowError("request too large")
                chunk = self.rfile.read(size)
                if len(chunk) != size or self.rfile.read(2) != b"\r\n":
                    raise ValueError("invalid chunk body")
                chunks.append(chunk)
        length = int(self.headers.get("Content-Length", "0"))
        if length < 0:
            raise ValueError("invalid length")
        if length > MAX_BODY:
            raise OverflowError("request too large")
        body = self.rfile.read(length)
        if len(body) != length:
            raise ValueError("incomplete body")
        return body

    def reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


if __name__ == "__main__":
    if not ROUTE_KEY:
        raise SystemExit("GATEWAY_ROUTE_KEY is required")
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "10000"))), Handler).serve_forever()
