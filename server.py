import hashlib
import hmac
import json
import mimetypes
import os
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

import canvas_client
import db
import discord_digest

ROOT_DIR = Path(__file__).resolve().parent
STATIC_DIR = ROOT_DIR / "static"
SYNC_LOCK = threading.Lock()
DIGEST_LOCK = threading.Lock()

SESSION_COOKIE_NAME = "ct_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 30  # 30 days

# Ensure modern web/PWA MIME types are registered consistently across OSes
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/png", ".png")


def get_app_password() -> str:
    file_env = canvas_client.load_env_file()
    return (os.environ.get("APP_PASSWORD") or file_env.get("APP_PASSWORD") or "").strip()


def _session_signing_key(app_password: str) -> bytes:
    file_env = canvas_client.load_env_file()
    extra = (os.environ.get("SESSION_SECRET") or file_env.get("SESSION_SECRET") or "").strip()
    material = f"canvas-tracker-session-v1:{app_password}:{extra}".encode("utf-8")
    return hashlib.sha256(material).digest()


def create_session_token(app_password: str) -> str:
    exp = int(time.time()) + SESSION_MAX_AGE
    payload = str(exp).encode("ascii")
    sig = hmac.new(_session_signing_key(app_password), payload, hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def verify_session_token(token: Optional[str], app_password: str) -> bool:
    if not token or "." not in token:
        return False
    exp_str, sig = token.split(".", 1)
    if not exp_str.isdigit():
        return False
    if int(exp_str) < int(time.time()):
        return False
    expected = hmac.new(
        _session_signing_key(app_password), exp_str.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(sig, expected)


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


def _truthy_param(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def perform_discord_digest(
    manual: bool = False,
    dry_run: bool = False,
    skip_sync: bool = False,
) -> tuple[int, dict[str, Any]]:
    with DIGEST_LOCK:
        webhook_url, _ = discord_digest.get_discord_config()
        sydney_tz = discord_digest.get_sydney_tz()
        today_syd = discord_digest.datetime.now(discord_digest.timezone.utc).astimezone(sydney_tz).date().isoformat()

        if not manual and not dry_run:
            last_date = db.get_meta_map().get("last_discord_digest_sydney_date", "")
            if last_date == today_syd:
                return 200, {
                    "ok": True,
                    "skipped": True,
                    "sent": False,
                    "sydney_date": today_syd,
                    "reason": f"Automatic Discord digest already sent for {today_syd} (Australia/Sydney).",
                }

        sync_result: dict[str, Any]
        if skip_sync:
            sync_result = {"ok": True, "skipped": True}
        else:
            sync_result = perform_canvas_sync()
            if not sync_result.get("ok") and not dry_run:
                return 502, {
                    "ok": False,
                    "sent": False,
                    "error": f"Live Canvas sync failed: {sync_result.get('error', 'Unknown error')}",
                    "sync": sync_result,
                }

        dashboard = db.get_dashboard_data()
        digest = discord_digest.build_discord_digest_payload(
            dashboard["items"],
            is_manual_test=manual,
        )

        if dry_run:
            return 200, {
                "ok": True,
                "dry_run": True,
                "sent": False,
                "manual": manual,
                "webhook_configured": bool(webhook_url),
                "sync": sync_result,
                **digest,
            }

        if not webhook_url:
            return 400, {
                "ok": False,
                "sent": False,
                "error": "DISCORD_WEBHOOK_URL is not configured. Add it to your environment variables or .env file.",
                "sydney_date": digest["sydney_date"],
                "counts": digest["counts"],
            }

        try:
            post_res = discord_digest.post_to_discord_webhook(webhook_url, digest["payload"])
        except Exception as exc:
            return 502, {
                "ok": False,
                "sent": False,
                "error": str(exc),
                "sydney_date": digest["sydney_date"],
                "counts": digest["counts"],
            }

        now_iso = db.utc_now_iso()
        if manual:
            db.set_meta("last_discord_digest_test_at", now_iso)
        else:
            db.set_meta("last_discord_digest_sydney_date", digest["sydney_date"])
            db.set_meta("last_discord_digest_sent_at", now_iso)

        return 200, {
            "ok": True,
            "dry_run": False,
            "sent": True,
            "manual": manual,
            "discord_status": post_res.get("status", 204),
            "sydney_date": digest["sydney_date"],
            "sydney_time": digest["sydney_time"],
            "counts": digest["counts"],
            "all_clear": digest["all_clear"],
            "sync": sync_result,
        }


class CanvasTrackerHandler(BaseHTTPRequestHandler):
    server_version = "CanvasTracker/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {self.address_string()} {format % args}", flush=True)

    def _is_https(self) -> bool:
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        return proto == "https"

    def _get_session_cookie(self) -> Optional[str]:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return None
        morsel = jar.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else None

    def _is_authenticated(self) -> tuple[bool, bool]:
        """Returns (auth_enabled, is_authenticated)."""
        app_password = get_app_password()
        if not app_password:
            return False, True
        token = self._get_session_cookie()
        return True, verify_session_token(token, app_password)

    def _require_auth(self) -> bool:
        auth_enabled, authed = self._is_authenticated()
        if auth_enabled and not authed:
            self._send_json(
                {"error": "Authentication required", "auth_required": True},
                status=HTTPStatus.UNAUTHORIZED,
            )
            return False
        return True

    def _extract_cron_secret(self, query_params: dict[str, list[str]]) -> str:
        # 1. Query parameter: ?secret=...
        q_secret = (query_params.get("secret") or [""])[0].strip()
        if q_secret:
            return q_secret
        # 2. Header: Authorization: Bearer <CRON_SECRET>
        auth_header = (self.headers.get("Authorization") or "").strip()
        if auth_header.lower().startswith("bearer "):
            return auth_header[7:].strip()
        # 3. Optional header: X-Cron-Secret
        return (self.headers.get("X-Cron-Secret") or "").strip()

    def _authorize_digest_request(
        self,
        query_params: dict[str, list[str]],
        body: Optional[dict[str, Any]] = None,
    ) -> tuple[bool, bool]:
        """Returns (authorized, is_cron_auth). Allows cron secret without web UI password."""
        _, cron_secret = discord_digest.get_discord_config()
        provided_secret = self._extract_cron_secret(query_params)

        if provided_secret:
            if cron_secret and hmac.compare_digest(provided_secret, cron_secret):
                return True, True
            return False, False

        auth_enabled, authed = self._is_authenticated()
        if auth_enabled:
            return authed, False

        # Local mode (no APP_PASSWORD): allow if CRON_SECRET isn't set,
        # or if it's a direct loopback manual test POST from the local UI.
        if not cron_secret:
            return True, False

        is_local_loopback = (
            not self.headers.get("X-Forwarded-For")
            and self.client_address[0] in ("127.0.0.1", "::1")
        )
        if is_local_loopback and body and _truthy_param(body.get("manual")):
            return True, False

        return False, False

    def _minimal_digest_response(
        self,
        result: dict[str, Any],
        status_code: int,
    ) -> dict[str, Any]:
        """Build a compact JSON payload guaranteed to stay under 200 bytes for cron schedulers."""
        ok = bool(result.get("ok"))
        sent = bool(result.get("sent"))
        syd_date = result.get("sydney_date") or result.get("date")

        if ok:
            minimal: dict[str, Any] = {"ok": True, "sent": sent}
            if result.get("skipped"):
                minimal["skipped"] = True
            if result.get("dry_run"):
                minimal["dry_run"] = True
            if syd_date:
                minimal["date"] = syd_date
            return minimal

        raw_err = str(result.get("error") or f"HTTP {status_code}").replace("\n", " ").strip()
        if len(raw_err) > 120:
            raw_err = raw_err[:117].rstrip() + "..."
        minimal_err: dict[str, Any] = {"ok": False, "sent": False, "error": raw_err}
        if syd_date:
            minimal_err["date"] = syd_date
        return minimal_err

    def _handle_discord_digest(
        self,
        parsed: urllib.parse.ParseResult,
        body: Optional[dict[str, Any]] = None,
    ) -> None:
        query_params = urllib.parse.parse_qs(parsed.query)
        payload_body = body or {}
        q_first = lambda k: (query_params.get(k) or [None])[0]
        verbose = _truthy_param(q_first("verbose")) or _truthy_param(payload_body.get("verbose"))

        authorized, is_cron_auth = self._authorize_digest_request(query_params, body=body)
        if not authorized:
            err_payload = (
                {
                    "ok": False,
                    "error": "Unauthorized. Provide a valid ?secret=..., Authorization: Bearer <CRON_SECRET>, or sign in to the web UI.",
                }
                if verbose
                else {"ok": False, "error": "Unauthorized"}
            )
            self._send_json(err_payload, status=HTTPStatus.UNAUTHORIZED)
            return

        dry_run = _truthy_param(q_first("dry_run")) or _truthy_param(payload_body.get("dry_run"))
        skip_sync = _truthy_param(q_first("skip_sync")) or _truthy_param(payload_body.get("skip_sync"))

        # Manual test button or explicit ?force=1 / ?manual=1 bypasses same-day dedup
        manual = (
            _truthy_param(q_first("manual"))
            or _truthy_param(q_first("force"))
            or _truthy_param(payload_body.get("manual"))
            or _truthy_param(payload_body.get("force"))
            or (not is_cron_auth and self.command == "POST" and "manual" not in payload_body and "force" not in payload_body and q_first("manual") is None and q_first("force") is None)
        )

        status_code, result = perform_discord_digest(
            manual=manual,
            dry_run=dry_run,
            skip_sync=skip_sync,
        )
        if verbose:
            self._send_json(result, status=status_code)
        else:
            self._send_json(self._minimal_digest_response(result, status_code), status=status_code)

    def _send_json(
        self,
        payload: Any,
        status: int = 200,
        extra_headers: Optional[list[tuple[str, str]]] = None,
        head_only: bool = False,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        if not raw.strip():
            return {}
        return json.loads(raw)

    def _serve_static(self, req_path: str, head_only: bool = False) -> None:
        clean = urllib.parse.unquote(req_path.split("?", 1)[0])
        if clean in ("", "/"):
            clean = "/index.html"
        target = (STATIC_DIR / clean.lstrip("/")).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return
        if target.name == "manifest.json":
            mime = "application/manifest+json; charset=utf-8"
        else:
            mime, _ = mimetypes.guess_type(str(target))
            if not mime:
                mime = "application/octet-stream"
            if mime.startswith("text/") or mime in ("application/javascript", "application/json", "image/svg+xml"):
                mime = f"{mime}; charset=utf-8"
        data = target.read_bytes()
        etag = f'"{hashlib.sha256(data).hexdigest()[:16]}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache, must-revalidate")
            self.end_headers()
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "no-cache, must-revalidate")
        self.end_headers()
        if not head_only:
            self.wfile.write(data)

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/health":
            base_url, token = canvas_client.get_canvas_config()
            self._send_json(
                {
                    "ok": True,
                    "canvas_configured": bool(base_url and token),
                    "auth_enabled": bool(get_app_password()),
                },
                head_only=True,
            )
            return
        self._serve_static(path, head_only=True)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/health":
            base_url, token = canvas_client.get_canvas_config()
            webhook_url, cron_secret = discord_digest.get_discord_config()
            self._send_json(
                {
                    "ok": True,
                    "canvas_configured": bool(base_url and token),
                    "auth_enabled": bool(get_app_password()),
                    "discord_configured": bool(webhook_url),
                    "cron_secret_configured": bool(cron_secret),
                }
            )
            return

        if path.rstrip("/") == "/api/digest/discord":
            self._handle_discord_digest(parsed)
            return

        if path == "/api/auth/status":
            auth_enabled, authed = self._is_authenticated()
            self._send_json({"auth_enabled": auth_enabled, "authenticated": authed})
            return

        if path == "/api/dashboard":
            if not self._require_auth():
                return
            base_url, _ = canvas_client.get_canvas_config()
            webhook_url, _ = discord_digest.get_discord_config()
            data = db.get_dashboard_data()
            data["canvas_base_url"] = base_url
            data["discord_configured"] = bool(webhook_url)
            self._send_json(data)
            return

        if path == "/api/notifications":
            if not self._require_auth():
                return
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
            if path.rstrip("/") == "/api/digest/discord":
                body = {}
            else:
                self._send_json({"error": "Invalid JSON body"}, status=400)
                return

        if path == "/api/auth/login":
            app_password = get_app_password()
            if not app_password:
                self._send_json({"ok": True, "auth_enabled": False})
                return
            provided = str(body.get("password") or "")
            if not hmac.compare_digest(provided, app_password):
                self._send_json({"error": "Incorrect password. Please try again."}, status=401)
                return
            token = create_session_token(app_password)
            cookie_parts = [
                f"{SESSION_COOKIE_NAME}={token}",
                "Path=/",
                f"Max-Age={SESSION_MAX_AGE}",
                "HttpOnly",
                "SameSite=Lax",
            ]
            if self._is_https():
                cookie_parts.append("Secure")
            self._send_json(
                {"ok": True, "auth_enabled": True, "authenticated": True},
                extra_headers=[("Set-Cookie", "; ".join(cookie_parts))],
            )
            return

        if path == "/api/auth/logout":
            cookie_parts = [
                f"{SESSION_COOKIE_NAME}=",
                "Path=/",
                "Max-Age=0",
                "HttpOnly",
                "SameSite=Lax",
            ]
            if self._is_https():
                cookie_parts.append("Secure")
            self._send_json(
                {"ok": True},
                extra_headers=[("Set-Cookie", "; ".join(cookie_parts))],
            )
            return

        if path.rstrip("/") == "/api/digest/discord":
            self._handle_discord_digest(parsed, body=body)
            return

        if not self._require_auth():
            return

        if path == "/api/sync":
            result = perform_canvas_sync()
            base_url, _ = canvas_client.get_canvas_config()
            webhook_url, _ = discord_digest.get_discord_config()
            dashboard = db.get_dashboard_data()
            dashboard["canvas_base_url"] = base_url
            dashboard["discord_configured"] = bool(webhook_url)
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
        if not self._require_auth():
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            if path.rstrip("/") == "/api/digest/discord":
                body = {}
            else:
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
        if not self._require_auth():
            return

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
    host = os.environ.get("HOST") or "0.0.0.0"
    server = ThreadingHTTPServer((host, port), CanvasTrackerHandler)
    auth_mode = "enabled (APP_PASSWORD set)" if get_app_password() else "disabled (local mode)"
    print(f"Canvas Tracker running on http://{host}:{port} (auth: {auth_mode})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Canvas Tracker...", flush=True)
        server.server_close()


if __name__ == "__main__":
    run_server()
