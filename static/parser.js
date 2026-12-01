// Smart natural-language homework parser with multi-line support,
// date/time extraction (defaulting date-only tasks to 23:59), and Canvas course matching.

const DAY_NAMES = {
  sun: 0, sunday: 0,
  mon: 1, monday: 1,
  tue: 2, tues: 2, tuesday: 2,
  wed: 3, weds: 3, wednesday: 3,
  thu: 4, thur: 4, thurs: 4, thursday: 4,
  fri: 5, friday: 5,
  sat: 6, saturday: 6,
};

const MONTH_NAMES = {
  jan: 0, january: 0,
  feb: 1, february: 1,
  mar: 2, march: 2,
  apr: 3, april: 3,
  may: 4,
  jun: 5, june: 5,
  jul: 6, july: 6,
  aug: 7, august: 7,
  sep: 8, sept: 8, september: 8,
  oct: 9, october: 9,
  nov: 10, november: 10,
  dec: 11, december: 11,
};

const COURSE_STOP_WORDS = new Set([
  "the", "and", "for", "with", "year", "yr", "term", "sem", "semester",
  "class", "course", "unit", "module", "stage", "level", "group", "core",
  "general", "advanced", "extension", "studies", "study", "bbc", "senior",
  "junior", "middle", "school", "college", "honors", "honours", "prep",
  "2024", "2025", "2026", "2027", "s1", "s2", "t1", "t2", "t3", "t4",
]);

function pad2(n) {
  return String(n).padStart(2, "0");
}

export function toLocalDateTimeInput(date) {
  if (!date || Number.isNaN(date.getTime())) return "";
  return (
    `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}` +
    `T${pad2(date.getHours())}:${pad2(date.getMinutes())}`
  );
}

export function fromLocalDateTimeInput(val) {
  if (!val) return null;
  const dt = new Date(val);
  if (Number.isNaN(dt.getTime())) return null;
  return dt.toISOString();
}

function matchCourse(text, courses) {
  if (!courses || !courses.length || !text) return { courseId: "", courseName: "" };
  const lower = text.toLowerCase();
  const textTokens = new Set(lower.match(/[a-z0-9]+/g) || []);

  let best = null;
  let bestScore = 0;

  for (const course of courses) {
    const cname = (course.name || "").toLowerCase();
    const ccode = (course.course_code || "").toLowerCase();
    let score = 0;

    if (cname && lower.includes(cname)) {
      score += 100;
    }
    if (ccode && ccode.length >= 3 && lower.includes(ccode)) {
      score += 80;
    }

    const rawTokens = `${cname} ${ccode}`.match(/[a-z]{3,}/g) || [];
    const uniqueTokens = new Set(rawTokens.filter((t) => !COURSE_STOP_WORDS.has(t)));

    for (const tok of uniqueTokens) {
      if (textTokens.has(tok)) {
        score += 20 + Math.min(tok.length, 10);
      } else if (tok.length >= 4) {
        // Handle short forms like "math" -> "mathematics", "eng" -> "english", "chem" -> "chemistry"
        for (const ut of textTokens) {
          if (ut.length >= 3 && !COURSE_STOP_WORDS.has(ut) && (tok.startsWith(ut) || ut.startsWith(tok))) {
            score += 12;
            break;
          }
        }
      }
    }

    if (score > bestScore) {
      bestScore = score;
      best = course;
    }
  }

  if (best && bestScore >= 12) {
    return { courseId: String(best.id), courseName: best.name };
  }
  return { courseId: "", courseName: "" };
}

function cleanTitle(raw) {
  let s = raw
    .replace(/^[\s•●▪◦\-*+]+/, "")
    .replace(/^\d+[.)]\s+/, "")
    .replace(/^\[[ xX]?\]\s*/, "")
    .replace(/\s+/g, " ")
    .trim();

  // Remove dangling trailing due/time prepositions
  s = s.replace(/\s+(?:due|by|on|at|before|until|for)\s*$/i, "");
  // Remove leading "due:" or "homework:" if followed by actual content
  s = s.replace(/^(?:todo|task|hw|homework|reminder)\s*[:\-–]\s*/i, "");
  // Remove empty brackets left after stripping dates like "()" or "[]"
  s = s.replace(/\(\s*\)|\[\s*\]/g, "");
  // Remove trailing punctuation separators
  s = s.replace(/[\s,\-–—:;]+$/, "").replace(/^[\s,\-–—:;]+/, "");
  s = s.replace(/\s+/g, " ").trim();
  return s;
}

function extractTime(working) {
  let hours = null;
  let minutes = 0;
  let explicit = false;

  // 1. Named times: noon, midday, midnight, eod
  const namedRe = /\b(?:(?:due|by|at|before)\s+)?(noon|midday|midnight|eod|end of day)\b/i;
  const namedMatch = working.match(namedRe);
  if (namedMatch) {
    const word = namedMatch[1].toLowerCase();
    if (word === "noon" || word === "midday") {
      hours = 12;
      minutes = 0;
    } else {
      hours = 23;
      minutes = 59;
    }
    explicit = true;
    working = working.replace(namedMatch[0], " ");
    return { working, hours, minutes, explicit };
  }

  // 2. 12-hour clock with am/pm: 5pm, 5:30 pm, 11.45am
  const ampmRe = /\b(?:(?:at|by|before|due)\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b/i;
  const ampmMatch = working.match(ampmRe);
  if (ampmMatch) {
    let h = parseInt(ampmMatch[1], 10);
    const m = ampmMatch[2] ? parseInt(ampmMatch[2], 10) : 0;
    const mer = ampmMatch[3].toLowerCase().replace(/\./g, "");
    if (h >= 1 && h <= 12 && m >= 0 && m <= 59) {
      if (mer === "pm" && h !== 12) h += 12;
      if (mer === "am" && h === 12) h = 0;
      hours = h;
      minutes = m;
      explicit = true;
      working = working.replace(ampmMatch[0], " ");
      return { working, hours, minutes, explicit };
    }
  }

  // 3. 24-hour clock: 17:00, 09:30, 23:59
  const h24Re = /\b(?:(?:at|by|before|due)\s+)?([01]?\d|2[0-3]):([0-5]\d)\b/i;
  const h24Match = working.match(h24Re);
  if (h24Match) {
    hours = parseInt(h24Match[1], 10);
    minutes = parseInt(h24Match[2], 10);
    explicit = true;
    working = working.replace(h24Match[0], " ");
    return { working, hours, minutes, explicit };
  }

  return { working, hours, minutes, explicit };
}

export function parseSingleLine(rawLine, courses = [], now = new Date()) {
  const original = rawLine.trim();
  if (!original) return null;

  let working = original;
  let dueDate = null;
  let hasExplicitTime = false;

  // Check "in X hours/mins/days/weeks" first since it sets both date & time
  const inRelRe = /\b(?:(?:due|by|in)\s+)?in\s+(\d+)\s*(min(?:ute)?s?|hrs?|hours?|days?|weeks?)\b/i;
  const inRelMatch = working.match(inRelRe);
  if (inRelMatch) {
    const qty = parseInt(inRelMatch[1], 10);
    const unit = inRelMatch[2].toLowerCase();
    const dt = new Date(now.getTime());
    if (unit.startsWith("min")) {
      dt.setMinutes(dt.getMinutes() + qty);
      hasExplicitTime = true;
    } else if (unit.startsWith("h")) {
      dt.setHours(dt.getHours() + qty);
      hasExplicitTime = true;
    } else if (unit.startsWith("d")) {
      dt.setDate(dt.getDate() + qty);
    } else if (unit.startsWith("w")) {
      dt.setDate(dt.getDate() + qty * 7);
    }
    dueDate = dt;
    working = working.replace(inRelMatch[0], " ");
  }

  // Extract explicit time (if not already set via "in X hours/mins")
  const timeInfo = extractTime(working);
  working = timeInfo.working;
  if (timeInfo.explicit) {
    hasExplicitTime = true;
  }

  // Extract date if not already set by relative "in N ..."
  if (!dueDate) {
    // A. ISO date: 2026-12-05
    const isoRe = /\b(?:(?:due|by|on|before)\s+)?(\d{4})-(\d{1,2})-(\d{1,2})\b/i;
    const isoMatch = working.match(isoRe);
    if (isoMatch) {
      const y = parseInt(isoMatch[1], 10);
      const mo = parseInt(isoMatch[2], 10) - 1;
      const d = parseInt(isoMatch[3], 10);
      dueDate = new Date(y, mo, d, 23, 59, 0, 0);
      working = working.replace(isoMatch[0], " ");
    }
  }

  if (!dueDate) {
    // B. Month name + day: "Dec 5", "December 5th, 2026"
    const mdyRe =
      /\b(?:(?:due|by|on|before)\s+)?(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b/i;
    const mdyMatch = working.match(mdyRe);
    if (mdyMatch) {
      const mo = MONTH_NAMES[mdyMatch[1].toLowerCase()];
      const d = parseInt(mdyMatch[2], 10);
      let y = mdyMatch[3] ? parseInt(mdyMatch[3], 10) : now.getFullYear();
      let candidate = new Date(y, mo, d, 23, 59, 0, 0);
      if (!mdyMatch[3] && candidate.getTime() < now.getTime() - 24 * 3600 * 1000) {
        candidate = new Date(y + 1, mo, d, 23, 59, 0, 0);
      }
      dueDate = candidate;
      working = working.replace(mdyMatch[0], " ");
    }
  }

  if (!dueDate) {
    // C. Day + Month name: "5 Dec", "5th of December 2026"
    const dmyRe =
      /\b(?:(?:due|by|on|before)\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?(?:,?\s+(\d{4}))?\b/i;
    const dmyMatch = working.match(dmyRe);
    if (dmyMatch) {
      const d = parseInt(dmyMatch[1], 10);
      const mo = MONTH_NAMES[dmyMatch[2].toLowerCase()];
      let y = dmyMatch[3] ? parseInt(dmyMatch[3], 10) : now.getFullYear();
      let candidate = new Date(y, mo, d, 23, 59, 0, 0);
      if (!dmyMatch[3] && candidate.getTime() < now.getTime() - 24 * 3600 * 1000) {
        candidate = new Date(y + 1, mo, d, 23, 59, 0, 0);
      }
      dueDate = candidate;
      working = working.replace(dmyMatch[0], " ");
    }
  }

  if (!dueDate) {
    // D. Slash date: DD/MM or DD/MM/YYYY (Australian default; flips if second part > 12)
    const slashRe = /\b(?:(?:due|by|on|before)\s+)?(\d{1,2})\/(\d{1,2})(?:\/(\d{2,4}))?\b/i;
    const slashMatch = working.match(slashRe);
    if (slashMatch) {
      let a = parseInt(slashMatch[1], 10);
      let b = parseInt(slashMatch[2], 10);
      let d = a;
      let mo = b - 1;
      if (b > 12 && a <= 12) {
        mo = a - 1;
        d = b;
      }
      if (mo >= 0 && mo <= 11 && d >= 1 && d <= 31) {
        let y = now.getFullYear();
        if (slashMatch[3]) {
          y = parseInt(slashMatch[3], 10);
          if (y < 100) y += 2000;
        }
        let candidate = new Date(y, mo, d, 23, 59, 0, 0);
        if (!slashMatch[3] && candidate.getTime() < now.getTime() - 24 * 3600 * 1000) {
          candidate = new Date(y + 1, mo, d, 23, 59, 0, 0);
        }
        dueDate = candidate;
        working = working.replace(slashMatch[0], " ");
      }
    }
  }

  if (!dueDate) {
    // E. Relative keywords: today, tonight, tomorrow, tmr, tmrw, end of week, eow
    const relWordRe = /\b(?:(?:due|by|on|before)\s+)?(today|tonight|tomorrow|tmrw|tmr|end of week|eow)\b/i;
    const relWordMatch = working.match(relWordRe);
    if (relWordMatch) {
      const kw = relWordMatch[1].toLowerCase();
      const dt = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 23, 59, 0, 0);
      if (kw === "tomorrow" || kw === "tmr" || kw === "tmrw") {
        dt.setDate(dt.getDate() + 1);
      } else if (kw === "end of week" || kw === "eow") {
        const diff = (5 - dt.getDay() + 7) % 7;
        dt.setDate(dt.getDate() + diff);
      }
      dueDate = dt;
      working = working.replace(relWordMatch[0], " ");
    }
  }

  if (!dueDate) {
    // F. Weekday names: "Thursday", "next Monday", "this Fri", "by Thu"
    const dayRe =
      /\b(?:(?:due|by|on|before)\s+)?(?:(this|next)\s+)?(mon(?:day)?|tue(?:s|sday)?|wed(?:s|nesday)?|thu(?:r|rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b/i;
    const dayMatch = working.match(dayRe);
    if (dayMatch) {
      const modifier = (dayMatch[1] || "").toLowerCase();
      const targetDay = DAY_NAMES[dayMatch[2].toLowerCase()];
      const currentDay = now.getDay();
      let delta = (targetDay - currentDay + 7) % 7;

      if (modifier === "next") {
        delta = delta === 0 ? 7 : delta + 7;
      } else if (delta === 0) {
        // Same weekday: keep today if explicit time is still in the future (or no explicit time -> 23:59 today)
        if (timeInfo.explicit) {
          const testToday = new Date(
            now.getFullYear(), now.getMonth(), now.getDate(),
            timeInfo.hours, timeInfo.minutes, 0, 0
          );
          if (testToday.getTime() <= now.getTime()) {
            delta = 7;
          }
        }
      }
      const dt = new Date(now.getFullYear(), now.getMonth(), now.getDate() + delta, 23, 59, 0, 0);
      dueDate = dt;
      working = working.replace(dayMatch[0], " ");
    }
  }

  // If explicit time was found without a date, attach it to today (or tomorrow if already passed)
  if (!dueDate && timeInfo.explicit) {
    const dt = new Date(
      now.getFullYear(), now.getMonth(), now.getDate(),
      timeInfo.hours, timeInfo.minutes, 0, 0
    );
    if (dt.getTime() <= now.getTime()) {
      dt.setDate(dt.getDate() + 1);
    }
    dueDate = dt;
  } else if (dueDate && timeInfo.explicit) {
    dueDate.setHours(timeInfo.hours, timeInfo.minutes, 0, 0);
  } else if (dueDate && !hasExplicitTime) {
    // Agreed default for date-only tasks: 11:59 PM on that day
    dueDate.setHours(23, 59, 0, 0);
  }

  const title = cleanTitle(working) || cleanTitle(original);
  const matched = matchCourse(original, courses);

  return {
    title,
    dueLocal: dueDate ? toLocalDateTimeInput(dueDate) : "",
    courseId: matched.courseId,
    courseName: matched.courseName,
    notes: "",
    detectedDate: Boolean(dueDate),
    detectedTime: hasExplicitTime,
  };
}

export function parsePastedInput(rawText, courses = [], now = new Date()) {
  if (!rawText || !rawText.trim()) return [];
  const lines = rawText
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l.length > 0);

  const parsed = [];
  for (const line of lines) {
    const item = parseSingleLine(line, courses, now);
    if (item && item.title) {
      parsed.push(item);
    }
  }
  return parsed;
}
