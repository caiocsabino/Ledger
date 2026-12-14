"""Thin HTTP layer over sync.Server (stdlib only)."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def make_http_server(server, port, host="127.0.0.1"):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _reply(self, status, text):
            data = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._reply(*server.handle("GET", self.path, ""))

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                n = -1
            if n < 0 or n > server.policy.max_body:
                self.close_connection = True
                return self._reply(*server.err(413 if n > 0 else 411, "bad content length"))
            raw = self.rfile.read(n)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                return self._reply(*server.err(400, "bad utf-8"))
            self._reply(*server.handle("POST", self.path, text))

        def _other(self):
            n = int(self.headers.get("Content-Length", "0") or 0)
            if 0 < n <= server.policy.max_body: self.rfile.read(n)
            self._reply(*server.handle(self.command, self.path, ""))

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _other

    return ThreadingHTTPServer((host, port), H)


def http_transport(host, port):
    import http.client

    def call(method, path, body):
        c = http.client.HTTPConnection(host, port, timeout=10)
        try:
            c.request(method, path, body=body.encode("utf-8") if body else None,
                      headers={"Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, r.read().decode("utf-8")
        finally:
            c.close()
    return call
