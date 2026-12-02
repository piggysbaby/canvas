import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import canvas_client

YEAR_2026_NAME_RE = re.compile(r"\b2026\b")
YEAR_2027_NAME_RE = re.compile(r"\b2027\b")
CODE_26_RE = re.compile(r"(?:^|\s|[-_])26$")


def is_2026_course(name: Optional[str], course_code: Optional[str] = "") -> bool:
    n = str(name or "")
    c = str(course_code or "")
    if YEAR_2027_NAME_RE.search(n):
        return False
    if YEAR_2026_NAME_RE.search(n):
        return True
    if CODE_26_RE.search(c.strip()):
        return True
    return False


def get_hide_2026_subjects() -> bool:
    val = get_meta_map().get("hide_2026_subjects")
    if val is None or val == "":
        return True  # Default ON: show only active 2027 subjects
    return str(val).strip().lower() not in ("0", "false", "no", "off")


def set_hide_2026_subjects(enabled: bool) -> None:
    set_meta("hide_2026_subjects", "1" if enabled else "0")

DB_PATH = Path(os.environ.get("DB_PATH") or (Path(__file__).resolve().parent / "canvas_tracker.db"))

COURSE_PALETTE = [
    "#2563eb",  # Royal Blue
    "#7c3aed",  # Violet
    "#0891b2",  # Cyan
    "#059669",  # Emerald
    "#d97706",  # Amber
    "#db2777",  # Pink
    "#4f46e5",  # Indigo
    "#0d9488",  # Teal
    "#ea580c",  # Orange
    "#9333ea",  # Purple
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def course_color(course_id: str) -> str:
    total = sum(ord(ch) * (idx + 1) for idx, ch in enumerate(str(course_id)))
    return COURSE_PALETTE[total % len(COURSE_PALETTE)]


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS courses (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                course_code TEXT DEFAULT '',
                color TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS canvas_items (
                id TEXT PRIMARY KEY,
                canvas_id TEXT NOT NULL,
                item_type TEXT NOT NULL,
                course_id TEXT,
                course_name TEXT DEFAULT '',
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                description_html TEXT DEFAULT '',
                due_at TEXT,
                lock_at TEXT,
                html_url TEXT DEFAULT '',
                points_possible REAL,
                submission_types_json TEXT DEFAULT '[]',
                rubric_json TEXT DEFAULT '[]',
                canvas_submitted INTEGER NOT NULL DEFAULT 0,
                submission_state TEXT DEFAULT '',
                local_completed INTEGER,
                muted INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS custom_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                notes TEXT DEFAULT '',
                due_at TEXT,
                course_id TEXT,
                course_name TEXT DEFAULT '',
                completed INTEGER NOT NULL DEFAULT 0,
                muted INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_key TEXT NOT NULL,
                alert_type TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                due_at TEXT,
                created_at TEXT NOT NULL,
                read_at TEXT,
                dismissed INTEGER NOT NULL DEFAULT 0,
                UNIQUE(task_key, alert_type)
            );

            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );

            CREATE TABLE IF NOT EXISTS seen_assignments (
                assignment_id TEXT PRIMARY KEY,
                course_id TEXT,
                course_name TEXT DEFAULT '',
                title TEXT NOT NULL,
                due_at TEXT,
                points_possible REAL,
                grading_type TEXT DEFAULT '',
                html_url TEXT DEFAULT '',
                workflow_state TEXT DEFAULT '',
                graded_at TEXT,
                score REAL,
                grade TEXT DEFAULT '',
                submission_comment TEXT DEFAULT '',
                first_seen_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS task_estimates (
                task_id TEXT PRIMARY KEY,
                estimated_minutes INTEGER NOT NULL,
                estimate_reason TEXT DEFAULT '',
                content_hash TEXT DEFAULT '',
                is_manual_estimate INTEGER NOT NULL DEFAULT 0,
                estimate_source TEXT DEFAULT 'heuristic',
                updated_at TEXT NOT NULL
            );
            """
        )

        # Additive migration for existing databases missing enriched Canvas columns
        existing_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(canvas_items)").fetchall()
        }
        migrations = [
            ("description_html", "TEXT DEFAULT ''"),
            ("lock_at", "TEXT"),
            ("submission_types_json", "TEXT DEFAULT '[]'"),
            ("rubric_json", "TEXT DEFAULT '[]'"),
            ("graded_at", "TEXT"),
            ("score", "REAL"),
            ("grade", "TEXT DEFAULT ''"),
            ("submission_comment", "TEXT DEFAULT ''"),
        ]
        for col_name, col_def in migrations:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE canvas_items ADD COLUMN {col_name} {col_def}")

        seen_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(seen_assignments)").fetchall()
        }
        if "grading_type" not in seen_cols:
            conn.execute("ALTER TABLE seen_assignments ADD COLUMN grading_type TEXT DEFAULT ''")


def set_meta(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO app_meta (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def get_meta_map() -> dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM app_meta").fetchall()
    return {row["key"]: row["value"] for row in rows}


def upsert_canvas_sync(courses: list[dict[str, Any]], items: list[dict[str, Any]]) -> dict[str, int]:
    now = utc_now_iso()
    with get_conn() as conn:
        existing_courses = {
            row["id"]: row["color"]
            for row in conn.execute("SELECT id, color FROM courses").fetchall()
        }
        active_course_ids = []
        for c in courses:
            cid = str(c["id"])
            active_course_ids.append(cid)
            color = existing_courses.get(cid) or course_color(cid)
            conn.execute(
                """
                INSERT INTO courses (id, name, course_code, color, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    course_code = excluded.course_code,
                    updated_at = excluded.updated_at
                """,
                (cid, c["name"], c.get("course_code", ""), color, now),
            )

        if active_course_ids:
            placeholders = ",".join("?" for _ in active_course_ids)
            conn.execute(f"DELETE FROM courses WHERE id NOT IN ({placeholders})", active_course_ids)
        else:
            conn.execute("DELETE FROM courses")

        synced_item_ids = []
        for item in items:
            iid = str(item["id"])
            synced_item_ids.append(iid)
            # Check if due_at changed so reminders can re-trigger if teacher rescheduled
            prev = conn.execute(
                "SELECT due_at FROM canvas_items WHERE id = ?", (iid,)
            ).fetchone()
            if prev and prev["due_at"] != item.get("due_at"):
                conn.execute(
                    "DELETE FROM notifications WHERE task_key = ? AND alert_type IN ('24h', '1h', 'overdue')",
                    (f"canvas:{iid}",),
                )

            conn.execute(
                """
                INSERT INTO canvas_items (
                    id, canvas_id, item_type, course_id, course_name, title,
                    description, description_html, due_at, lock_at, html_url,
                    points_possible, submission_types_json, rubric_json,
                    canvas_submitted, submission_state, graded_at, score,
                    grade, submission_comment, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    canvas_id = excluded.canvas_id,
                    item_type = excluded.item_type,
                    course_id = excluded.course_id,
                    course_name = excluded.course_name,
                    title = excluded.title,
                    description = excluded.description,
                    description_html = excluded.description_html,
                    due_at = excluded.due_at,
                    lock_at = excluded.lock_at,
                    html_url = excluded.html_url,
                    points_possible = excluded.points_possible,
                    submission_types_json = excluded.submission_types_json,
                    rubric_json = excluded.rubric_json,
                    canvas_submitted = excluded.canvas_submitted,
                    submission_state = excluded.submission_state,
                    graded_at = excluded.graded_at,
                    score = excluded.score,
                    grade = excluded.grade,
                    submission_comment = excluded.submission_comment,
                    updated_at = excluded.updated_at
                """,
                (
                    iid,
                    str(item["canvas_id"]),
                    item["item_type"],
                    str(item["course_id"]) if item.get("course_id") is not None else None,
                    item.get("course_name", ""),
                    item["title"],
                    item.get("description", ""),
                    item.get("description_html", ""),
                    item.get("due_at"),
                    item.get("lock_at"),
                    item.get("html_url", ""),
                    item.get("points_possible"),
                    json.dumps(item.get("submission_types") or [], ensure_ascii=False),
                    json.dumps(item.get("rubric") or [], ensure_ascii=False),
                    1 if item.get("canvas_submitted") else 0,
                    item.get("submission_state", ""),
                    item.get("graded_at"),
                    item.get("score"),
                    item.get("grade", ""),
                    item.get("submission_comment", ""),
                    now,
                ),
            )

        if synced_item_ids:
            placeholders = ",".join("?" for _ in synced_item_ids)
            conn.execute(f"DELETE FROM canvas_items WHERE id NOT IN ({placeholders})", synced_item_ids)
        else:
            conn.execute("DELETE FROM canvas_items")

    return {"courses": len(courses), "items": len(items)}


def reconcile_seen_assignments(
    tracked_assignments: list[dict[str, Any]],
    dry_run: bool = False,
) -> dict[str, Any]:
    """Compare live Canvas assignments against SQLite seen_assignments.

    Cold-start protection: if seen_assignments is empty, silently record all
    current assignments & graded states as baseline without emitting alerts.
    """
    now = utc_now_iso()
    new_assignments: list[dict[str, Any]] = []
    new_grades: list[dict[str, Any]] = []

    with get_conn() as conn:
        existing_rows = {
            row["assignment_id"]: dict(row)
            for row in conn.execute("SELECT * FROM seen_assignments").fetchall()
        }

        is_cold_start = len(existing_rows) == 0

        if not is_cold_start:
            for a in tracked_assignments:
                aid = str(a["assignment_id"])
                prev = existing_rows.get(aid)
                if prev is None:
                    new_assignments.append(a)
                    # If brand-new assignment already comes with a released grade, also note it?
                    # Keep brand-new separate so we don't double-ping for the same new item unless graded later.
                    continue

                now_graded_at = a.get("graded_at")
                now_score = a.get("score")
                now_grade = (a.get("grade") or "").strip()
                now_state = (a.get("workflow_state") or "").lower()

                prev_graded_at = prev.get("graded_at")
                prev_score = prev.get("score")
                prev_grade = (prev.get("grade") or "").strip()
                prev_state = (prev.get("workflow_state") or "").lower()

                now_is_graded = bool(
                    now_graded_at
                    or now_state == "graded"
                    or now_score is not None
                    or now_grade != ""
                )
                was_graded = bool(
                    prev_graded_at
                    or prev_state == "graded"
                    or prev_score is not None
                    or prev_grade != ""
                )

                graded_at_changed = bool(now_graded_at and now_graded_at != prev_graded_at)
                score_changed = now_score is not None and now_score != prev_score
                grade_changed = bool(now_grade and now_grade != prev_grade)

                if now_is_graded and (not was_graded or graded_at_changed or score_changed or grade_changed):
                    new_grades.append(a)

        if not dry_run:
            for a in tracked_assignments:
                aid = str(a["assignment_id"])
                conn.execute(
                    """
                    INSERT INTO seen_assignments (
                        assignment_id, course_id, course_name, title, due_at,
                        points_possible, grading_type, html_url, workflow_state,
                        graded_at, score, grade, submission_comment, first_seen_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(assignment_id) DO UPDATE SET
                        course_id = excluded.course_id,
                        course_name = excluded.course_name,
                        title = excluded.title,
                        due_at = excluded.due_at,
                        points_possible = excluded.points_possible,
                        grading_type = excluded.grading_type,
                        html_url = excluded.html_url,
                        workflow_state = excluded.workflow_state,
                        graded_at = excluded.graded_at,
                        score = excluded.score,
                        grade = excluded.grade,
                        submission_comment = CASE
                            WHEN excluded.submission_comment != '' THEN excluded.submission_comment
                            ELSE seen_assignments.submission_comment
                        END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        aid,
                        str(a["course_id"]) if a.get("course_id") is not None else None,
                        a.get("course_name", ""),
                        a.get("title", ""),
                        a.get("due_at"),
                        a.get("points_possible"),
                        (a.get("grading_type") or "").strip().lower(),
                        a.get("html_url", ""),
                        a.get("workflow_state", ""),
                        a.get("graded_at"),
                        a.get("score"),
                        a.get("grade", ""),
                        a.get("submission_comment", ""),
                        now,
                        now,
                    ),
                )

    return {
        "baseline_initialized": is_cold_start,
        "new_assignments": [] if is_cold_start else new_assignments,
        "new_grades": [] if is_cold_start else new_grades,
    }


def get_estimates_map() -> dict[str, dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM task_estimates").fetchall()
    return {
        row["task_id"]: {
            "task_id": row["task_id"],
            "estimated_minutes": int(row["estimated_minutes"]),
            "estimate_reason": row["estimate_reason"] or "",
            "content_hash": row["content_hash"] or "",
            "is_manual_estimate": bool(row["is_manual_estimate"]),
            "estimate_source": row["estimate_source"] or "heuristic",
            "updated_at": row["updated_at"],
        }
        for row in rows
    }


def upsert_task_estimates(records: list[dict[str, Any]]) -> None:
    if not records:
        return
    now = utc_now_iso()
    with get_conn() as conn:
        for rec in records:
            conn.execute(
                """
                INSERT INTO task_estimates (
                    task_id, estimated_minutes, estimate_reason, content_hash,
                    is_manual_estimate, estimate_source, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    estimated_minutes = excluded.estimated_minutes,
                    estimate_reason = excluded.estimate_reason,
                    content_hash = excluded.content_hash,
                    is_manual_estimate = excluded.is_manual_estimate,
                    estimate_source = excluded.estimate_source,
                    updated_at = excluded.updated_at
                """,
                (
                    str(rec["task_id"]),
                    int(rec["estimated_minutes"]),
                    str(rec.get("estimate_reason") or ""),
                    str(rec.get("content_hash") or ""),
                    1 if rec.get("is_manual_estimate") else 0,
                    str(rec.get("estimate_source") or "heuristic"),
                    now,
                ),
            )


def upsert_single_estimate(
    task_id: str,
    estimated_minutes: int,
    estimate_reason: str,
    content_hash: str,
    is_manual_estimate: bool,
    estimate_source: str,
) -> dict[str, Any]:
    rec = {
        "task_id": task_id,
        "estimated_minutes": int(estimated_minutes),
        "estimate_reason": estimate_reason,
        "content_hash": content_hash,
        "is_manual_estimate": bool(is_manual_estimate),
        "estimate_source": estimate_source,
    }
    upsert_task_estimates([rec])
    return rec


def get_task_for_estimate(task_id: str) -> Optional[dict[str, Any]]:
    """Lookup a Canvas item or custom task by task_key (canvas:... or custom:...)."""
    normalized = task_id.strip()
    if normalized.isdigit():
        normalized = f"custom:{normalized}"

    with get_conn() as conn:
        course_names = {
            r["id"]: r["name"]
            for r in conn.execute("SELECT id, name FROM courses").fetchall()
        }
        if normalized.startswith("canvas:"):
            cid_item = normalized[len("canvas:") :]
            row = conn.execute("SELECT * FROM canvas_items WHERE id = ?", (cid_item,)).fetchone()
            if not row:
                return None
            try:
                sub_types = json.loads(row["submission_types_json"] or "[]")
            except Exception:
                sub_types = []
            cid = row["course_id"]
            return {
                "task_key": normalized,
                "id": row["id"],
                "source": "canvas",
                "course_name": row["course_name"] or (course_names.get(cid, "") if cid else ""),
                "title": row["title"],
                "notes": row["description"] or "",
                "description_html": row["description_html"] or "",
                "points_possible": row["points_possible"],
                "submission_types": sub_types if isinstance(sub_types, list) else [],
            }

        if normalized.startswith("custom:"):
            raw_num = normalized[len("custom:") :]
            if not raw_num.isdigit():
                return None
            row = conn.execute("SELECT * FROM custom_tasks WHERE id = ?", (int(raw_num),)).fetchone()
            if not row:
                return None
            cid = row["course_id"]
            return {
                "task_key": normalized,
                "id": row["id"],
                "source": "custom",
                "course_name": (course_names.get(cid) if cid and cid in course_names else row["course_name"]) or "",
                "title": row["title"],
                "notes": row["notes"] or "",
                "description_html": "",
                "points_possible": None,
                "submission_types": [],
            }
    return None


def get_recently_graded(limit: int = 4, hide_2026: Optional[bool] = None) -> list[dict[str, Any]]:
    if hide_2026 is None:
        hide_2026 = get_hide_2026_subjects()
    with get_conn() as conn:
        course_rows = conn.execute("SELECT id, name, course_code, color FROM courses").fetchall()
        color_by_course = {r["id"]: r["color"] for r in course_rows}
        hidden_course_ids = {
            r["id"] for r in course_rows if hide_2026 and is_2026_course(r["name"], r["course_code"])
        }
        rows = conn.execute(
            """
            SELECT assignment_id, course_id, course_name, title, points_possible,
                   grading_type, html_url, graded_at, score, grade, submission_comment
            FROM seen_assignments
            WHERE graded_at IS NOT NULL
              AND (score IS NOT NULL OR COALESCE(grade, '') != '')
            ORDER BY graded_at DESC
            """
        ).fetchall()

    cutoff_7d = datetime.now(timezone.utc) - timedelta(days=7)
    tier1: list[dict[str, Any]] = []
    tier2: list[dict[str, Any]] = []

    for r in rows:
        cid = r["course_id"]
        cname = r["course_name"] or ""
        if hide_2026 and ((cid and cid in hidden_course_ids) or is_2026_course(cname)):
            continue
        gtype = (r["grading_type"] or "").strip().lower()
        grade_str = (r["grade"] or "").strip()
        grade_low = grade_str.lower()
        score_val = r["score"]
        pts_val = r["points_possible"]
        graded_dt = canvas_client.parse_iso_dt(r["graded_at"])

        entry = {
            "id": r["assignment_id"],
            "course_id": cid,
            "course_name": cname,
            "short_course_name": canvas_client.clean_course_name(cname),
            "course_color": color_by_course.get(cid, "#2563EB") if cid else "#2563EB",
            "title": r["title"],
            "score": score_val,
            "points_possible": pts_val,
            "grading_type": gtype,
            "grade": grade_str,
            "graded_at": r["graded_at"],
            "html_url": r["html_url"] or "",
            "submission_comment": r["submission_comment"] or "",
        }

        is_pass_fail = (
            gtype == "pass_fail"
            or grade_low in ("complete", "incomplete")
            or (gtype == "" and score_val == 0.0 and (pts_val is None or pts_val == 0.0) and grade_low in ("", "complete", "incomplete"))
        )
        has_real_score_or_grade = (
            score_val is not None or bool(grade_str)
        ) and not is_pass_fail

        if graded_dt is not None and graded_dt >= cutoff_7d and has_real_score_or_grade:
            tier1.append(entry)
        else:
            tier2.append(entry)

    # Tier 1 (recent 7d numeric/letter/percentage grades) first, backfilled by Tier 2
    return (tier1 + tier2)[:limit]


def get_dashboard_data() -> dict[str, Any]:
    with get_conn() as conn:
        course_rows = conn.execute(
            "SELECT id, name, course_code, color, updated_at FROM courses ORDER BY name COLLATE NOCASE"
        ).fetchall()
        courses = [dict(r) for r in course_rows]
        color_by_course = {c["id"]: c["color"] for c in courses}
        name_by_course = {c["id"]: c["name"] for c in courses}

        canvas_rows = conn.execute(
            """
            SELECT * FROM canvas_items
            ORDER BY CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at ASC
            """
        ).fetchall()

        custom_rows = conn.execute(
            """
            SELECT * FROM custom_tasks
            ORDER BY CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at ASC, id DESC
            """
        ).fetchall()

        notif_rows = conn.execute(
            """
            SELECT id, task_key, alert_type, title, message, due_at, created_at, read_at
            FROM notifications
            WHERE dismissed = 0
            ORDER BY created_at DESC, id DESC
            LIMIT 100
            """
        ).fetchall()

        fired_rows = conn.execute(
            "SELECT task_key, alert_type FROM notifications WHERE alert_type IN ('24h', '1h', 'overdue')"
        ).fetchall()

        meta = {
            r["key"]: r["value"]
            for r in conn.execute("SELECT key, value FROM app_meta").fetchall()
        }

        estimate_rows = conn.execute("SELECT * FROM task_estimates").fetchall()

    estimates_by_id = {
        r["task_id"]: {
            "estimated_minutes": int(r["estimated_minutes"]),
            "estimate_reason": r["estimate_reason"] or "",
            "content_hash": r["content_hash"] or "",
            "is_manual_estimate": bool(r["is_manual_estimate"]),
            "estimate_source": r["estimate_source"] or "heuristic",
        }
        for r in estimate_rows
    }

    raw_hide_2026 = meta.get("hide_2026_subjects")
    hide_2026 = True if (raw_hide_2026 is None or raw_hide_2026 == "") else str(raw_hide_2026).strip().lower() not in ("0", "false", "no", "off")
    hidden_2026_ids = {
        c["id"] for c in courses if is_2026_course(c["name"], c.get("course_code", ""))
    }
    hidden_2026_count = len(hidden_2026_ids)
    visible_courses = [c for c in courses if not (hide_2026 and c["id"] in hidden_2026_ids)]

    items: list[dict[str, Any]] = []
    for r in canvas_rows:
        cid = r["course_id"]
        cname = r["course_name"] or (name_by_course.get(cid, "") if cid else "")
        if hide_2026 and ((cid and cid in hidden_2026_ids) or is_2026_course(cname)):
            continue
        local_override = r["local_completed"]
        completed = bool(r["canvas_submitted"]) if local_override is None else bool(local_override)
        try:
            sub_types = json.loads(r["submission_types_json"] or "[]")
            if not isinstance(sub_types, list):
                sub_types = []
        except Exception:
            sub_types = []
        try:
            rubric = json.loads(r["rubric_json"] or "[]")
            if not isinstance(rubric, list):
                rubric = []
        except Exception:
            rubric = []

        items.append(
            {
                "task_key": f"canvas:{r['id']}",
                "id": r["id"],
                "source": "canvas",
                "item_type": r["item_type"],
                "course_id": cid,
                "course_name": r["course_name"] or (name_by_course.get(cid, "") if cid else ""),
                "course_color": color_by_course.get(cid, "#2563eb") if cid else "#2563eb",
                "title": r["title"],
                "notes": r["description"] or "",
                "description_html": r["description_html"] or "",
                "due_at": r["due_at"],
                "lock_at": r["lock_at"],
                "html_url": r["html_url"] or "",
                "points_possible": r["points_possible"],
                "submission_types": sub_types,
                "rubric": rubric,
                "canvas_submitted": bool(r["canvas_submitted"]),
                "submission_state": r["submission_state"] or "",
                "local_completed": None if local_override is None else bool(local_override),
                "completed": completed,
                "muted": bool(r["muted"]),
            }
        )

    for r in custom_rows:
        cid = r["course_id"]
        items.append(
            {
                "task_key": f"custom:{r['id']}",
                "id": r["id"],
                "source": "custom",
                "item_type": "custom",
                "course_id": cid,
                "course_name": (name_by_course.get(cid) if cid and cid in name_by_course else r["course_name"]) or "",
                "course_color": color_by_course.get(cid, "#7c3aed") if cid else "#7c3aed",
                "title": r["title"],
                "notes": r["notes"] or "",
                "description_html": "",
                "due_at": r["due_at"],
                "lock_at": None,
                "html_url": "",
                "points_possible": None,
                "submission_types": [],
                "rubric": [],
                "canvas_submitted": False,
                "submission_state": "",
                "local_completed": None,
                "completed": bool(r["completed"]),
                "muted": bool(r["muted"]),
                "created_at": r["created_at"],
            }
        )

    # Attach cached time estimates (backfilling active uncached items with fast heuristic)
    import estimator as _estimator

    backfill_records: list[dict[str, Any]] = []
    for item in items:
        tkey = item["task_key"]
        est = estimates_by_id.get(tkey)
        if est is None and not item.get("completed"):
            h = _estimator.heuristic_estimate(item)
            chash = _estimator.compute_content_hash(item)
            est = {
                "estimated_minutes": h["estimated_minutes"],
                "estimate_reason": h["reason"],
                "content_hash": chash,
                "is_manual_estimate": False,
                "estimate_source": "heuristic",
            }
            backfill_records.append({"task_id": tkey, **est})
        if est is not None:
            item["estimated_minutes"] = est["estimated_minutes"]
            item["estimate_reason"] = est["estimate_reason"]
            item["is_manual_estimate"] = est["is_manual_estimate"]
            item["estimate_source"] = est["estimate_source"]
        else:
            item["estimated_minutes"] = None
            item["estimate_reason"] = ""
            item["is_manual_estimate"] = False
            item["estimate_source"] = ""

    if backfill_records:
        upsert_task_estimates(backfill_records)

    notifications = [dict(r) for r in notif_rows]
    fired_alerts = [f"{r['task_key']}|{r['alert_type']}" for r in fired_rows]
    unread_count = sum(1 for n in notifications if not n["read_at"])
    recently_graded = get_recently_graded(limit=4, hide_2026=hide_2026)

    return {
        "courses": visible_courses,
        "items": items,
        "recently_graded": recently_graded,
        "notifications": notifications,
        "unread_count": unread_count,
        "fired_alerts": fired_alerts,
        "hide_2026_subjects": hide_2026,
        "hidden_2026_count": hidden_2026_count,
        "meta": meta,
    }


def create_custom_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    now = utc_now_iso()
    created: list[dict[str, Any]] = []
    with get_conn() as conn:
        course_names = {
            r["id"]: r["name"]
            for r in conn.execute("SELECT id, name FROM courses").fetchall()
        }
        for t in tasks:
            title = (t.get("title") or "").strip()
            if not title:
                continue
            cid = t.get("course_id")
            cid_str = str(cid).strip() if cid not in (None, "") else None
            cname = (t.get("course_name") or "").strip()
            if cid_str and cid_str in course_names:
                cname = course_names[cid_str]
            notes = (t.get("notes") or "").strip()
            due_at = t.get("due_at") or None
            cur = conn.execute(
                """
                INSERT INTO custom_tasks (title, notes, due_at, course_id, course_name, completed, muted, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?)
                """,
                (title, notes, due_at, cid_str, cname, now, now),
            )
            row = conn.execute("SELECT * FROM custom_tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
            created.append(dict(row))
    return created


def update_custom_task(task_id: int, updates: dict[str, Any]) -> Optional[dict[str, Any]]:
    now = utc_now_iso()
    with get_conn() as conn:
        existing = conn.execute("SELECT * FROM custom_tasks WHERE id = ?", (task_id,)).fetchone()
        if not existing:
            return None

        title = updates["title"].strip() if "title" in updates and isinstance(updates["title"], str) else existing["title"]
        notes = updates["notes"].strip() if "notes" in updates and isinstance(updates["notes"], str) else existing["notes"]
        due_at = updates["due_at"] if "due_at" in updates else existing["due_at"]
        if due_at == "":
            due_at = None

        course_id = existing["course_id"]
        course_name = existing["course_name"]
        if "course_id" in updates:
            raw_cid = updates["course_id"]
            course_id = str(raw_cid).strip() if raw_cid not in (None, "") else None
            if course_id:
                crow = conn.execute("SELECT name FROM courses WHERE id = ?", (course_id,)).fetchone()
                course_name = crow["name"] if crow else (updates.get("course_name") or "")
            else:
                course_name = (updates.get("course_name") or "").strip()
        elif "course_name" in updates:
            course_name = (updates["course_name"] or "").strip()

        completed = (
            (1 if updates["completed"] else 0)
            if "completed" in updates
            else existing["completed"]
        )
        muted = (
            (1 if updates["muted"] else 0)
            if "muted" in updates
            else existing["muted"]
        )

        # If due date changed, reset fired reminders so new ones can fire
        if due_at != existing["due_at"]:
            conn.execute(
                "DELETE FROM notifications WHERE task_key = ? AND alert_type IN ('24h', '1h', 'overdue')",
                (f"custom:{task_id}",),
            )

        conn.execute(
            """
            UPDATE custom_tasks
            SET title = ?, notes = ?, due_at = ?, course_id = ?, course_name = ?,
                completed = ?, muted = ?, updated_at = ?
            WHERE id = ?
            """,
            (title, notes, due_at, course_id, course_name, completed, muted, now, task_id),
        )
        row = conn.execute("SELECT * FROM custom_tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row)


def delete_custom_task(task_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM custom_tasks WHERE id = ?", (task_id,))
        conn.execute("DELETE FROM notifications WHERE task_key = ?", (f"custom:{task_id}",))
        conn.execute("DELETE FROM task_estimates WHERE task_id = ?", (f"custom:{task_id}",))
        return cur.rowcount > 0


def update_canvas_item(item_id: str, updates: dict[str, Any]) -> Optional[dict[str, Any]]:
    now = utc_now_iso()
    with get_conn() as conn:
        existing = conn.execute("SELECT * FROM canvas_items WHERE id = ?", (item_id,)).fetchone()
        if not existing:
            return None

        local_completed = existing["local_completed"]
        if "completed" in updates:
            val = updates["completed"]
            if val is None:
                local_completed = None
            else:
                desired = 1 if val else 0
                # If matching Canvas state, store None so future Canvas updates still flow
                local_completed = None if desired == existing["canvas_submitted"] else desired
        elif "local_completed" in updates:
            val = updates["local_completed"]
            local_completed = None if val is None else (1 if val else 0)

        muted = (
            (1 if updates["muted"] else 0)
            if "muted" in updates
            else existing["muted"]
        )

        conn.execute(
            """
            UPDATE canvas_items
            SET local_completed = ?, muted = ?, updated_at = ?
            WHERE id = ?
            """,
            (local_completed, muted, now, item_id),
        )
        row = conn.execute("SELECT * FROM canvas_items WHERE id = ?", (item_id,)).fetchone()
        return dict(row)


def record_notification(
    task_key: str,
    alert_type: str,
    title: str,
    message: str,
    due_at: Optional[str] = None,
) -> tuple[bool, Optional[dict[str, Any]]]:
    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO notifications (task_key, alert_type, title, message, due_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (task_key, alert_type, title, message, due_at, now),
        )
        created = cur.rowcount > 0
        if created:
            row = conn.execute("SELECT * FROM notifications WHERE id = ?", (cur.lastrowid,)).fetchone()
            return True, dict(row)
        return False, None


def mark_notifications_read(notif_id: Optional[int] = None, mark_all: bool = False) -> None:
    now = utc_now_iso()
    with get_conn() as conn:
        if mark_all:
            conn.execute("UPDATE notifications SET read_at = ? WHERE read_at IS NULL AND dismissed = 0", (now,))
        elif notif_id is not None:
            conn.execute("UPDATE notifications SET read_at = ? WHERE id = ?", (now, notif_id))


def clear_notifications() -> None:
    now = utc_now_iso()
    with get_conn() as conn:
        # Soft-dismiss so fired dedup keys stay intact for 24h/1h/overdue alerts
        conn.execute("UPDATE notifications SET dismissed = 1, read_at = COALESCE(read_at, ?) WHERE dismissed = 0", (now,))
        # Hard-delete old test alerts to keep table tidy
        conn.execute("DELETE FROM notifications WHERE alert_type = 'test' AND dismissed = 1")
