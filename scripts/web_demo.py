"""Serve the presentation dashboard and replay the custody scenario locally."""

import argparse
import copy
import json
import logging
import re
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from network import ROOT
from replay import run_case


WEB = ROOT / "web-demo"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
RECORDINGS = {"before": "pre-audit", "after": "post-audit"}
CHANNEL_NAME = re.compile("[a-z][a-z0-9.-]{0,48}")


def channel_name(value):
    if not CHANNEL_NAME.fullmatch(value):
        raise argparse.ArgumentTypeError("use a Fabric channel name with lowercase letters, digits, dots, or hyphens")
    return value


def recorded_comparison():
    releases = {}
    for key, name in RECORDINGS.items():
        record = json.loads((ROOT / "results" / f"{name}.json").read_text(encoding="utf-8"))
        releases[key] = {
            "channel": record["channel"],
            "summary": record["summary"],
            "case": record["cases"][0],
        }
    return releases


class Demo:
    def __init__(self, channels):
        self.channels = channels
        self.recorded = recorded_comparison()
        self.lock = threading.Lock()
        self.last_index = 0
        self.live = self.empty_run()

    def empty_run(self):
        return {
            "status": "ready",
            "evidenceId": None,
            "active": None,
            "error": None,
            "releases": {
                key: {"channel": channel, "transactions": [], "pending": None, "case": None}
                for key, channel in self.channels.items()
            },
        }

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(self.live)

    def start(self):
        with self.lock:
            if self.live["status"] == "running":
                return False
            index = max(time.time_ns() // 1_000_000, self.last_index + 1)
            self.last_index = index
            self.live = self.empty_run()
            self.live.update(status="running", evidenceId=f"EVIDENCE-{index:03d}")
        threading.Thread(target=self.replay, args=(index,), daemon=True).start()
        return True

    def replay(self, index):
        try:
            for key, channel in self.channels.items():
                with self.lock:
                    self.live["active"] = key

                def track(kind, data):
                    with self.lock:
                        release = self.live["releases"][key]
                        if kind == "commit":
                            release["transactions"].append(data)
                        elif kind == "pending":
                            release["pending"] = data

                case = run_case(channel, index, after=key == "after", on_progress=track)
                with self.lock:
                    self.live["releases"][key]["case"] = case
            with self.lock:
                self.live.update(status="complete", active=None)
        except Exception:
            logging.exception("The live Fabric replay stopped")
            with self.lock:
                self.live.update(
                    status="failed",
                    active=None,
                    error=(
                        "The live replay stopped. Check Docker Desktop and the deployed channels. "
                        "The terminal has the error details. Recorded evidence is available above."
                    ),
                )


class DemoHandler(BaseHTTPRequestHandler):
    def respond(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def json_response(self, status, payload):
        self.respond(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")

    def local_host(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def do_GET(self):
        if not self.local_host():
            self.json_response(HTTPStatus.FORBIDDEN, {"error": "Use the local demo URL."})
            return
        route = self.path.partition("?")[0]
        demo = self.server.demo
        if route == "/api/recorded":
            self.json_response(HTTPStatus.OK, demo.recorded)
        elif route == "/api/live":
            self.json_response(HTTPStatus.OK, demo.snapshot())
        elif route in ASSETS:
            name, content_type = ASSETS[route]
            self.respond(HTTPStatus.OK, (WEB / name).read_bytes(), content_type)
        else:
            self.json_response(HTTPStatus.NOT_FOUND, {"error": "Page not found."})

    def do_POST(self):
        same_origin = self.headers.get("Origin") == f"http://{self.headers.get('Host')}"
        if not self.local_host() or not same_origin or self.headers.get("X-Demo-Action") != "run":
            self.json_response(HTTPStatus.FORBIDDEN, {"error": "Start the replay from the local demo page."})
            return
        if self.path != "/api/live":
            self.json_response(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        if self.headers.get("Content-Length", "0") != "0" or self.headers.get("Transfer-Encoding"):
            self.json_response(HTTPStatus.BAD_REQUEST, {"error": "The replay uses the bundled synthetic image."})
            return
        demo = self.server.demo
        status = HTTPStatus.ACCEPTED if demo.start() else HTTPStatus.CONFLICT
        self.json_response(status, demo.snapshot())

    def log_message(self, message, *args):
        if not getattr(self, "path", "").startswith("/api/live"):
            super().log_message(message, *args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--before-channel", type=channel_name, default="custody-before")
    parser.add_argument("--after-channel", type=channel_name, default="custody-after-eval")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if args.before_channel == args.after_channel:
        parser.error("use separate channels for the before- and after-audit versions")
    demo = Demo({"before": args.before_channel, "after": args.after_channel})
    with ThreadingHTTPServer(("127.0.0.1", args.port), DemoHandler) as server:
        server.demo = demo
        print(f"Custody demo available at http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
