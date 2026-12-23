"""Optional local development frontend. Production Tauri uses stdin, no web service."""
import json
import secrets
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reader_bridge import ROOT, respond

HOST = "127.0.0.1:19247"
ORIGIN = "http://" + HOST
TOKEN = secrets.token_urlsafe(32)
SITE = ROOT / "reader/web"
FILES = {"/" + path.relative_to(SITE).as_posix(): path for path in SITE.rglob("*")
         if path.suffix in (".html", ".css", ".js", ".svg", ".wasm", ".bcmap", ".pfb", ".ttf", ".icc") and path.is_file()}
CSP = ("default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; style-src 'self' 'unsafe-inline' blob:; "
       "font-src 'self' data: blob:; img-src 'self' blob: data:; media-src blob: data:; "
       "frame-src blob:; connect-src 'self' blob:; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")


class ReaderHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, mime, data):
        self.send_response(200)
        self.send_header("Content-Type", mime + ("; charset=utf-8" if mime.startswith("text/") else ""))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        file = FILES.get("/index.html" if path == "/" else path)
        if self.headers.get("Host") != HOST or not file:
            return self.send_error(404)
        self.send({".js": "text/javascript", ".html": "text/html", ".css": "text/css", ".svg": "image/svg+xml",
                   ".wasm": "application/wasm"}.get(file.suffix, "application/octet-stream"),
                  file.read_bytes())

    def do_POST(self):
        if (self.path != "/api" or self.headers.get("Host") != HOST or self.headers.get("Origin") != ORIGIN
                or not secrets.compare_digest(self.headers.get("X-Reader", "").encode(), TOKEN.encode())):
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 3 * 1024 * 1024:
                raise ValueError()
            payload = json.loads(self.rfile.read(length))
        except ValueError:
            return self.send_error(400)
        self.send("application/json", json.dumps(respond(payload)).encode())


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 19247), ReaderHandler) as server:
        print("听页 Web 预览运行中。关闭此窗口即可停止。")
        webbrowser.open(ORIGIN + "/#" + TOKEN)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
