"""Loopback-only single-page workstation; no arbitrary command or file endpoint."""

import argparse
import json
import secrets
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .workbench import ROOT, BusyError, Workbench

ASSETS = Path(__file__).parent / "web_assets"
MAX_REQUEST = 17 * 1024 * 1024


def handler_for(workbench):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(15)

        def log_message(self, format, *args):
            pass

        def send(self, code, body, content_type="application/json; charset=utf-8"):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; "
                             "style-src 'self'; script-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def valid_host(self):
            return urlparse("http://" + self.headers.get("Host", "")).hostname in {
                "127.0.0.1", "localhost", "::1"}

        def do_GET(self):
            if not self.valid_host():
                self.send(403, {"detail": "僅接受本機連線"})
                return
            path = urlparse(self.path).path
            try:
                if path == "/api/state":
                    self.send(200, {**workbench.snapshot(), "token": workbench.token})
                elif path == "/api/navigation-map" and workbench.destination_map.available:
                    self.send(200, workbench.destination_map.image_png, "image/png")
                elif path.startswith("/api/observation/"):
                    self.send(200, workbench.observation(path.rsplit("/", 1)[1]), "image/png")
                elif path in {"/", "/topics", "/app.js", "/topics.js", "/style.css"}:
                    name = {"/": "index.html", "/topics": "topics.html"}.get(path, path[1:])
                    mime = {"index.html": "text/html", "topics.html": "text/html",
                            "app.js": "text/javascript", "topics.js": "text/javascript",
                            "style.css": "text/css"}[name]
                    self.send(200, (ASSETS / name).read_bytes(), mime + "; charset=utf-8")
                else:
                    self.send(404, {"detail": "找不到此頁面"})
            except (ValueError, OSError):
                self.send(404, {"detail": "目前沒有可用結果"})

        def do_POST(self):
            origin = self.headers.get("Origin")
            origin_host = urlparse(origin).netloc if origin else None
            if (not self.valid_host() or (origin and origin_host != self.headers.get("Host"))
                    or not secrets.compare_digest(self.headers.get("X-JenLLM-Token", ""),
                                                   workbench.token)):
                self.send(403, {"detail": "操作連線或來源無效"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_REQUEST:
                    raise ValueError("需求大小無效")
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload, dict):
                    raise ValueError("需要有效的操作資料")
                path = urlparse(self.path).path
                if path == "/api/topics" and set(payload) == {"domain_id"}:
                    result = workbench.scan_topics(payload["domain_id"])
                elif path == "/api/submit" and set(payload) <= {"capability", "text"}:
                    result = workbench.submit(payload.get("capability"), payload.get("text", ""))
                elif path == "/api/destinations" and set(payload) == {"label", "x", "y", "yaw"}:
                    result = workbench.add_destination(**payload)
                elif path == "/api/motion" and set(payload) == {"direction", "duration_s", "speed_mps"}:
                    result = workbench.start_motion(**payload)
                elif path == "/api/motion/cancel" and not payload:
                    result = workbench.cancel_motion()
                elif path == "/api/navigate" and set(payload) == {"goal_id"}:
                    result = workbench.start_navigation(payload["goal_id"])
                elif path == "/api/cancel" and not payload:
                    result = workbench.navigation(cancel=True)
                elif path == "/api/camera" and set(payload) <= {
                        "topic", "domain_id", "sim_time", "compressed"}:
                    result = workbench.configure_camera(
                        payload.get("topic"), payload.get("domain_id"),
                        payload.get("sim_time", False), payload.get("compressed", False))
                elif path == "/api/upload" and set(payload) == {"image"}:
                    result = workbench.upload(payload["image"])
                else:
                    raise ValueError("未知操作或欄位")
                self.send(200, result)
            except BusyError as error:
                self.send(409, {"detail": str(error)})
            except (ValueError, TypeError, OSError) as error:
                self.send(400, {"detail": str(error)})

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description="JenLLM本機操作工作台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--mode", choices=["mock", "carter"], default="mock")
    parser.add_argument("--enable-sim-motion", action="store_true")
    parser.add_argument("--runs-dir", type=Path, default=ROOT / "runs/workbench")
    parser.add_argument("--distro", choices=["humble", "jazzy"], default="humble")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--image", type=Path)
    source.add_argument("--topic")
    parser.add_argument("--domain-id", type=int)
    parser.add_argument("--sim-time", action="store_true")
    args = parser.parse_args(argv)
    root = args.runs_dir / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    workbench = Workbench(root, mode=args.mode, enable_sim_motion=args.enable_sim_motion,
                          image=args.image, topic=args.topic, domain_id=args.domain_id,
                          sim_time=args.sim_time, distro=args.distro)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(workbench))
    server.daemon_threads = True
    print(f"JenLLM工作台：http://127.0.0.1:{server.server_port} · {args.mode}", flush=True)
    print(f"介面紀錄：{root}", flush=True)
    try:
        server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if not workbench.close():
            print("後端仍在清理；請保留紀錄並檢查程序，不代表已確認停止。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
