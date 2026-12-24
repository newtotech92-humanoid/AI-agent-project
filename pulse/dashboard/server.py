"""Local web server for the weekly pulse dashboard (standard-library HTTP).

Binds to 127.0.0.1 only and accepts only `127.0.0.1:<port>` / `localhost:<port>` as the Host.
Routing and the other safety checks live in `pulse.dashboard.app`, shared with the Vercel entry.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pulse.config import AppConfig
from pulse.dashboard.app import DashboardApp
from pulse.logging_setup import get_logger

log = get_logger("pulse.dashboard")


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], cfg: AppConfig):
        super().__init__(address, _Handler)
        self.cfg = cfg
        port = self.server_address[1]
        self.app = DashboardApp(cfg, {f"127.0.0.1:{port}", f"localhost:{port}"})


class _Handler(BaseHTTPRequestHandler):
    server: DashboardServer

    def log_message(self, format: str, *args) -> None:  # route access logs through our logger
        log.debug("http request", extra={"line": format % args})

    def _dispatch(self) -> None:
        resp = self.server.app.handle(self.command, self.path, dict(self.headers.items()))
        self.send_response(resp.status)
        for name, value in resp.all_headers():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(resp.body)

    def do_GET(self) -> None:
        self._dispatch()

    def do_POST(self) -> None:
        self._dispatch()


def serve(cfg: AppConfig, host: str = "127.0.0.1", port: int = 8765) -> None:
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("the dashboard only listens on localhost")
    server = DashboardServer((host, port), cfg)
    log.info("dashboard listening", extra={"url": f"http://127.0.0.1:{server.server_address[1]}/"})
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
