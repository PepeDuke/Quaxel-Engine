"""Serves a packaged web build on this computer with the headers a real host
should send, so a page that breaks its own security policy fails here first.

    python Tools/Web/serve.py SITE_FOLDER [--port 8000] [--connect https://127.0.0.1:7779]
"""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import re
import sys


def policy(connect):
    """The page may run only its own files and talk only to its own server."""
    return "; ".join([
        "default-src 'none'", "script-src 'self' 'wasm-unsafe-eval'", "worker-src 'self'", "style-src 'self'",
        "img-src 'self' blob:", f"connect-src 'self' {connect}".strip(), "base-uri 'none'", "form-action 'none'",
        "frame-ancestors 'none'"])


class Handler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".wasm": "application/wasm",
                      ".gz": "application/octet-stream", ".wgsl": "text/plain", ".json": "application/json"}

    def __init__(self, *args, connect="", quiet=False, **named):
        self.connect, self.quiet = connect, quiet
        super().__init__(*args, **named)

    def end_headers(self):
        self.send_header("Content-Security-Policy", policy(self.connect))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        # The login window talks to the page that opened it; nothing else may.
        self.send_header("Cross-Origin-Opener-Policy", "unsafe-none" if self.path.startswith("/login/") else "same-origin")
        hashed = re.search(r"-[0-9a-f]{16}\.\w+$", self.path)
        self.send_header("Cache-Control", "public, max-age=31536000, immutable" if hashed else "no-cache")
        super().end_headers()

    def log_message(self, *args):
        if not self.quiet:
            super().log_message(*args)


class Server(ThreadingHTTPServer):
    def handle_error(self, request, address):
        """A browser that stops a download is no error."""
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, address)


def server(folder, port, connect, quiet=False):
    return Server(("127.0.0.1", port), partial(Handler, directory=str(folder), connect=connect, quiet=quiet))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--connect", default="https://127.0.0.1:*")
    args = parser.parse_args()
    print(f"http://127.0.0.1:{args.port}/")
    server(args.folder, args.port, args.connect).serve_forever()
