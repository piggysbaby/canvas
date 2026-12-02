import hashlib
import json
import os
import re
import time
from typing import Any, Optional

import canvas_client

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
