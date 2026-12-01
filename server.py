import json
import mimetypes
import os
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import canvas_client
import db

ROOT_DIR = Path(__file__).resolve().parent
STATIC_DIR = ROOT_DIR / "static"
SYNC_LOCK = threading.Lock()


def perform_canvas_sync() -> dict[str, Any]:
    with SYNC_LOCK:
        base_url, token = canvas_client.get_canvas_config()
        now = db.utc_now_iso()
        try:
            client = canvas_client.CanvasClient(base_url, token)
            courses, items = client.sync_all(overdue_window_days=30)
            counts = db.upsert_canvas_sync(courses, items)
            db.set_meta("last_sync_at", now)
            db.set_meta("last_sync_status", "ok")
            db.set_meta("last_sync_error", "")
            db.set_meta("last_sync_courses", str(counts["courses"]))
            db.set_meta("last_sync_items", str(counts["items"]))
            return {"ok": True, "counts": counts, "synced_at": now}
        except Exception as exc:
            err_msg = str(exc)
            db.set_meta("last_sync_status", "error")
            db.set_meta("last_sync_error", err_msg)
            return {"ok": False, "error": err_msg, "synced_at": now}


class CanvasTrackerHandler(BaseHTTPRequestHandler):
    server_version = "CanvasTracker/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        # Clean concise request logs
        print(f"[{self.log_date_time_string()}] {self.address_string()} {format % args}", flush=True)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        if not raw.strip():
            return {}
        return json.loads(raw)

    def _serve_static(self, req_path: str) -> None:
        clean = urllib.parse.unquote(req_path.split("?", 1)[0])
        if clean in ("", "/"):
            clean = "/index.html"
        target = (STATIC_DIR / clean.lstrip("/")).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return
        mime, _ = mimetypes.guess_type(str(target))
        if not mime:
            mime = "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime = f"{mime}; charset=utf-8"
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/health":
            base_url, token = canvas_client.get_canvas_config()
            self._send_json(
                {
                    "ok": True,
                    "canvas_configured": bool(base_url and token),
                    "canvas_base_url": base_url,
                }
            )
            return

        if path == "/api/dashboard":
            base_url, _ = canvas_client.get_canvas_config()
            data = db.get_dashboard_data()
            data["canvas_base_url"] = base_url
            self._send_json(data)
            return

        if path == "/api/notifications":
            data = db.get_dashboard_data()
            self._send_json(
                {
                    "notifications": data["notifications"],
                    "unread_count": data["unread_count"],
                    "fired_alerts": data["fired_alerts"],
                }
            )
            return

        self._serve_static(path)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON body"}, status=400)
            return

        if path == "/api/sync":
            result = perform_canvas_sync()
            base_url, _ = canvas_client.get_canvas_config()
            dashboard = db.get_dashboard_data()
            dashboard["canvas_base_url"] = base_url
            status_code = 200 if result["ok"] else 502
            self._send_json({"sync": result, "dashboard": dashboard}, status=status_code)
            return

        if path == "/api/tasks":
            tasks_in = body.get("tasks") if isinstance(body.get("tasks"), list) else [body]
            created = db.create_custom_tasks(tasks_in)
            if not created:
                self._send_json({"error": "At least one task with a title is required"}, status=400)
                return
            self._send_json({"created": created}, status=201)
            return

        if path == "/api/notifications":
            task_key = (body.get("task_key") or "").strip()
            alert_type = (body.get("alert_type") or "").strip()
            title = (body.get("title") or "").strip()
            message = (body.get("message") or "").strip()
            due_at = body.get("due_at")
            if not task_key or not alert_type or not title:
                self._send_json({"error": "task_key, alert_type, and title are required"}, status=400)
                return
            created, notif = db.record_notification(task_key, alert_type, title, message, due_at)
            self._send_json({"created": created, "notification": notif}, status=201 if created else 200)
            return

        if path == "/api/notifications/read":
            mark_all = bool(body.get("all"))
            notif_id = body.get("id")
            db.mark_notifications_read(notif_id=int(notif_id) if notif_id is not None else None, mark_all=mark_all)
            self._send_json({"ok": True})
            return

        self._send_json({"error": "Not found"}, status=404)

    def do_PATCH(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON body"}, status=400)
            return

        if path.startswith("/api/tasks/"):
            raw_id = path[len("/api/tasks/") :]
            try:
                task_id = int(raw_id)
            except ValueError:
                self._send_json({"error": "Invalid task ID"}, status=400)
                return
            updated = db.update_custom_task(task_id, body)
            if not updated:
                self._send_json({"error": "Task not found"}, status=404)
                return
            self._send_json({"task": updated})
            return

        if path.startswith("/api/canvas-items/"):
            item_id = urllib.parse.unquote(path[len("/api/canvas-items/") :])
            updated = db.update_canvas_item(item_id, body)
            if not updated:
                self._send_json({"error": "Canvas item not found"}, status=404)
                return
            self._send_json({"item": updated})
            return

        self._send_json({"error": "Not found"}, status=404)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/tasks/"):
            raw_id = path[len("/api/tasks/") :]
            try:
                task_id = int(raw_id)
            except ValueError:
                self._send_json({"error": "Invalid task ID"}, status=400)
                return
            deleted = db.delete_custom_task(task_id)
            if not deleted:
                self._send_json({"error": "Task not found"}, status=404)
                return
            self._send_json({"ok": True})
            return

        if path == "/api/notifications":
            db.clear_notifications()
            self._send_json({"ok": True})
            return

        self._send_json({"error": "Not found"}, status=404)


def run_server() -> None:
    db.init_db()
    env = canvas_client.load_env_file()
    port = int(os.environ.get("PORT") or env.get("PORT") or "8000")
    host = os.environ.get("HOST") or "127.0.0.1"
    server = ThreadingHTTPServer((host, port), CanvasTrackerHandler)
    print(f"Canvas Tracker running at http://localhost:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Canvas Tracker...", flush=True)
        server.server_close()


if __name__ == "__main__":
    run_server()
