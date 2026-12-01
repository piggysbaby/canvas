import html
import json
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

ENV_PATH = Path(__file__).resolve().parent / ".env"
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
NEXT_LINK_RE = re.compile(r'<([^>]+)>;\s*rel="next"')


def load_env_file(path: Path = ENV_PATH) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    raw = path.read_text(encoding="utf-8-sig")
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
            val = val[1:-1]
        env[key] = val
    return env


def get_canvas_config() -> tuple[str, str]:
    file_env = load_env_file()
    base_url = (os.environ.get("CANVAS_BASE_URL") or file_env.get("CANVAS_BASE_URL") or "").strip().rstrip("/")
    token = (os.environ.get("CANVAS_API_TOKEN") or file_env.get("CANVAS_API_TOKEN") or "").strip()
    return base_url, token


def clean_html_text(raw: Optional[str], max_len: int = 240) -> str:
    if not raw:
        return ""
    text = html.unescape(TAG_RE.sub(" ", raw))
    text = WS_RE.sub(" ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def parse_iso_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def to_iso_utc(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class CanvasError(Exception):
    pass


class CanvasClient:
    def __init__(self, base_url: str, token: str, timeout: int = 20):
        if not base_url or not token:
            raise CanvasError("Missing CANVAS_BASE_URL or CANVAS_API_TOKEN in .env")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.ssl_context = ssl.create_default_context()

    def _request_json(self, url: str) -> tuple[Any, str]:
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/json",
                "User-Agent": "CanvasTrackerLocal/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.ssl_context) as resp:
                body = resp.read().decode("utf-8")
                link_header = resp.headers.get("Link", "")
                return json.loads(body), link_header
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8")[:200]
            except Exception:
                pass
            if e.code == 401:
                raise CanvasError("Canvas rejected the API token (401 Unauthorized). Check CANVAS_API_TOKEN in .env.")
            raise CanvasError(f"Canvas API HTTP {e.code} for {url}: {detail}")
        except urllib.error.URLError as e:
            raise CanvasError(f"Could not reach Canvas ({self.base_url}): {e.reason}")
        except Exception as e:
            raise CanvasError(f"Canvas request failed: {e}")

    def get_paginated(self, path: str, max_pages: int = 6) -> list[Any]:
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        results: list[Any] = []
        pages = 0
        while url and pages < max_pages:
            data, link_header = self._request_json(url)
            pages += 1
            if isinstance(data, list):
                results.extend(data)
            else:
                results.append(data)
                break
            match = NEXT_LINK_RE.search(link_header or "")
            url = match.group(1) if match else ""
        return results

    def fetch_active_courses(self) -> list[dict[str, Any]]:
        raw_courses = self.get_paginated("/api/v1/courses?enrollment_state=active&per_page=100", max_pages=4)
        courses: list[dict[str, Any]] = []
        for c in raw_courses:
            if not isinstance(c, dict):
                continue
            if c.get("access_restricted_by_date"):
                continue
            name = (c.get("name") or "").strip()
            cid = c.get("id")
            if not name or cid is None:
                continue
            courses.append(
                {
                    "id": str(cid),
                    "name": name,
                    "course_code": (c.get("course_code") or "").strip(),
                }
            )
        return courses

    def fetch_upcoming_events(self) -> list[dict[str, Any]]:
        try:
            raw = self.get_paginated("/api/v1/users/self/upcoming_events?per_page=100", max_pages=3)
            return [e for e in raw if isinstance(e, dict)]
        except CanvasError:
            return []

    def fetch_course_assignments(self, course: dict[str, Any]) -> list[dict[str, Any]]:
        cid = course["id"]
        try:
            raw = self.get_paginated(
                f"/api/v1/courses/{cid}/assignments?include[]=submission&per_page=100&order_by=due_at",
                max_pages=5,
            )
            return [a for a in raw if isinstance(a, dict)]
        except CanvasError:
            return []

    def sync_all(self, overdue_window_days: int = 30) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=overdue_window_days)

        courses = self.fetch_active_courses()
        course_by_id = {c["id"]: c for c in courses}

        items_by_id: dict[str, dict[str, Any]] = {}
        seen_assignment_ids: set[str] = set()

        # Fetch course assignments concurrently for fast sync
        if courses:
            with ThreadPoolExecutor(max_workers=min(8, len(courses))) as pool:
                future_map = {
                    pool.submit(self.fetch_course_assignments, course): course
                    for course in courses
                }
                for fut in as_completed(future_map):
                    course = future_map[fut]
                    assignments = fut.result()
                    for a in assignments:
                        if a.get("published") is False:
                            continue
                        aid = a.get("id")
                        title = (a.get("name") or "").strip()
                        if aid is None or not title:
                            continue

                        due_dt = parse_iso_dt(a.get("due_at"))
                        submission = a.get("submission") or {}
                        workflow_state = (submission.get("workflow_state") or "").lower()
                        submitted = bool(
                            submission.get("submitted_at")
                            or workflow_state in ("submitted", "graded", "pending_review")
                        )

                        # Keep upcoming assignments, past-30-day assignments, and undated assignments
                        if due_dt is not None and due_dt < cutoff:
                            continue

                        aid_str = str(aid)
                        seen_assignment_ids.add(aid_str)
                        item_id = f"assignment_{aid_str}"
                        items_by_id[item_id] = {
                            "id": item_id,
                            "canvas_id": aid_str,
                            "item_type": "assignment",
                            "course_id": course["id"],
                            "course_name": course["name"],
                            "title": title,
                            "description": clean_html_text(a.get("description")),
                            "due_at": to_iso_utc(due_dt),
                            "html_url": a.get("html_url") or f"{self.base_url}/courses/{course['id']}/assignments/{aid_str}",
                            "points_possible": a.get("points_possible"),
                            "canvas_submitted": submitted,
                            "submission_state": workflow_state,
                        }

        # Merge upcoming_events (catches calendar events or assignments not in the active list)
        upcoming_events = self.fetch_upcoming_events()
        for ev in upcoming_events:
            assignment = ev.get("assignment") if isinstance(ev.get("assignment"), dict) else None
            if assignment and assignment.get("id") is not None:
                aid_str = str(assignment["id"])
                if aid_str in seen_assignment_ids:
                    continue
                ctx_code = ev.get("context_code") or ""
                cid = str(assignment.get("course_id") or (ctx_code.split("_", 1)[1] if ctx_code.startswith("course_") else "")) or None
                cname = (
                    course_by_id[cid]["name"]
                    if cid and cid in course_by_id
                    else (ev.get("context_name") or "")
                )
                due_dt = parse_iso_dt(assignment.get("due_at") or ev.get("end_at") or ev.get("start_at"))
                if due_dt is not None and due_dt < cutoff:
                    continue
                item_id = f"assignment_{aid_str}"
                items_by_id[item_id] = {
                    "id": item_id,
                    "canvas_id": aid_str,
                    "item_type": "assignment",
                    "course_id": cid,
                    "course_name": cname,
                    "title": (assignment.get("name") or ev.get("title") or "Untitled Assignment").strip(),
                    "description": clean_html_text(assignment.get("description") or ev.get("description")),
                    "due_at": to_iso_utc(due_dt),
                    "html_url": assignment.get("html_url") or ev.get("html_url") or "",
                    "points_possible": assignment.get("points_possible"),
                    "canvas_submitted": False,
                    "submission_state": "",
                }
            else:
                ev_id = ev.get("id")
                title = (ev.get("title") or "").strip()
                if ev_id is None or not title:
                    continue
                due_dt = parse_iso_dt(ev.get("end_at") or ev.get("start_at"))
                if due_dt is not None and due_dt < cutoff:
                    continue
                ctx_code = ev.get("context_code") or ""
                cid = ctx_code.split("_", 1)[1] if ctx_code.startswith("course_") else None
                cname = (
                    course_by_id[cid]["name"]
                    if cid and cid in course_by_id
                    else (ev.get("context_name") or "")
                )
                item_id = f"event_{ev_id}"
                items_by_id[item_id] = {
                    "id": item_id,
                    "canvas_id": str(ev_id),
                    "item_type": "event",
                    "course_id": cid,
                    "course_name": cname,
                    "title": title,
                    "description": clean_html_text(ev.get("description")),
                    "due_at": to_iso_utc(due_dt),
                    "html_url": ev.get("html_url") or "",
                    "points_possible": None,
                    "canvas_submitted": False,
                    "submission_state": "",
                }

        return courses, list(items_by_id.values())
