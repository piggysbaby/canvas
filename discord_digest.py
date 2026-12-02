import json
import os
import ssl
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import canvas_client

COLOR_OVERDUE = 0xDC2626   # Red
COLOR_TODAY = 0xD97706     # Amber / Orange
COLOR_TOMORROW = 0x2563EB  # Blue
COLOR_WEEK = 0x4F46E5      # Indigo
COLOR_ALL_CLEAR = 0x059669 # Emerald Green

MAX_DESC_CHARS = 3800


def _first_sunday(year: int, month: int) -> date:
    first = date(year, month, 1)
    offset = (6 - first.weekday()) % 7  # Monday=0 .. Sunday=6
    return first + timedelta(days=offset)


class _SydneyFallbackTZ(tzinfo):
    """Exact Australia/Sydney (NSW) tzinfo fallback when OS tzdata is unavailable."""

    def _is_dst(self, dt: datetime) -> bool:
        year = dt.year
        # DST runs from first Sunday in October (02:00 AEST) to first Sunday in April (03:00 AEDT / 02:00 AEST)
        dst_end = datetime.combine(_first_sunday(year, 4), datetime.min.time()).replace(hour=2)
        dst_start = datetime.combine(_first_sunday(year, 10), datetime.min.time()).replace(hour=2)
        naive = dt.replace(tzinfo=None)
        return naive < dst_end or naive >= dst_start

    def utcoffset(self, dt: Optional[datetime]) -> timedelta:
        if dt is None:
            return timedelta(hours=10)
        return timedelta(hours=11 if self._is_dst(dt) else 10)

    def dst(self, dt: Optional[datetime]) -> timedelta:
        if dt is None:
            return timedelta(0)
        return timedelta(hours=1 if self._is_dst(dt) else 0)

    def tzname(self, dt: Optional[datetime]) -> str:
        if dt is None:
            return "AEST"
        return "AEDT" if self._is_dst(dt) else "AEST"


def get_sydney_tz() -> tzinfo:
    try:
        return ZoneInfo("Australia/Sydney")
    except (ZoneInfoNotFoundError, Exception):
        return _SydneyFallbackTZ()


def get_discord_config() -> tuple[str, str]:
    file_env = canvas_client.load_env_file()
    webhook_url = (
        os.environ.get("DISCORD_WEBHOOK_URL")
        or file_env.get("DISCORD_WEBHOOK_URL")
        or ""
    ).strip()
    cron_secret = (
        os.environ.get("CRON_SECRET")
        or file_env.get("CRON_SECRET")
        or ""
    ).strip()
    return webhook_url, cron_secret


def _escape_md_label(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("[", "(")
        .replace("]", ")")
        .replace("\n", " ")
        .strip()
    )


def _format_time_12h(dt: datetime) -> str:
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{hour}:{dt.minute:02d} {ampm}"


def _format_day_and_time(dt: datetime) -> str:
    return f"{dt.strftime('%a')} {dt.day} {dt.strftime('%b')} · {_format_time_12h(dt)}"


def _format_item_line(item: dict[str, Any], due_sydney: datetime, include_day: bool) -> str:
    title = _escape_md_label(item.get("title") or "Untitled")
    url = (item.get("html_url") or "").strip()
    title_md = f"[{title}]({url})" if url else f"**{title}**"

    course = (item.get("course_name") or "").strip()
    if not course:
        course = "Custom Task" if item.get("source") == "custom" else "Canvas"

    when_str = _format_day_and_time(due_sydney) if include_day else _format_time_12h(due_sydney)

    pts = item.get("points_possible")
    pts_str = ""
    if pts is not None and pts > 0:
        pts_num = int(pts) if float(pts).is_integer() else round(float(pts), 1)
        pts_str = f" · {pts_num} pts"

    return f"• {title_md}\n  *{course}* — {when_str}{pts_str}"


def _join_lines_within_limit(lines: list[str], max_chars: int = MAX_DESC_CHARS) -> str:
    out: list[str] = []
    used = 0
    for idx, line in enumerate(lines):
        addition = len(line) + (1 if out else 0)
        remaining = len(lines) - idx
        reserve = 32 if remaining > 1 else 0
        if used + addition + reserve > max_chars:
            out.append(f"*…and {remaining} more*")
            break
        out.append(line)
        used += addition
    return "\n".join(out)


def build_discord_digest_payload(
    items: list[dict[str, Any]],
    now_utc: Optional[datetime] = None,
    is_manual_test: bool = False,
) -> dict[str, Any]:
    sydney_tz = get_sydney_tz()
    now_utc_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_syd = now_utc_dt.astimezone(sydney_tz)
    today_syd = now_syd.date()
    tomorrow_syd = today_syd + timedelta(days=1)
    week_end_syd = today_syd + timedelta(days=7)

    overdue: list[tuple[datetime, dict[str, Any]]] = []
    due_today: list[tuple[datetime, dict[str, Any]]] = []
    due_tomorrow: list[tuple[datetime, dict[str, Any]]] = []
    next_7_days: list[tuple[datetime, dict[str, Any]]] = []
    later: list[tuple[datetime, dict[str, Any]]] = []

    for item in items:
        if item.get("completed"):
            continue
        due_dt_utc = canvas_client.parse_iso_dt(item.get("due_at"))
        if due_dt_utc is None:
            continue
        due_syd = due_dt_utc.astimezone(sydney_tz)
        due_date = due_syd.date()

        if due_syd < now_syd:
            overdue.append((due_syd, item))
        elif due_date == today_syd:
            due_today.append((due_syd, item))
        elif due_date == tomorrow_syd:
            due_tomorrow.append((due_syd, item))
        elif due_date <= week_end_syd:
            next_7_days.append((due_syd, item))
        else:
            later.append((due_syd, item))

    overdue.sort(key=lambda pair: pair[0])
    due_today.sort(key=lambda pair: pair[0])
    due_tomorrow.sort(key=lambda pair: pair[0])
    next_7_days.sort(key=lambda pair: pair[0])
    later.sort(key=lambda pair: pair[0])

    tz_label = now_syd.tzname() or "AEST/AEDT"
    date_header = f"{now_syd.strftime('%A')}, {now_syd.day} {now_syd.strftime('%b %Y')}"
    footer_suffix = " · Manual Test" if is_manual_test else ""
    footer_text = f"Canvas Tracker · {date_header} · {_format_time_12h(now_syd)} {tz_label}{footer_suffix}"
    iso_ts = now_utc_dt.isoformat().replace("+00:00", "Z")

    embeds: list[dict[str, Any]] = []

    if overdue:
        lines = [_format_item_line(item, dt, include_day=True) for dt, item in overdue]
        embeds.append(
            {
                "title": f"🚨 Overdue ({len(overdue)})",
                "description": _join_lines_within_limit(lines),
                "color": COLOR_OVERDUE,
            }
        )

    if due_today:
        lines = [_format_item_line(item, dt, include_day=False) for dt, item in due_today]
        embeds.append(
            {
                "title": f"🔥 Due Today ({len(due_today)})",
                "description": _join_lines_within_limit(lines),
                "color": COLOR_TODAY,
            }
        )

    if due_tomorrow:
        lines = [_format_item_line(item, dt, include_day=False) for dt, item in due_tomorrow]
        embeds.append(
            {
                "title": f"📅 Due Tomorrow ({len(due_tomorrow)})",
                "description": _join_lines_within_limit(lines),
                "color": COLOR_TOMORROW,
            }
        )

    all_clear_today_tomorrow = not due_today and not due_tomorrow
    if all_clear_today_tomorrow:
        upcoming_pool = next_7_days + later
        if upcoming_pool:
            next_dt, next_item = upcoming_pool[0]
            next_line = _format_item_line(next_item, next_dt, include_day=True)
            desc = (
                "Nothing is due today or tomorrow — nice work staying ahead!\n\n"
                f"**Next upcoming deadline:**\n{next_line}"
            )
        else:
            desc = "Nothing is due today, tomorrow, or on the upcoming calendar. Enjoy the breathing room!"
        embeds.append(
            {
                "title": "✅ All clear for today!",
                "description": desc,
                "color": COLOR_ALL_CLEAR,
            }
        )

    if next_7_days:
        lines = [_format_item_line(item, dt, include_day=True) for dt, item in next_7_days]
        embeds.append(
            {
                "title": f"🗓️ Next 7 Days Preview ({len(next_7_days)})",
                "description": _join_lines_within_limit(lines),
                "color": COLOR_WEEK,
            }
        )

    # Attach footer and timestamp to the final embed for a tidy card stack
    if embeds:
        embeds[-1]["footer"] = {"text": footer_text}
        embeds[-1]["timestamp"] = iso_ts

    header_prefix = "🧪 **Test Digest** — " if is_manual_test else "☀️ **Morning Canvas Digest** — "
    summary_bits: list[str] = []
    if overdue:
        summary_bits.append(f"{len(overdue)} overdue")
    if due_today:
        summary_bits.append(f"{len(due_today)} today")
    if due_tomorrow:
        summary_bits.append(f"{len(due_tomorrow)} tomorrow")
    if next_7_days:
        summary_bits.append(f"{len(next_7_days)} this week")
    summary_text = " · ".join(summary_bits) if summary_bits else "All clear"

    payload = {
        "username": "Canvas Tracker",
        "content": f"@everyone {header_prefix}{date_header} ({summary_text})",
        "allowed_mentions": {"parse": ["everyone"]},
        "embeds": embeds,
    }

    counts = {
        "overdue": len(overdue),
        "due_today": len(due_today),
        "due_tomorrow": len(due_tomorrow),
        "next_7_days": len(next_7_days),
        "later": len(later),
    }

    return {
        "sydney_date": today_syd.isoformat(),
        "sydney_time": now_syd.isoformat(),
        "counts": counts,
        "all_clear": all_clear_today_tomorrow,
        "payload": payload,
    }


def _format_points_label(points: Any) -> str:
    if points is None:
        return "Ungraded"
    try:
        val = float(points)
    except (TypeError, ValueError):
        return "Ungraded"
    if val <= 0:
        return "Ungraded"
    return f"{int(val) if val.is_integer() else round(val, 1)} pts"


def _format_score_result(score: Any, points_possible: Any, grade: str) -> str:
    grade_clean = (grade or "").strip()
    if score is not None:
        try:
            s_val = float(score)
            s_str = str(int(s_val)) if s_val.is_integer() else str(round(s_val, 1))
        except (TypeError, ValueError):
            s_val = None
            s_str = ""
    else:
        s_val = None
        s_str = ""

    pts_val = None
    pts_str = ""
    if points_possible is not None:
        try:
            p = float(points_possible)
            if p > 0:
                pts_val = p
                pts_str = str(int(p)) if p.is_integer() else str(round(p, 1))
        except (TypeError, ValueError):
            pass

    if s_val is not None and pts_val:
        pct = round((s_val / pts_val) * 100)
        res = f"**{s_str} / {pts_str}** ({pct}%)"
        if grade_clean and not grade_clean.replace(".", "", 1).replace("%", "").isdigit():
            res += f" · {grade_clean.capitalize()}"
        return res
    if grade_clean and not grade_clean.replace(".", "", 1).replace("%", "").isdigit():
        return f"**{grade_clean.capitalize()}**"
    if s_val is not None and s_val > 0:
        return f"**{s_str} pts**" + (f" · {grade_clean}" if grade_clean and grade_clean != s_str else "")
    if grade_clean:
        return f"**{grade_clean}**"
    return "**Graded**"


def build_new_assignment_embed(item: dict[str, Any]) -> dict[str, Any]:
    sydney_tz = get_sydney_tz()
    title = _escape_md_label(item.get("title") or "Untitled Assignment")
    url = (item.get("html_url") or "").strip()
    subject = canvas_client.clean_course_name(item.get("course_name")) or "Canvas"

    due_dt_utc = canvas_client.parse_iso_dt(item.get("due_at"))
    if due_dt_utc is not None:
        due_syd = due_dt_utc.astimezone(sydney_tz)
        tz_label = due_syd.tzname() or "AEST/AEDT"
        due_str = f"{_format_day_and_time(due_syd)} {tz_label}"
    else:
        due_str = "No due date"

    embed: dict[str, Any] = {
        "title": "New Assignment Posted",
        "description": f"[{title}]({url})" if url else f"**{title}**",
        "color": COLOR_TOMORROW,
        "fields": [
            {"name": "Subject", "value": subject, "inline": True},
            {"name": "Due", "value": due_str, "inline": True},
            {"name": "Points", "value": _format_points_label(item.get("points_possible")), "inline": True},
        ],
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if url:
        embed["url"] = url
    return embed


def build_mark_released_embed(item: dict[str, Any]) -> dict[str, Any]:
    title = _escape_md_label(item.get("title") or "Untitled Assignment")
    url = (item.get("html_url") or "").strip()
    subject = canvas_client.clean_course_name(item.get("course_name")) or "Canvas"
    result_str = _format_score_result(
        item.get("score"),
        item.get("points_possible"),
        item.get("grade") or "",
    )
    comment = (item.get("submission_comment") or "").strip()

    desc = f"[{title}]({url})" if url else f"**{title}**"
    if comment:
        desc += f"\n> {comment[:240]}"

    embed: dict[str, Any] = {
        "title": "Mark Released",
        "description": desc,
        "color": COLOR_ALL_CLEAR,
        "fields": [
            {"name": "Subject", "value": subject, "inline": True},
            {"name": "Score", "value": result_str, "inline": True},
        ],
        "timestamp": item.get("graded_at") or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if url:
        embed["url"] = url
    return embed


def build_realtime_alert_payloads(
    new_assignments: list[dict[str, Any]],
    new_grades: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    embeds: list[dict[str, Any]] = []
    for item in new_grades:
        embeds.append(build_mark_released_embed(item))
    for item in new_assignments:
        embeds.append(build_new_assignment_embed(item))

    payloads: list[dict[str, Any]] = []
    for idx in range(0, len(embeds), 10):
        chunk = embeds[idx : idx + 10]
        payloads.append(
            {
                "username": "Canvas Tracker",
                "content": "@everyone",
                "allowed_mentions": {"parse": ["everyone"]},
                "embeds": chunk,
            }
        )
    return payloads


def send_realtime_update_alerts(
    webhook_url: str,
    new_assignments: list[dict[str, Any]],
    new_grades: list[dict[str, Any]],
) -> dict[str, Any]:
    payloads = build_realtime_alert_payloads(new_assignments, new_grades)
    if not payloads:
        return {"ok": True, "alerts_sent": 0, "batches": 0}

    total_embeds = 0
    for payload in payloads:
        post_to_discord_webhook(webhook_url, payload)
        total_embeds += len(payload["embeds"])

    return {"ok": True, "alerts_sent": total_embeds, "batches": len(payloads)}


def post_to_discord_webhook(webhook_url: str, payload: dict[str, Any], timeout: int = 15) -> dict[str, Any]:
    if not webhook_url:
        raise ValueError("DISCORD_WEBHOOK_URL is not configured in environment or .env")

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "CanvasTracker/1.1 (+https://github.com/piggysbaby/canvas)",
        },
    )
    ssl_ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx) as resp:
            status = getattr(resp, "status", 204)
            return {"ok": True, "status": status}
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8")[:300]
        except Exception:
            pass
        raise RuntimeError(f"Discord webhook returned HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach Discord webhook: {exc.reason}") from exc
