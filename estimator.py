import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import canvas_client
import discord_digest

# Strictly locked to the free-tier Flash-Lite model (500 RPD / 15 RPM).
# Never upgrade this to paid-only models (Pro, Gemini 4, image/video).
GEMINI_MODEL = "gemini-3.5-flash-lite"

HUMAN_INTERVALS = (15, 20, 30, 45, 60, 90, 120, 180, 240, 360)
MAX_UNCACHED_GEMINI_PER_SYNC = 8
MIN_REQUEST_SPACING_SEC = 0.4  # Helps stay well within 15 RPM free-tier bursts

WORD_COUNT_RE = re.compile(r"\b(\d{3,5})\s*(?:[-–]\s*(\d{3,5})\s*)?words?\b", re.IGNORECASE)
WEIGHT_RE = re.compile(
    r"(?:\bweight(?:ing)?\s*[:=\-–]?\s*(\d{1,3}(?:\.\d+)?)\s*%|\bworth\s+(\d{1,3}(?:\.\d+)?)\s*%|(\d{1,3}(?:\.\d+)?)\s*%\s*(?:weighting|weight))",
    re.IGNORECASE,
)
VIDEO_MIN_RE = re.compile(r"\b(\d{1,2})\s*[-–]?\s*min(?:ute)?\s*(?:video|presentation|speech|talk)\b", re.IGNORECASE)

try:
    from google import genai  # type: ignore
    from google.genai import types as genai_types  # type: ignore

    HAS_GOOGLE_GENAI = True
except Exception:
    genai = None  # type: ignore
    genai_types = None  # type: ignore
    HAS_GOOGLE_GENAI = False


def get_gemini_api_key() -> str:
    file_env = canvas_client.load_env_file()
    return (os.environ.get("GEMINI_API_KEY") or file_env.get("GEMINI_API_KEY") or "").strip()


def round_to_human_minutes(raw_minutes: Any) -> int:
    try:
        val = float(raw_minutes)
    except (TypeError, ValueError):
        return 45
    if val <= 15:
        return 15
    if val >= 300:
        return 360
    return min(HUMAN_INTERVALS, key=lambda bucket: abs(bucket - val))


def format_minutes_label(minutes: int) -> str:
    m = round_to_human_minutes(minutes)
    if m >= 360:
        return "6h+"
    if m < 60:
        return f"{m}m"
    hrs = m // 60
    rem = m % 60
    return f"{hrs}h {rem}m" if rem else f"{hrs}h"


def _extract_weighting_str(text: str) -> str:
    m = WEIGHT_RE.search(text or "")
    if not m:
        return ""
    val = m.group(1) or m.group(2) or m.group(3)
    return f"{val}%" if val else ""


def _prepare_task_summary(task: dict[str, Any]) -> dict[str, Any]:
    title = (task.get("title") or "").strip()
    short_subject = canvas_client.clean_course_name(task.get("course_name")) or (
        "General" if task.get("source") == "custom" else "Canvas"
    )
    points = task.get("points_possible")
    sub_types = task.get("submission_types") or []
    if isinstance(sub_types, str):
        try:
            sub_types = json.loads(sub_types)
        except Exception:
            sub_types = []
    raw_instructions = task.get("description_html") or task.get("notes") or task.get("description") or ""
    instructions_1500 = canvas_client.clean_html_text(raw_instructions, max_len=1500)
    weighting = _extract_weighting_str(f"{title} {instructions_1500}")
    return {
        "title": title,
        "subject": short_subject,
        "points_possible": points,
        "weighting": weighting,
        "submission_types": [str(s) for s in sub_types if s],
        "instructions": instructions_1500,
    }


def compute_content_hash(task: dict[str, Any]) -> str:
    summary = _prepare_task_summary(task)
    canonical = json.dumps(summary, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def heuristic_estimate(task: dict[str, Any]) -> dict[str, Any]:
    """Rule-based offline fallback estimator when GEMINI_API_KEY is missing or rate-limited."""
    summary = _prepare_task_summary(task)
    title = summary["title"]
    text = f"{title} {summary['instructions']}".lower()
    points = summary["points_possible"]
    pts_val = float(points) if points is not None else 0.0
    weighting = summary["weighting"]
    weight_num = float(weighting.rstrip("%")) if weighting else 0.0

    minutes = 45
    reason = "Standard study or homework task requiring review and written completion."

    # 1. Explicit word count detection
    wc_match = WORD_COUNT_RE.search(text)
    if wc_match:
        low_w = int(wc_match.group(1))
        high_w = int(wc_match.group(2)) if wc_match.group(2) else low_w
        target_words = max(low_w, high_w)
        # ~300-400 words/hr including planning, research, and editing
        est = max(30, int((target_words / 350.0) * 60))
        if any(k in text for k in ("research", "essay", "assessment", "report")):
            est = int(est * 1.25)
        minutes = round_to_human_minutes(est)
        reason = f"Estimated for planning, drafting, and editing a ~{target_words}-word written response."
        return {"estimated_minutes": minutes, "reason": reason, "source": "heuristic"}

    # 2. Video / presentation duration keywords
    if VIDEO_MIN_RE.search(text) or any(k in text for k in ("major work", "multimedia footage", "film", "documentary")):
        if "major work" in text and "proposal" in text:
            minutes = 120
            reason = "Requires scoping, outlining, and writing a formal major work proposal."
        elif "major work" in text:
            minutes = 180
            reason = "Involves multi-step production, recording, or refinement for a major work."
        elif "video" in text or "presentation" in text:
            minutes = 180
            reason = "Includes scripting, preparing visuals, and recording or rehearsing a presentation."
        else:
            minutes = 120
            reason = "Requires preparation and practical production work."
        return {"estimated_minutes": round_to_human_minutes(minutes), "reason": reason, "source": "heuristic"}

    # 3. Weighted / high-point formal assessments & exams
    if weight_num >= 15 or pts_val >= 50 or any(k in text for k in ("assessment task", "assessment 1", "assessment 2", "exam", "trial")):
        if "on_paper" in summary["submission_types"] or "exam" in text or "period" in text:
            minutes = 180
            reason = (
                f"Weighted assessment ({weighting or f'{int(pts_val)} pts'}) requiring structured revision and practice problems."
            )
        else:
            minutes = 240 if (weight_num >= 20 or pts_val >= 80) else 180
            reason = (
                f"Major weighted assessment ({weighting or f'{int(pts_val)} pts'}) requiring research, drafting, and review."
            )
        return {"estimated_minutes": round_to_human_minutes(minutes), "reason": reason, "source": "heuristic"}

    # 4. Essays, proposals, reports, case studies
    if any(k in text for k in ("proposal", "essay", "report", "case study", "investigation", "research")):
        if "draft" in text:
            minutes = 90
            reason = "Requires outlining arguments and writing a full draft response."
        else:
            minutes = 120
            reason = "Requires researching, structuring, and polishing an extended analytical response."
        return {"estimated_minutes": round_to_human_minutes(minutes), "reason": reason, "source": "heuristic"}

    # 5. Drafts / body paragraphs / analytical responses
    if any(k in text for k in ("draft", "bp 1", "bp 2", "paragraph", "analysis", "evaluate", "assess", "source")):
        minutes = 60
        reason = "Requires reviewing texts/notes and writing a structured analytical response."
        return {"estimated_minutes": round_to_human_minutes(minutes), "reason": reason, "source": "heuristic"}

    # 6. Homework / reading / worksheets / practice
    if any(k in text for k in ("homework", "reading", "worksheet", "chapter", "questions", "practice", "exercises", "revision")):
        if len(summary["instructions"]) > 500 or pts_val >= 15:
            minutes = 45
            reason = "Involves reading source material and completing structured homework questions."
        else:
            minutes = 30
            reason = "Focused homework or reading review task that can be finished in one sitting."
        return {"estimated_minutes": round_to_human_minutes(minutes), "reason": reason, "source": "heuristic"}

    # 7. Quick tasks (quizzes, uploads, check-ins, reflections)
    if any(k in text for k in ("quiz", "reflection", "survey", "form", "upload", "photo", "check-in", "log")):
        minutes = 20
        reason = "Quick submission, reflection, or short check-in task."
        return {"estimated_minutes": round_to_human_minutes(minutes), "reason": reason, "source": "heuristic"}

    # 8. Points-based fallback
    if pts_val >= 20:
        minutes = 90
        reason = f"Graded task ({int(pts_val)} pts) likely requiring thorough preparation and review."
    elif pts_val >= 10:
        minutes = 45
        reason = f"Short graded assignment ({int(pts_val)} pts) taking under an hour."
    elif len(summary["instructions"]) < 80:
        minutes = 30
        reason = "Brief task with minimal instructions; likely a quick 30-minute study block."

    return {
        "estimated_minutes": round_to_human_minutes(minutes),
        "reason": reason,
        "source": "heuristic",
    }


def _call_gemini_estimate(api_key: str, task: dict[str, Any]) -> dict[str, Any]:
    if not HAS_GOOGLE_GENAI or genai is None or genai_types is None:
        raise RuntimeError("google-genai package is not installed")

    summary = _prepare_task_summary(task)
    prompt_payload = {
        "title": summary["title"],
        "subject": summary["subject"],
        "points": summary["points_possible"],
        "weighting": summary["weighting"],
        "submission_types": summary["submission_types"],
        "instructions": summary["instructions"],
    }

    prompt = (
        "Estimate how many minutes a high school student will need to complete or prepare for this homework/assessment task. "
        "Return ONLY valid JSON with keys `estimated_minutes` (integer, 15 to 360) and `reason` "
        "(one concise sentence under 120 characters explaining why it takes that long).\n"
        f"Task: {json.dumps(prompt_payload, ensure_ascii=False)}"
    )

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=genai_types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
            max_output_tokens=160,
        ),
    )

    raw_text = (getattr(response, "text", None) or "").strip()
    if not raw_text:
        raise ValueError("Empty response from Gemini API")

    parsed = json.loads(raw_text)
    minutes = round_to_human_minutes(parsed.get("estimated_minutes"))
    reason = str(parsed.get("reason") or "").replace("\n", " ").strip()
    if len(reason) > 160:
        reason = reason[:157].rstrip() + "…"
    if not reason:
        reason = f"Estimated ~{format_minutes_label(minutes)} based on task scope and instructions."

    return {
        "estimated_minutes": minutes,
        "reason": reason,
        "source": "gemini",
    }


def estimate_single_task(task: dict[str, Any], allow_gemini: bool = True) -> dict[str, Any]:
    api_key = get_gemini_api_key() if allow_gemini else ""
    if api_key and HAS_GOOGLE_GENAI:
        try:
            return _call_gemini_estimate(api_key, task)
        except Exception:
            pass
    return heuristic_estimate(task)


def estimate_tasks_for_sync(
    items: list[dict[str, Any]],
    cached_estimates: dict[str, dict[str, Any]],
    max_gemini_calls: int = MAX_UNCACHED_GEMINI_PER_SYNC,
) -> list[dict[str, Any]]:
    """Return list of estimate records to upsert into SQLite.

    - Skips completed items and manually overridden items.
    - Never calls Gemini if task_id already has a cached estimate with matching content_hash.
    - Caps live Gemini calls per sync to respect 15 RPM / 500 RPD free tier and falls back to
      heuristic on missing key or 429/rate-limit errors.
    """
    api_key = get_gemini_api_key()
    gemini_available = bool(api_key and HAS_GOOGLE_GENAI)
    gemini_calls = 0
    rate_limited = False
    updates: list[dict[str, Any]] = []

    for item in items:
        if item.get("completed"):
            continue
        task_id = item.get("task_key")
        if not task_id:
            continue

        existing = cached_estimates.get(task_id)
        if existing and existing.get("is_manual_estimate"):
            continue

        content_hash = compute_content_hash(item)
        if existing and existing.get("content_hash") == content_hash:
            # Already cached for this exact content. Only upgrade heuristic -> gemini if API key is now live and under cap.
            if existing.get("estimate_source") == "gemini" or not gemini_available or rate_limited or gemini_calls >= max_gemini_calls:
                continue

        result: Optional[dict[str, Any]] = None
        if gemini_available and not rate_limited and gemini_calls < max_gemini_calls:
            if gemini_calls > 0:
                time.sleep(MIN_REQUEST_SPACING_SEC)
            try:
                result = _call_gemini_estimate(api_key, item)
                gemini_calls += 1
            except Exception as exc:
                err_str = str(exc).lower()
                if "429" in err_str or "quota" in err_str or "rate" in err_str or "resource_exhausted" in err_str:
                    rate_limited = True
                result = None

        if result is None:
            # If we already had a heuristic estimate with the same hash, skip redundant write
            if existing and existing.get("content_hash") == content_hash:
                continue
            result = heuristic_estimate(item)

        updates.append(
            {
                "task_id": task_id,
                "estimated_minutes": result["estimated_minutes"],
                "estimate_reason": result["reason"],
                "content_hash": content_hash,
                "is_manual_estimate": False,
                "estimate_source": result["source"],
            }
        )

    return updates


# ---------------- Smart Natural-Language Quick-Add Parser ----------------

_DAY_INDEX = {
    "mon": 0, "monday": 0,
    "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "weds": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}

_MONTH_INDEX = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_SUBJECT_STOP_WORDS = {
    "the", "and", "for", "with", "year", "yr", "term", "sem", "semester",
    "class", "course", "unit", "module", "stage", "level", "group",
    "2025", "2026", "2027", "2028",
}

_SUBJECT_ALIASES = {
    "math": "mathematics",
    "maths": "mathematics",
    "eng": "english",
    "hist": "history",
    "mod": "modern",
    "ext": "extension",
    "adv": "advanced",
    "std": "standard",
    "ind": "industrial",
    "tech": "technology",
    "itm": "industrial technology multimedia",
    "mm": "multimedia",
    "leg": "legal",
}


def _match_subject_name(text: str, available_subjects: list[str]) -> Optional[str]:
    if not text or not available_subjects:
        return None
    lower = text.lower()
    raw_tokens = re.findall(r"[a-z0-9]+", lower)
    expanded_tokens = set(raw_tokens)
    for tok in raw_tokens:
        if tok in _SUBJECT_ALIASES:
            for part in _SUBJECT_ALIASES[tok].split():
                expanded_tokens.add(part)

    best_subject: Optional[str] = None
    best_score = 0

    for subj in available_subjects:
        s_low = subj.lower()
        score = 0
        if s_low in lower:
            score += 120
        subj_tokens = [
            t for t in re.findall(r"[a-z0-9]+", s_low)
            if len(t) >= 2 and t not in _SUBJECT_STOP_WORDS
        ]
        matched_words = 0
        for st in subj_tokens:
            if st in expanded_tokens:
                score += 22 + min(len(st), 8)
                matched_words += 1
            elif len(st) >= 4:
                for et in expanded_tokens:
                    if len(et) >= 3 and et not in _SUBJECT_STOP_WORDS and (st.startswith(et) or et.startswith(st)):
                        score += 14
                        matched_words += 1
                        break
        # Bonus if multiple tokens of a multi-word subject match (e.g. "english extension")
        if matched_words >= 2:
            score += 20
        # Penalize generic "Year Group" unless explicitly mentioned
        if "year group" in s_low and "year group" not in lower:
            score = 0
        if score > best_score:
            best_score = score
            best_subject = subj

    return best_subject if best_score >= 14 else None


def _split_into_task_segments(raw_text: str) -> list[str]:
    cleaned = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []

    # 1. Split by newlines first
    raw_lines = [line.strip() for line in cleaned.split("\n") if line.strip()]
    segments: list[str] = []

    for line in raw_lines:
        # 2. Split on semicolons
        semi_parts = [p.strip() for p in re.split(r"\s*;\s*", line) if p.strip()]
        for sp in semi_parts:
            # 3. Split multi-sentence paragraphs (avoid splitting "ch. 4" or "1. task" or decimals like "1.5h")
            sentences = re.split(
                r"(?<!\bch)(?<!\bp)(?<!\bno)(?<!\bdr)(?<!\bmr)(?<!\bms)(?<!\bext)(?<!\b\d)\.\s+(?=[A-Za-z])",
                sp,
            )
            for sent in sentences:
                # 4. Split explicit conjunctions like ", and also " / " and also " / ", also "
                sub_parts = re.split(
                    r"(?:,\s*(?:and\s+)?also\s+|\s+and\s+also\s+|,\s+and\s+(?=(?:finish|complete|do|read|write|draft|revise|study|submit|prepare|review|record|edit|make|start|practice|email|check)\b))",
                    sent,
                    flags=re.IGNORECASE,
                )
                for p in sub_parts:
                    p_str = p.strip(" \t-•●▪◦*")
                    if p_str:
                        segments.append(p_str)
    return segments


def _extract_explicit_duration(text: str) -> tuple[str, Optional[int]]:
    # Pattern 1: "1h 30m", "1hr 30mins"
    hm_re = re.compile(
        r"\b(?:~|about|approx\.?|for\s+)?(\d{1,2})\s*(?:h|hr|hrs|hour|hours)\s*(\d{1,2})\s*(?:m|min|mins|minute|minutes)\b",
        re.IGNORECASE,
    )
    m = hm_re.search(text)
    if m:
        mins = int(m.group(1)) * 60 + int(m.group(2))
        return text[: m.start()] + " " + text[m.end() :], round_to_human_minutes(mins)

    # Pattern 2: "1.5h", "2 hours", "2hrs", "1h" (avoid matching "in 2 hours" which is a due offset!)
    h_re = re.compile(
        r"(?<!\bin\s)\b(?:~|about\s+|for\s+)?(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\b",
        re.IGNORECASE,
    )
    m = h_re.search(text)
    if m:
        mins = int(round(float(m.group(1)) * 60))
        if 15 <= mins <= 720:
            return text[: m.start()] + " " + text[m.end() :], round_to_human_minutes(mins)

    # Pattern 3: "45m", "30 mins", "20 minutes" (avoid matching "in 30 mins")
    m_re = re.compile(
        r"(?<!\bin\s)\b(?:~|about\s+|for\s+)?(\d{1,3})\s*(?:m|min|mins|minute|minutes)\b",
        re.IGNORECASE,
    )
    m = m_re.search(text)
    if m:
        mins = int(m.group(1))
        if 5 <= mins <= 600:
            return text[: m.start()] + " " + text[m.end() :], round_to_human_minutes(mins)

    return text, None


def _extract_due_datetime_sydney(text: str, now_syd: datetime) -> tuple[str, Optional[datetime]]:
    working = text
    due_dt: Optional[datetime] = None
    explicit_time = False
    hours: Optional[int] = None
    minutes = 0

    # Relative "in N hours/days/weeks/mins"
    in_re = re.compile(r"\b(?:(?:due|by)\s+)?in\s+(\d{1,2})\s*(min(?:ute)?s?|hrs?|hours?|days?|weeks?)\b", re.IGNORECASE)
    m = in_re.search(working)
    if m:
        qty = int(m.group(1))
        unit = m.group(2).lower()
        if unit.startswith("min"):
            due_dt = now_syd + timedelta(minutes=qty)
            explicit_time = True
        elif unit.startswith("h"):
            due_dt = now_syd + timedelta(hours=qty)
            explicit_time = True
        elif unit.startswith("d"):
            target = now_syd + timedelta(days=qty)
            due_dt = target.replace(hour=23, minute=59, second=0, microsecond=0)
        elif unit.startswith("w"):
            target = now_syd + timedelta(days=qty * 7)
            due_dt = target.replace(hour=23, minute=59, second=0, microsecond=0)
        working = working[: m.start()] + " " + working[m.end() :]

    # Extract explicit clock time (noon/midnight/5pm/17:00)
    named_time_re = re.compile(r"\b(?:(?:due|by|at|before)\s+)?(noon|midday|midnight|eod)\b", re.IGNORECASE)
    mt = named_time_re.search(working)
    if mt:
        w = mt.group(1).lower()
        hours, minutes = (12, 0) if w in ("noon", "midday") else (23, 59)
        explicit_time = True
        working = working[: mt.start()] + " " + working[mt.end() :]
    else:
        ampm_re = re.compile(r"\b(?:(?:at|by|before|due)\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b", re.IGNORECASE)
        mt = ampm_re.search(working)
        if mt:
            h = int(mt.group(1))
            mi = int(mt.group(2)) if mt.group(2) else 0
            mer = mt.group(3).lower().replace(".", "")
            if 1 <= h <= 12 and 0 <= mi <= 59:
                if mer == "pm" and h != 12:
                    h += 12
                elif mer == "am" and h == 12:
                    h = 0
                hours, minutes, explicit_time = h, mi, True
                working = working[: mt.start()] + " " + working[mt.end() :]
        else:
            h24_re = re.compile(r"\b(?:(?:at|by|before|due)\s+)?([01]?\d|2[0-3]):([0-5]\d)\b", re.IGNORECASE)
            mt = h24_re.search(working)
            if mt:
                hours, minutes, explicit_time = int(mt.group(1)), int(mt.group(2)), True
                working = working[: mt.start()] + " " + working[mt.end() :]

    # Date extraction if not already resolved by "in N ..."
    if due_dt is None:
        iso_re = re.compile(r"\b(?:(?:due|by|on|before)\s+)?(\d{4})-(\d{1,2})-(\d{1,2})\b", re.IGNORECASE)
        md = iso_re.search(working)
        if md:
            try:
                due_dt = now_syd.replace(year=int(md.group(1)), month=int(md.group(2)), day=int(md.group(3)), hour=23, minute=59, second=0, microsecond=0)
                working = working[: md.start()] + " " + working[md.end() :]
            except ValueError:
                pass

    if due_dt is None:
        mdy_re = re.compile(
            r"\b(?:(?:due|by|on|before)\s+)?(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b",
            re.IGNORECASE,
        )
        md = mdy_re.search(working)
        if md:
            mo = _MONTH_INDEX[md.group(1).lower()]
            d = int(md.group(2))
            y = int(md.group(3)) if md.group(3) else now_syd.year
            try:
                cand = now_syd.replace(year=y, month=mo, day=d, hour=23, minute=59, second=0, microsecond=0)
                if not md.group(3) and cand < now_syd - timedelta(days=1):
                    cand = cand.replace(year=y + 1)
                due_dt = cand
                working = working[: md.start()] + " " + working[md.end() :]
            except ValueError:
                pass

    if due_dt is None:
        dmy_re = re.compile(
            r"\b(?:(?:due|by|on|before)\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?(?:,?\s+(\d{4}))?\b",
            re.IGNORECASE,
        )
        md = dmy_re.search(working)
        if md:
            d = int(md.group(1))
            mo = _MONTH_INDEX[md.group(2).lower()]
            y = int(md.group(3)) if md.group(3) else now_syd.year
            try:
                cand = now_syd.replace(year=y, month=mo, day=d, hour=23, minute=59, second=0, microsecond=0)
                if not md.group(3) and cand < now_syd - timedelta(days=1):
                    cand = cand.replace(year=y + 1)
                due_dt = cand
                working = working[: md.start()] + " " + working[md.end() :]
            except ValueError:
                pass

    if due_dt is None:
        slash_re = re.compile(r"\b(?:(?:due|by|on|before)\s+)?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", re.IGNORECASE)
        md = slash_re.search(working)
        if md:
            a, b = int(md.group(1)), int(md.group(2))
            d, mo = (b, a) if (b > 12 and a <= 12) else (a, b)
            y = int(md.group(3)) if md.group(3) else now_syd.year
            if y < 100:
                y += 2000
            if 1 <= mo <= 12 and 1 <= d <= 31:
                try:
                    cand = now_syd.replace(year=y, month=mo, day=d, hour=23, minute=59, second=0, microsecond=0)
                    if not md.group(3) and cand < now_syd - timedelta(days=1):
                        cand = cand.replace(year=y + 1)
                    due_dt = cand
                    working = working[: md.start()] + " " + working[md.end() :]
                except ValueError:
                    pass

    if due_dt is None:
        rel_re = re.compile(r"\b(?:(?:due|by|on|before)\s+)?(today|tonight|tomorrow|tmrw|tmr|end of week|eow)\b", re.IGNORECASE)
        md = rel_re.search(working)
        if md:
            kw = md.group(1).lower()
            base = now_syd.replace(hour=23, minute=59, second=0, microsecond=0)
            if kw in ("tomorrow", "tmr", "tmrw"):
                due_dt = base + timedelta(days=1)
            elif kw in ("end of week", "eow"):
                delta = (4 - base.weekday()) % 7
                due_dt = base + timedelta(days=delta)
            else:
                due_dt = base
            working = working[: md.start()] + " " + working[md.end() :]

    if due_dt is None:
        day_re = re.compile(
            r"\b(?:(?:due|by|on|before)\s+)?(?:(this|next)\s+)?(mon(?:day)?|tue(?:s|sday)?|wed(?:s|nesday)?|thu(?:r|rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b",
            re.IGNORECASE,
        )
        md = day_re.search(working)
        if md:
            modifier = (md.group(1) or "").lower()
            target_wd = _DAY_INDEX[md.group(2).lower()]
            cur_wd = now_syd.weekday()
            delta = (target_wd - cur_wd) % 7
            if modifier == "next":
                delta = 7 if delta == 0 else (delta + 7 if target_wd > cur_wd else delta)
                # "next Tuesday" when today is Wed -> delta = 6 (upcoming Tue of next week);
                # when today is Mon and they say "next Tuesday" -> next week's Tue (8 days)
                if cur_wd < target_wd:
                    delta = (target_wd - cur_wd) + 7
            elif delta == 0 and explicit_time and hours is not None:
                cand_today = now_syd.replace(hour=hours, minute=minutes, second=0, microsecond=0)
                if cand_today <= now_syd:
                    delta = 7
            due_dt = (now_syd + timedelta(days=delta)).replace(hour=23, minute=59, second=0, microsecond=0)
            working = working[: md.start()] + " " + working[md.end() :]

    # Apply explicit time or default to 23:59 Sydney time
    if due_dt is None and explicit_time and hours is not None:
        cand = now_syd.replace(hour=hours, minute=minutes, second=0, microsecond=0)
        if cand <= now_syd:
            cand += timedelta(days=1)
        due_dt = cand
    elif due_dt is not None and explicit_time and hours is not None:
        due_dt = due_dt.replace(hour=hours, minute=minutes, second=0, microsecond=0)

    return working, due_dt


def _clean_parsed_title(raw: str) -> str:
    s = re.sub(r"^[\s•●▪◦\-*+]+", "", raw)
    s = re.sub(r"^\d+[.)]\s+", "", s)
    s = re.sub(r"^\[[ xX]?\]\s*", "", s)
    s = re.sub(r"^(?:also|and\s+also|and|then|plus|remember\s+to|need\s+to|todo|task|hw|homework)\s*[:,\-–]?\s+", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+(?:due|by|on|at|before|until|for)\s*$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\(\s*\)|\[\s*\]", "", s)
    s = re.sub(r"[\s.,\-–—:;]+$", "", s)
    s = re.sub(r"^[\s.,\-–—:;]+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s and s[0].islower():
        s = s[0].upper() + s[1:]
    return s


def regex_parse_natural_tasks(
    raw_text: str,
    available_subjects: list[str],
    current_datetime_sydney: datetime,
) -> list[dict[str, Any]]:
    segments = _split_into_task_segments(raw_text)
    results: list[dict[str, Any]] = []

    for seg in segments:
        working, explicit_mins = _extract_explicit_duration(seg)
        working, due_syd = _extract_due_datetime_sydney(working, current_datetime_sydney)
        subject = _match_subject_name(seg, available_subjects)
        title = _clean_parsed_title(working) or _clean_parsed_title(seg)
        if not title:
            continue

        due_iso = canvas_client.to_iso_utc(due_syd) if due_syd else None
        if explicit_mins is not None:
            est_mins = explicit_mins
            est_reason = "Extracted from your quick-add note."
        else:
            h = heuristic_estimate({"title": title, "course_name": subject or "", "notes": "", "source": "custom"})
            est_mins = h["estimated_minutes"]
            est_reason = h["reason"]

        results.append(
            {
                "title": title,
                "subject": subject,
                "due_at": due_iso,
                "estimated_minutes": est_mins,
                "estimate_reason": est_reason,
                "estimate_source": "heuristic",
            }
        )

    return results


def _normalize_ai_due_at(raw_due: Any, sydney_tz: Any) -> Optional[str]:
    if not raw_due or not isinstance(raw_due, str):
        return None
    s = raw_due.strip()
    if not s:
        return None
    try:
        # Date-only string YYYY-MM-DD -> default to 23:59 Australia/Sydney
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            dt = datetime.fromisoformat(s).replace(hour=23, minute=59, second=0, microsecond=0, tzinfo=sydney_tz)
            return canvas_client.to_iso_utc(dt)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=sydney_tz)
        return canvas_client.to_iso_utc(dt)
    except ValueError:
        return None


def _resolve_subject_from_ai(raw_subj: Any, available_subjects: list[str]) -> Optional[str]:
    if not raw_subj or not isinstance(raw_subj, str):
        return None
    cleaned = raw_subj.strip()
    if not cleaned:
        return None
    for s in available_subjects:
        if s.lower() == cleaned.lower():
            return s
    return _match_subject_name(cleaned, available_subjects)


def parse_natural_tasks(
    raw_text: str,
    available_subjects: list[str],
    current_datetime_sydney: Optional[datetime] = None,
) -> dict[str, Any]:
    """Parse natural-language single or multi-task text using free-tier gemini-3.5-flash-lite,
    falling back seamlessly to the local regex parser if GEMINI_API_KEY is missing or rate-limited.
    """
    sydney_tz = discord_digest.get_sydney_tz()
    now_syd = (
        current_datetime_sydney.astimezone(sydney_tz)
        if current_datetime_sydney is not None
        else datetime.now(timezone.utc).astimezone(sydney_tz)
    )

    text = (raw_text or "").strip()
    if not text:
        return {"tasks": [], "parser_source": "fallback"}

    api_key = get_gemini_api_key()
    if api_key and HAS_GOOGLE_GENAI and genai is not None and genai_types is not None:
        try:
            prompt = (
                "Extract one or more homework/study tasks from the student's note.\n"
                f"Current Australia/Sydney date/time: {now_syd.strftime('%A')}, {now_syd.isoformat()}\n"
                f"Available subjects (choose exact match or null): {json.dumps(available_subjects, ensure_ascii=False)}\n"
                "Rules:\n"
                "- Split paragraphs, bulleted lists, or multi-task sentences into separate items in `tasks`.\n"
                "- Clean each `title` (concise action title without redundant date/time/duration words).\n"
                "- Set `subject` to an exact string from Available subjects if clearly relevant, else null.\n"
                "- Resolve relative dates ('tomorrow', 'this Friday', 'next Tuesday', 'in 3 days') in Australia/Sydney timezone to ISO 8601 with offset; if a date has no clock time, default to 23:59 local time. If no due date is mentioned, set `due_at` to null.\n"
                "- Set `estimated_minutes` to the explicit duration if stated (e.g. '45m' -> 45), otherwise estimate a realistic study duration in minutes (15 to 360), or null.\n"
                'Return ONLY JSON matching: {"tasks": [{"title": str, "subject": str|null, "due_at": str|null, "estimated_minutes": int|null}]}\n'
                f"Input: {json.dumps(text[:2000], ensure_ascii=False)}"
            )
            client = genai.Client(api_key=api_key)
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=genai_types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                    max_output_tokens=600,
                ),
            )
            raw_json = (getattr(response, "text", None) or "").strip()
            data = json.loads(raw_json)
            raw_tasks = data.get("tasks") if isinstance(data, dict) else None
            if isinstance(raw_tasks, list) and raw_tasks:
                parsed_tasks: list[dict[str, Any]] = []
                for item in raw_tasks[:15]:
                    if not isinstance(item, dict):
                        continue
                    title = str(item.get("title") or "").strip()
                    if not title:
                        continue
                    subj = _resolve_subject_from_ai(item.get("subject"), available_subjects)
                    due_iso = _normalize_ai_due_at(item.get("due_at"), sydney_tz)
                    raw_mins = item.get("estimated_minutes")
                    if raw_mins is not None:
                        est_mins = round_to_human_minutes(raw_mins)
                        est_reason = "Estimated by Gemini from your quick-add note."
                        est_src = "gemini"
                    else:
                        h = heuristic_estimate({"title": title, "course_name": subj or "", "notes": "", "source": "custom"})
                        est_mins = h["estimated_minutes"]
                        est_reason = h["reason"]
                        est_src = "heuristic"
                    parsed_tasks.append(
                        {
                            "title": title,
                            "subject": subj,
                            "due_at": due_iso,
                            "estimated_minutes": est_mins,
                            "estimate_reason": est_reason,
                            "estimate_source": est_src,
                        }
                    )
                if parsed_tasks:
                    return {"tasks": parsed_tasks, "parser_source": "gemini"}
        except Exception:
            pass

    fallback_tasks = regex_parse_natural_tasks(text, available_subjects, now_syd)
    return {"tasks": fallback_tasks, "parser_source": "fallback"}

