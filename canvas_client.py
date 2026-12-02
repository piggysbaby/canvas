import html
from html.parser import HTMLParser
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

ALLOWED_HTML_TAGS = frozenset(
    {
        "p", "br", "strong", "b", "em", "i", "u", "s", "del",
        "code", "pre", "blockquote", "ul", "ol", "li",
        "h1", "h2", "h3", "h4", "h5", "h6", "hr", "a",
        "table", "thead", "tbody", "tr", "th", "td",
        "span", "div", "sub", "sup",
    }
)
VOID_HTML_TAGS = frozenset({"br", "hr"})
DROP_CONTENT_TAGS = frozenset(
    {
        "script", "style", "iframe", "object", "embed", "noscript",
        "svg", "math", "form", "input", "button", "textarea", "select",
        "meta", "link", "head", "title",
    }
)


class _SafeHTMLSanitizer(HTMLParser):
    """Allowlist HTML sanitizer that preserves clean formatting and strips scripts/styles."""

    def __init__(self, base_url: str = ""):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url.rstrip("/")
        self.out: list[str] = []
        self.open_tags: list[str] = []
        self.drop_depth = 0

    def _safe_href(self, raw_href: str) -> str:
        href = raw_href.strip()
        if not href:
            return ""
        # Strip ASCII control characters that could obfuscate schemes
        cleaned = re.sub(r"[\x00-\x1f\x7f]+", "", href)
        if cleaned.startswith("/") and not cleaned.startswith("//") and self.base_url:
            cleaned = f"{self.base_url}{cleaned}"
        parsed = urllib.parse.urlparse(cleaned)
        if parsed.scheme.lower() in ("http", "https", "mailto"):
            return cleaned
        return ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in DROP_CONTENT_TAGS:
            self.drop_depth += 1
            return
        if self.drop_depth > 0 or t not in ALLOWED_HTML_TAGS:
            return

        if t == "a":
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            safe_url = self._safe_href(attr_map.get("href", ""))
            if safe_url:
                escaped_url = html.escape(safe_url, quote=True)
                self.out.append(f'<a href="{escaped_url}" target="_blank" rel="noopener noreferrer">')
                self.open_tags.append("a")
            else:
                self.out.append("<span>")
                self.open_tags.append("span")
            return

        if t in VOID_HTML_TAGS:
            self.out.append(f"<{t}>")
        else:
            self.out.append(f"<{t}>")
            self.open_tags.append(t)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if self.drop_depth > 0:
            return
        if t in VOID_HTML_TAGS:
            self.out.append(f"<{t}>")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in DROP_CONTENT_TAGS:
            if self.drop_depth > 0:
                self.drop_depth -= 1
            return
        if self.drop_depth > 0:
            return
        if t == "a" and "a" not in self.open_tags and self.open_tags and self.open_tags[-1] == "span":
            t = "span"
        if t in self.open_tags:
            while self.open_tags:
                popped = self.open_tags.pop()
                self.out.append(f"</{popped}>")
                if popped == t:
                    break

    def handle_data(self, data: str) -> None:
        if self.drop_depth > 0 or not data:
            return
        self.out.append(html.escape(data, quote=False))

    def get_sanitized(self) -> str:
        while self.open_tags:
            self.out.append(f"</{self.open_tags.pop()}>")
        result = "".join(self.out).strip()
        # Check if there is any non-whitespace visible text left
        visible = html.unescape(TAG_RE.sub(" ", result)).replace("\xa0", " ").strip()
        if not visible:
            return ""
        return result


def sanitize_html(raw: Optional[str], base_url: str = "") -> str:
    if not raw or not isinstance(raw, str):
        return ""
    parser = _SafeHTMLSanitizer(base_url=base_url)
    try:
        parser.feed(raw)
        parser.close()
        return parser.get_sanitized()
    except Exception:
        fallback = clean_html_text(raw, max_len=4000)
        return f"<p>{html.escape(fallback)}</p>" if fallback else ""


def extract_submission_types(raw_types: Any) -> list[str]:
    if not isinstance(raw_types, list):
        return []
    return [str(t).strip() for t in raw_types if t and str(t).strip()]


def extract_rubric(raw_rubric: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_rubric, list):
        return []
    criteria: list[dict[str, Any]] = []
    for idx, crit in enumerate(raw_rubric):
        if not isinstance(crit, dict):
            continue
        desc = (crit.get("description") or "").strip()
        long_desc = (crit.get("long_description") or "").strip()
        if not desc and not long_desc:
            continue
        ratings: list[dict[str, Any]] = []
        for r in crit.get("ratings") or []:
            if not isinstance(r, dict):
                continue
            r_desc = (r.get("description") or "").strip()
            r_long = (r.get("long_description") or "").strip()
            ratings.append(
                {
                    "description": r_desc,
                    "long_description": r_long,
                    "points": r.get("points"),
                }
            )
        criteria.append(
            {
                "id": str(crit.get("id") or idx),
                "description": desc or long_desc,
                "long_description": long_desc if desc else "",
                "points": crit.get("points"),
                "ratings": ratings,
            }
        )
    return criteria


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


def clean_course_name(raw_name: Optional[str]) -> str:
    if not raw_name:
        return ""
    cleaned = str(raw_name).strip()
    cleaned = re.sub(
        r"^(?:20\d{2}\s*[-–:]?\s*)?(?:(?:year|yr)\s*\d{1,2}|stage\s*\d)\s*[-–:]?\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\s*(?:[-–]\s*)?(?:\(?\s*20\d{2}\s*\)?|\bterm\s*\d\b|\bsem(?:ester)?\s*\d\b)\s*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s*(?:[-–]\s*)?\(?\s*20\d{2}\s*\)?\s*$", "", cleaned, flags=re.IGNORECASE)
    cleaned = WS_RE.sub(" ", cleaned).strip()
    return cleaned or str(raw_name).strip()


def extract_latest_submission_comment(submission: Any, max_len: int = 180) -> str:
    if not isinstance(submission, dict):
        return ""
    raw_comments = submission.get("submission_comments")
    if not isinstance(raw_comments, list) or not raw_comments:
        return ""

    student_id = submission.get("user_id")
    valid: list[dict[str, Any]] = []
    for c in raw_comments:
        if not isinstance(c, dict):
            continue
        txt = clean_html_text(c.get("comment"), max_len=max_len)
        if not txt:
            continue
        valid.append(
            {
                "text": txt,
                "author_id": c.get("author_id"),
                "created_at": c.get("created_at") or "",
            }
        )
    if not valid:
        return ""

    # Prefer teacher/grader comments (author_id != student_id) over student's own comments
    teacher_comments = [
        c for c in valid if student_id is None or c["author_id"] != student_id
    ]
    pool = teacher_comments or valid
    pool.sort(key=lambda c: c["created_at"])
    return pool[-1]["text"]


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

    def fetch_submission_comment(self, course_id: str, assignment_id: str) -> str:
        try:
            data, _ = self._request_json(
                f"{self.base_url}/api/v1/courses/{course_id}/assignments/{assignment_id}/submissions/self?include[]=submission_comments"
            )
            return extract_latest_submission_comment(data)
        except Exception:
            return ""

    def sync_all(
        self, overdue_window_days: int = 30
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=overdue_window_days)

        courses = self.fetch_active_courses()
        course_by_id = {c["id"]: c for c in courses}

        items_by_id: dict[str, dict[str, Any]] = {}
        tracked_by_id: dict[str, dict[str, Any]] = {}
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
                        graded_at_iso = to_iso_utc(parse_iso_dt(submission.get("graded_at")))
                        raw_score = submission.get("score")
                        score_val: Optional[float] = None
                        if raw_score is not None:
                            try:
                                score_val = float(raw_score)
                            except (TypeError, ValueError):
                                score_val = None
                        raw_grade = submission.get("grade")
                        grade_str = str(raw_grade).strip() if raw_grade not in (None, "") else ""
                        comment_snippet = extract_latest_submission_comment(submission)

                        aid_str = str(aid)
                        html_url = a.get("html_url") or f"{self.base_url}/courses/{course['id']}/assignments/{aid_str}"

                        # Track every published assignment for diff alerts & Recently Graded
                        grading_type = (a.get("grading_type") or "").strip().lower()
                        tracked_by_id[aid_str] = {
                            "assignment_id": aid_str,
                            "course_id": course["id"],
                            "course_name": course["name"],
                            "short_course_name": clean_course_name(course["name"]),
                            "title": title,
                            "due_at": to_iso_utc(due_dt),
                            "points_possible": a.get("points_possible"),
                            "grading_type": grading_type,
                            "html_url": html_url,
                            "workflow_state": workflow_state,
                            "graded_at": graded_at_iso,
                            "score": score_val,
                            "grade": grade_str,
                            "submission_comment": comment_snippet,
                        }

                        # Keep upcoming assignments, past-30-day assignments, and undated assignments in main timeline
                        if due_dt is not None and due_dt < cutoff:
                            continue

                        seen_assignment_ids.add(aid_str)
                        item_id = f"assignment_{aid_str}"
                        raw_desc = a.get("description")
                        items_by_id[item_id] = {
                            "id": item_id,
                            "canvas_id": aid_str,
                            "item_type": "assignment",
                            "course_id": course["id"],
                            "course_name": course["name"],
                            "title": title,
                            "description": clean_html_text(raw_desc),
                            "description_html": sanitize_html(raw_desc, self.base_url),
                            "due_at": to_iso_utc(due_dt),
                            "lock_at": to_iso_utc(parse_iso_dt(a.get("lock_at"))),
                            "html_url": html_url,
                            "points_possible": a.get("points_possible"),
                            "submission_types": extract_submission_types(a.get("submission_types")),
                            "rubric": extract_rubric(a.get("rubric")),
                            "canvas_submitted": submitted,
                            "submission_state": workflow_state,
                            "graded_at": graded_at_iso,
                            "score": score_val,
                            "grade": grade_str,
                            "submission_comment": comment_snippet,
                        }

        # Enrich the top 4 priority recently graded assignments with teacher submission_comments
        seven_days_ago_iso = to_iso_utc(now - timedelta(days=7)) or ""

        def _is_tier1_graded(t: dict[str, Any]) -> bool:
            ga = t.get("graded_at") or ""
            if not ga or ga < seven_days_ago_iso:
                return False
            gt = (t.get("grading_type") or "").lower()
            grade_low = (t.get("grade") or "").strip().lower()
            if gt == "pass_fail" or grade_low in ("complete", "incomplete"):
                return False
            has_numeric = t.get("score") is not None and (t.get("points_possible") or 0) > 0
            has_letter = bool(grade_low) and grade_low not in ("complete", "incomplete")
            return has_numeric or has_letter or (t.get("score") is not None and gt != "pass_fail")

        graded_all = [t for t in tracked_by_id.values() if t.get("graded_at")]
        tier1 = sorted([t for t in graded_all if _is_tier1_graded(t)], key=lambda t: t["graded_at"], reverse=True)
        tier2 = sorted([t for t in graded_all if not _is_tier1_graded(t)], key=lambda t: t["graded_at"], reverse=True)
        recently_graded_candidates = (tier1 + tier2)[:4]
        need_comments = [
            t for t in recently_graded_candidates if not t.get("submission_comment") and t.get("course_id")
        ]
        if need_comments:
            with ThreadPoolExecutor(max_workers=len(need_comments)) as pool:
                comment_futs = {
                    pool.submit(self.fetch_submission_comment, t["course_id"], t["assignment_id"]): t
                    for t in need_comments
                }
                for fut in as_completed(comment_futs):
                    entry = comment_futs[fut]
                    snippet = fut.result()
                    if snippet:
                        entry["submission_comment"] = snippet
                        item_key = f"assignment_{entry['assignment_id']}"
                        if item_key in items_by_id:
                            items_by_id[item_key]["submission_comment"] = snippet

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
                raw_desc = assignment.get("description") or ev.get("description")
                items_by_id[item_id] = {
                    "id": item_id,
                    "canvas_id": aid_str,
                    "item_type": "assignment",
                    "course_id": cid,
                    "course_name": cname,
                    "title": (assignment.get("name") or ev.get("title") or "Untitled Assignment").strip(),
                    "description": clean_html_text(raw_desc),
                    "description_html": sanitize_html(raw_desc, self.base_url),
                    "due_at": to_iso_utc(due_dt),
                    "lock_at": to_iso_utc(parse_iso_dt(assignment.get("lock_at"))),
                    "html_url": assignment.get("html_url") or ev.get("html_url") or "",
                    "points_possible": assignment.get("points_possible"),
                    "submission_types": extract_submission_types(assignment.get("submission_types")),
                    "rubric": extract_rubric(assignment.get("rubric")),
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
                raw_desc = ev.get("description")
                items_by_id[item_id] = {
                    "id": item_id,
                    "canvas_id": str(ev_id),
                    "item_type": "event",
                    "course_id": cid,
                    "course_name": cname,
                    "title": title,
                    "description": clean_html_text(raw_desc),
                    "description_html": sanitize_html(raw_desc, self.base_url),
                    "due_at": to_iso_utc(due_dt),
                    "lock_at": None,
                    "html_url": ev.get("html_url") or "",
                    "points_possible": None,
                    "submission_types": [],
                    "rubric": [],
                    "canvas_submitted": False,
                    "submission_state": "",
                }

        return courses, list(items_by_id.values()), list(tracked_by_id.values())
