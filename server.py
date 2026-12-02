import hashlib
import hmac
import json
import mimetypes
import os
import threading
import urllib.parse
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

import canvas_client
import db
import discord_digest
import estimator

ROOT_DIR = Path(__file__).resolve().parent
STATIC_DIR = ROOT_DIR / "static"
SYNC_LOCK = threading.Lock()
DIGEST_LOCK = threading.Lock()

# Ensure modern web/PWA MIME types are registered consistently across OSes
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/png", ".png")


def perform_canvas_sync(dry_run_alerts: bool = False) -> dict[str, Any]:
    with SYNC_LOCK:
        base_url, token = canvas_client.get_canvas_config()
        now = db.utc_now_iso()
        try:
            client = canvas_client.CanvasClient(base_url, token)
            courses, items, tracked = client.sync_all(overdue_window_days=30)
            counts = db.upsert_canvas_sync(courses, items)
            diff = db.reconcile_seen_assignments(tracked, dry_run=dry_run_alerts)

            new_assignments = diff["new_assignments"]
            new_grades = diff["new_grades"]
            baseline_init = diff["baseline_initialized"]

            if db.get_hide_2026_subjects():
                new_assignments = [
                    a for a in new_assignments if not db.is_2026_course(a.get("course_name"))
                ]
                new_grades = [
                    g for g in new_grades if not db.is_2026_course(g.get("course_name"))
                ]

            alerts_sent = 0
            alert_error = ""

            if not dry_run_alerts and not baseline_init and (new_assignments or new_grades):
                webhook_url, _ = discord_digest.get_discord_config()
                if webhook_url:
                    try:
                        send_res = discord_digest.send_realtime_update_alerts(
                            webhook_url, new_assignments, new_grades
                        )
                        alerts_sent = int(send_res.get("alerts_sent", 0))
                    except Exception as exc:
                        alert_error = str(exc)

            db.set_meta("last_sync_at", now)
            db.set_meta("last_sync_status", "ok")
            db.set_meta("last_sync_error", "")
            db.set_meta("last_sync_courses", str(counts["courses"]))
            db.set_meta("last_sync_items", str(counts["items"]))

            # Compute / refresh time estimates for uncached active tasks (max 8 Gemini calls/sync)
            try:
                dash_for_est = db.get_dashboard_data()
                cached_est = db.get_estimates_map()
                est_updates = estimator.estimate_tasks_for_sync(
                    dash_for_est["items"], cached_est
                )
                if est_updates:
                    db.upsert_task_estimates(est_updates)
            except Exception:
                pass

            return {
                "ok": True,
                "counts": counts,
                "synced_at": now,
                "updates": {
                    "baseline": baseline_init,
                    "new_assignments": len(new_assignments),
                    "new_grades": len(new_grades),
                    "alerts_sent": alerts_sent,
                    "alert_error": alert_error,
                    "new_assignment_items": new_assignments,
                    "new_grade_items": new_grades,
                },
            }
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


def _ics_escape(value: str) -> str:
    text = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\\", "\\\\")
    text = text.replace(";", "\\;")
    text = text.replace(",", "\\,")
    text = text.replace("\n", "\\n")
    return text


def _ics_fold_line(line: str, limit: int = 75) -> str:
    """Fold a single iCalendar content line to <= 75 UTF-8 octets per RFC 5545 §3.1."""
    raw = line.encode("utf-8")
    if len(raw) <= limit:
        return line
    chunks: list[str] = []
    cur = ""
    cur_bytes = 0
    max_bytes = limit
    for ch in line:
        ch_bytes = len(ch.encode("utf-8"))
        if cur_bytes + ch_bytes > max_bytes and cur:
            chunks.append(cur)
            cur = " " + ch
            cur_bytes = 1 + ch_bytes
            max_bytes = limit
        else:
            cur += ch
            cur_bytes += ch_bytes
    if cur:
        chunks.append(cur)
    return "\r\n".join(chunks)


def _ics_utc_stamp(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _build_event_uid(item: dict[str, Any]) -> str:
    source = item.get("source")
    raw_id = str(item.get("id") or "")
    if source == "canvas":
        if raw_id.startswith("assignment_"):
            clean_id = raw_id[len("assignment_") :]
            return f"canvas-{clean_id}@canvas-tracker"
        if raw_id.startswith("event_"):
            clean_id = raw_id[len("event_") :]
            return f"canvas-event-{clean_id}@canvas-tracker"
        return f"canvas-{raw_id}@canvas-tracker"
    return f"custom-{raw_id}@canvas-tracker"


def build_ics_calendar(
    items: list[dict[str, Any]],
    now_utc: Optional[datetime] = None,
) -> str:
    now_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    dtstamp = _ics_utc_stamp(now_dt)

    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Canvas Tracker//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Canvas Homework",
        "X-WR-CALDESC:Upcoming Canvas LMS assignments and custom homework tasks",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        "X-PUBLISHED-TTL:PT1H",
    ]

    active_events: list[tuple[datetime, dict[str, Any]]] = []
    for item in items:
        if item.get("completed"):
            continue
        due_dt = canvas_client.parse_iso_dt(item.get("due_at"))
        if due_dt is None:
            continue
        active_events.append((due_dt, item))

    active_events.sort(key=lambda pair: pair[0])

    for due_dt, item in active_events:
        start_dt = due_dt - timedelta(minutes=30)
        uid = _build_event_uid(item)
        title = (item.get("title") or "Untitled Task").strip()
        short_subject = canvas_client.clean_course_name(item.get("course_name"))
        if short_subject:
            summary = f"[{short_subject}] {title}"
        elif item.get("source") == "custom":
            summary = f"[Custom] {title}"
        else:
            summary = title

        notes_clean = canvas_client.clean_html_text(
            item.get("notes") or item.get("description_html") or "", max_len=500
        )
        html_url = (item.get("html_url") or "").strip()

        desc_parts: list[str] = []
        if notes_clean:
            desc_parts.append(notes_clean)
        if html_url:
            desc_parts.append(f"Open in Canvas: {html_url}")
        description = "\n\n".join(desc_parts) if desc_parts else summary

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{_ics_escape(uid)}",
                f"DTSTAMP:{dtstamp}",
                f"DTSTART:{_ics_utc_stamp(start_dt)}",
                f"DTEND:{_ics_utc_stamp(due_dt)}",
                f"SUMMARY:{_ics_escape(summary)}",
                f"DESCRIPTION:{_ics_escape(description)}",
            ]
        )
        if html_url:
            lines.append(f"URL:{html_url}")
        lines.extend(
            [
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:-PT24H",
                f"DESCRIPTION:{_ics_escape('Due in 24 hours: ' + summary)}",
                "END:VALARM",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:-PT2H",
                f"DESCRIPTION:{_ics_escape('Due in 2 hours: ' + summary)}",
                "END:VALARM",
                "END:VEVENT",
            ]
        )

    lines.append("END:VCALENDAR")
    folded = [_ics_fold_line(line) for line in lines]
    return "\r\n".join(folded) + "\r\n"


def maybe_refresh_canvas_for_calendar(max_age_minutes: int = 15) -> None:
    meta = db.get_meta_map()
    last_sync_dt = canvas_client.parse_iso_dt(meta.get("last_sync_at"))
    now = datetime.now(timezone.utc)
    if last_sync_dt is None or (now - last_sync_dt) > timedelta(minutes=max_age_minutes):
        perform_canvas_sync()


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

    def _is_same_origin_ui_request(self) -> bool:
        sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch_site == "same-origin":
            return True
        origin = (self.headers.get("Origin") or "").strip()
        host = (self.headers.get("Host") or "").strip().lower()
        if origin and host:
            parsed_origin = urllib.parse.urlparse(origin)
            if (parsed_origin.netloc or "").lower() == host:
                return True
        return False

    def _authorize_digest_request(
        self,
        query_params: dict[str, list[str]],
        body: Optional[dict[str, Any]] = None,
    ) -> tuple[bool, bool]:
        """Returns (authorized, is_cron_auth). Protects cron triggers with CRON_SECRET."""
        _, cron_secret = discord_digest.get_discord_config()
        provided_secret = self._extract_cron_secret(query_params)

        if provided_secret:
            if cron_secret and hmac.compare_digest(provided_secret, cron_secret):
                return True, True
            return False, False

        if not cron_secret:
            return True, False

        # Allow the in-app "Send Test Discord Digest" button (same-origin manual POST)
        if self.command == "POST" and body and _truthy_param(body.get("manual")) and self._is_same_origin_ui_request():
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
                    "error": "Unauthorized. Provide a valid ?secret=... or Authorization: Bearer <CRON_SECRET>.",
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

    def _authorize_cron_request(self, query_params: dict[str, list[str]]) -> bool:
        _, cron_secret = discord_digest.get_discord_config()
        provided_secret = self._extract_cron_secret(query_params)
        if provided_secret:
            return bool(cron_secret and hmac.compare_digest(provided_secret, cron_secret))
        return not cron_secret

    def _handle_check_updates(
        self,
        parsed: urllib.parse.ParseResult,
        body: Optional[dict[str, Any]] = None,
    ) -> None:
        query_params = urllib.parse.parse_qs(parsed.query)
        payload_body = body or {}
        q_first = lambda k: (query_params.get(k) or [None])[0]
        verbose = _truthy_param(q_first("verbose")) or _truthy_param(payload_body.get("verbose"))

        if not self._authorize_cron_request(query_params):
            err_payload = (
                {
                    "ok": False,
                    "error": "Unauthorized. Provide a valid ?secret=... or Authorization: Bearer <CRON_SECRET>.",
                }
                if verbose
                else {"ok": False, "error": "Unauthorized"}
            )
            self._send_json(err_payload, status=HTTPStatus.UNAUTHORIZED)
            return

        dry_run = _truthy_param(q_first("dry_run")) or _truthy_param(payload_body.get("dry_run"))
        sync_res = perform_canvas_sync(dry_run_alerts=dry_run)

        if not sync_res.get("ok"):
            raw_err = str(sync_res.get("error") or "Sync failed").replace("\n", " ").strip()
            if not verbose and len(raw_err) > 120:
                raw_err = raw_err[:117].rstrip() + "..."
            self._send_json({"ok": False, "error": raw_err}, status=502)
            return

        upd = sync_res.get("updates") or {}
        if verbose:
            self._send_json(
                {
                    "ok": True,
                    "dry_run": dry_run,
                    "baseline": bool(upd.get("baseline")),
                    "new_assignments": int(upd.get("new_assignments", 0)),
                    "new_grades": int(upd.get("new_grades", 0)),
                    "alerts_sent": int(upd.get("alerts_sent", 0)),
                    "alert_error": upd.get("alert_error") or "",
                    "new_assignment_items": upd.get("new_assignment_items") or [],
                    "new_grade_items": upd.get("new_grade_items") or [],
                }
            )
            return

        minimal: dict[str, Any] = {
            "ok": True,
            "new_assignments": int(upd.get("new_assignments", 0)),
            "new_grades": int(upd.get("new_grades", 0)),
        }
        if upd.get("baseline"):
            minimal["baseline"] = True
        if dry_run:
            minimal["dry_run"] = True
        self._send_json(minimal)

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

    def _handle_calendar_ics(self, parsed: urllib.parse.ParseResult, head_only: bool = False) -> None:
        query_params = urllib.parse.parse_qs(parsed.query)
        q_first = lambda k: (query_params.get(k) or [None])[0]
        skip_sync = _truthy_param(q_first("skip_sync"))
        download = _truthy_param(q_first("download"))

        if not skip_sync and not head_only:
            try:
                maybe_refresh_canvas_for_calendar(max_age_minutes=15)
            except Exception:
                pass

        dashboard = db.get_dashboard_data()
        ics_text = build_ics_calendar(dashboard["items"])
        body = ics_text.encode("utf-8")

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/calendar; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        if download:
            self.send_header("Content-Disposition", 'attachment; filename="canvas-homework.ics"')
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/health":
            base_url, token = canvas_client.get_canvas_config()
            self._send_json(
                {
                    "ok": True,
                    "canvas_configured": bool(base_url and token),
                },
                head_only=True,
            )
            return
        if path == "/api/calendar.ics":
            self._handle_calendar_ics(parsed, head_only=True)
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
                    "discord_configured": bool(webhook_url),
                    "cron_secret_configured": bool(cron_secret),
                }
            )
            return

        if path == "/api/calendar.ics":
            self._handle_calendar_ics(parsed, head_only=False)
            return

        if path.rstrip("/") == "/api/digest/discord":
            self._handle_discord_digest(parsed)
            return

        if path.rstrip("/") == "/api/check-updates":
            self._handle_check_updates(parsed)
            return

        if path == "/api/dashboard":
            base_url, _ = canvas_client.get_canvas_config()
            webhook_url, _ = discord_digest.get_discord_config()
            data = db.get_dashboard_data()
            data["canvas_base_url"] = base_url
            data["discord_configured"] = bool(webhook_url)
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
            if path.rstrip("/") in ("/api/digest/discord", "/api/check-updates"):
                body = {}
            else:
                self._send_json({"error": "Invalid JSON body"}, status=400)
                return

        if path.rstrip("/") == "/api/digest/discord":
            self._handle_discord_digest(parsed, body=body)
            return

        if path.rstrip("/") == "/api/check-updates":
            self._handle_check_updates(parsed, body=body)
            return

        if path == "/api/sync":
            result = perform_canvas_sync()
            # Keep /api/sync response compact (drop raw verbose item arrays from updates summary)
            if isinstance(result.get("updates"), dict):
                result["updates"] = {
                    "baseline": bool(result["updates"].get("baseline")),
                    "new_assignments": int(result["updates"].get("new_assignments", 0)),
                    "new_grades": int(result["updates"].get("new_grades", 0)),
                    "alerts_sent": int(result["updates"].get("alerts_sent", 0)),
                }
            base_url, _ = canvas_client.get_canvas_config()
            webhook_url, _ = discord_digest.get_discord_config()
            dashboard = db.get_dashboard_data()
            dashboard["canvas_base_url"] = base_url
            dashboard["discord_configured"] = bool(webhook_url)
            status_code = 200 if result["ok"] else 502
            self._send_json({"sync": result, "dashboard": dashboard}, status=status_code)
            return

        if path == "/api/tasks/smart-add":
            raw_text = str(body.get("text") or "").strip()
            if not raw_text:
                self._send_json({"error": "Please enter at least one homework task."}, status=400)
                return

            dash_before = db.get_dashboard_data()
            courses = dash_before["courses"]
            short_to_course: dict[str, dict[str, Any]] = {}
            available_subjects: list[str] = []
            for c in courses:
                short_name = canvas_client.clean_course_name(c["name"])
                if short_name and short_name not in short_to_course:
                    short_to_course[short_name.lower()] = c
                    available_subjects.append(short_name)

            now_syd = datetime.now(timezone.utc).astimezone(discord_digest.get_sydney_tz())
            parsed_res = estimator.parse_natural_tasks(raw_text, available_subjects, now_syd)
            parsed_tasks = parsed_res.get("tasks") or []
            if not parsed_tasks:
                self._send_json({"error": "Could not extract any tasks from that text."}, status=400)
                return

            tasks_to_create: list[dict[str, Any]] = []
            for pt in parsed_tasks:
                subj = pt.get("subject") or ""
                matched_course = short_to_course.get(subj.lower()) if subj else None
                tasks_to_create.append(
                    {
                        "title": pt["title"],
                        "due_at": pt.get("due_at"),
                        "course_id": matched_course["id"] if matched_course else None,
                        "course_name": matched_course["name"] if matched_course else subj,
                        "notes": "",
                    }
                )

            created = db.create_custom_tasks(tasks_to_create)
            created_summaries: list[dict[str, Any]] = []
            for row, pt in zip(created, parsed_tasks):
                tkey = f"custom:{row['id']}"
                task_obj = db.get_task_for_estimate(tkey)
                chash = estimator.compute_content_hash(task_obj) if task_obj else ""
                est_mins = estimator.round_to_human_minutes(pt.get("estimated_minutes") or 30)
                db.upsert_single_estimate(
                    task_id=tkey,
                    estimated_minutes=est_mins,
                    estimate_reason=pt.get("estimate_reason") or "Estimated from your quick-add note.",
                    content_hash=chash,
                    is_manual_estimate=False,
                    estimate_source=pt.get("estimate_source") or "heuristic",
                )
                created_summaries.append(
                    {
                        "id": row["id"],
                        "task_key": tkey,
                        "title": row["title"],
                        "subject": canvas_client.clean_course_name(row["course_name"]) if row["course_name"] else None,
                        "due_at": row["due_at"],
                        "estimated_minutes": est_mins,
                    }
                )

            base_url, _ = canvas_client.get_canvas_config()
            webhook_url, _ = discord_digest.get_discord_config()
            dashboard = db.get_dashboard_data()
            dashboard["canvas_base_url"] = base_url
            dashboard["discord_configured"] = bool(webhook_url)
            self._send_json(
                {
                    "ok": True,
                    "parser_source": parsed_res.get("parser_source", "fallback"),
                    "created": created_summaries,
                    "dashboard": dashboard,
                },
                status=201,
            )
            return

        if path == "/api/tasks":
            tasks_in = body.get("tasks") if isinstance(body.get("tasks"), list) else [body]
            created = db.create_custom_tasks(tasks_in)
            if not created:
                self._send_json({"error": "At least one task with a title is required"}, status=400)
                return
            # Estimate newly created custom tasks (uses Gemini if configured, else instant heuristic)
            for t in created:
                tkey = f"custom:{t['id']}"
                task_obj = db.get_task_for_estimate(tkey)
                if task_obj:
                    res = estimator.estimate_single_task(task_obj, allow_gemini=True)
                    db.upsert_single_estimate(
                        task_id=tkey,
                        estimated_minutes=res["estimated_minutes"],
                        estimate_reason=res["reason"],
                        content_hash=estimator.compute_content_hash(task_obj),
                        is_manual_estimate=False,
                        estimate_source=res["source"],
                    )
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

        if path == "/api/settings":
            if "hide_2026_subjects" in body:
                db.set_hide_2026_subjects(_truthy_param(body.get("hide_2026_subjects")))
            base_url, _ = canvas_client.get_canvas_config()
            webhook_url, _ = discord_digest.get_discord_config()
            dashboard = db.get_dashboard_data()
            dashboard["canvas_base_url"] = base_url
            dashboard["discord_configured"] = bool(webhook_url)
            self._send_json({"ok": True, "dashboard": dashboard})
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

        if path.startswith("/api/tasks/") and path.endswith("/estimate"):
            raw_task_id = urllib.parse.unquote(path[len("/api/tasks/") : -len("/estimate")]).strip("/")
            if not raw_task_id:
                self._send_json({"error": "Task ID is required"}, status=400)
                return
            normalized_id = f"custom:{raw_task_id}" if raw_task_id.isdigit() else raw_task_id
            task_obj = db.get_task_for_estimate(normalized_id)
            if not task_obj:
                self._send_json({"error": "Task not found"}, status=404)
                return

            content_hash = estimator.compute_content_hash(task_obj)
            if _truthy_param(body.get("reset")):
                res = estimator.estimate_single_task(task_obj, allow_gemini=True)
                saved = db.upsert_single_estimate(
                    task_id=normalized_id,
                    estimated_minutes=res["estimated_minutes"],
                    estimate_reason=res["reason"],
                    content_hash=content_hash,
                    is_manual_estimate=False,
                    estimate_source=res["source"],
                )
                self._send_json({"ok": True, "task_id": normalized_id, "estimate": saved})
                return

            if "estimated_minutes" not in body:
                self._send_json({"error": "Provide estimated_minutes or reset: true"}, status=400)
                return

            mins = estimator.round_to_human_minutes(body.get("estimated_minutes"))
            reason = str(body.get("reason") or "Manually adjusted estimate.").strip()
            saved = db.upsert_single_estimate(
                task_id=normalized_id,
                estimated_minutes=mins,
                estimate_reason=reason,
                content_hash=content_hash,
                is_manual_estimate=True,
                estimate_source="manual",
            )
            self._send_json({"ok": True, "task_id": normalized_id, "estimate": saved})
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
            # Refresh cached estimate if content changed and not manually overridden
            tkey = f"custom:{task_id}"
            existing_est = db.get_estimates_map().get(tkey)
            if not (existing_est and existing_est.get("is_manual_estimate")):
                task_obj = db.get_task_for_estimate(tkey)
                if task_obj:
                    new_hash = estimator.compute_content_hash(task_obj)
                    if not existing_est or existing_est.get("content_hash") != new_hash:
                        res = estimator.estimate_single_task(task_obj, allow_gemini=True)
                        db.upsert_single_estimate(
                            task_id=tkey,
                            estimated_minutes=res["estimated_minutes"],
                            estimate_reason=res["reason"],
                            content_hash=new_hash,
                            is_manual_estimate=False,
                            estimate_source=res["source"],
                        )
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
    host = os.environ.get("HOST") or "0.0.0.0"
    server = ThreadingHTTPServer((host, port), CanvasTrackerHandler)
    print(f"Canvas Tracker running on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Canvas Tracker...", flush=True)
        server.server_close()


if __name__ == "__main__":
    run_server()
