import {
  fromLocalDateTimeInput,
  parsePastedInput,
  toLocalDateTimeInput,
} from "/parser.js";

const AUTO_SYNC_INTERVAL_MS = 15 * 60 * 1000;
const NOTIF_CHECK_INTERVAL_MS = 30 * 1000;

const state = {
  courses: [],
  items: [],
  recentlyGraded: [],
  recentlyGradedExpanded: true,
  notifications: [],
  unreadCount: 0,
  firedAlerts: new Set(),
  meta: {},
  canvasBaseUrl: "",
  discordConfigured: false,
  sendingDigest: false,
  hide2026Subjects: true,
  hidden2026Count: 0,
  activeView: "upcoming", // upcoming | week | later | overdue | completed
  filters: {
    source: "all",
    course: "all",
    search: "",
    showUndated: false,
    quickWinsOnly: false,
  },
  quickAddExpanded: false,
  parsedDrafts: [],
  syncing: false,
  timersStarted: false,
  activeDetailKey: null,
  activeEstimateKey: null,
};

// DOM References
const el = {
  themeColorMeta: document.getElementById("themeColorMeta"),
  appleStatusBarMeta: document.getElementById("appleStatusBarMeta"),

  syncStatus: document.getElementById("syncStatus"),
  syncBtn: document.getElementById("syncBtn"),
  calendarBtn: document.getElementById("calendarBtn"),
  retrySyncBtn: document.getElementById("retrySyncBtn"),
  syncErrorBanner: document.getElementById("syncErrorBanner"),
  syncErrorText: document.getElementById("syncErrorText"),
  testNotifTopBtn: document.getElementById("testNotifTopBtn"),
  testNotifDrawerBtn: document.getElementById("testNotifDrawerBtn"),
  notifBellBtn: document.getElementById("notifBellBtn"),
  notifBadge: document.getElementById("notifBadge"),
  themeToggleBtn: document.getElementById("themeToggleBtn"),

  tabCountUpcoming: document.getElementById("tabCountUpcoming"),
  tabCountWeek: document.getElementById("tabCountWeek"),
  tabCountLater: document.getElementById("tabCountLater"),
  tabCountOverdue: document.getElementById("tabCountOverdue"),
  tabCountCompleted: document.getElementById("tabCountCompleted"),

  courseDropdown: document.getElementById("courseDropdown"),
  courseFilterBtn: document.getElementById("courseFilterBtn"),
  courseFilterLabel: document.getElementById("courseFilterLabel"),
  courseFilterMenu: document.getElementById("courseFilterMenu"),
  sourceDropdown: document.getElementById("sourceDropdown"),
  sourceFilterBtn: document.getElementById("sourceFilterBtn"),
  sourceFilterLabel: document.getElementById("sourceFilterLabel"),
  sourceFilterMenu: document.getElementById("sourceFilterMenu"),
  quickWinsBtn: document.getElementById("quickWinsBtn"),
  searchInput: document.getElementById("searchInput"),
  showUndatedToggle: document.getElementById("showUndatedToggle"),

  quickAddBar: document.getElementById("quickAddBar"),
  quickAddTrigger: document.getElementById("quickAddTrigger"),
  quickAddComposer: document.getElementById("quickAddComposer"),
  quickPasteInput: document.getElementById("quickPasteInput"),
  clearPasteBtn: document.getElementById("clearPasteBtn"),
  parsedPreview: document.getElementById("parsedPreview"),
  parsedCount: document.getElementById("parsedCount"),
  parsedList: document.getElementById("parsedList"),
  saveParsedBtn: document.getElementById("saveParsedBtn"),

  timeline: document.getElementById("timeline"),
  recentlyGradedSection: document.getElementById("recentlyGradedSection"),
  recentlyGradedToggle: document.getElementById("recentlyGradedToggle"),
  recentlyGradedCount: document.getElementById("recentlyGradedCount"),
  recentlyGradedList: document.getElementById("recentlyGradedList"),

  drawerBackdrop: document.getElementById("drawerBackdrop"),
  notifDrawer: document.getElementById("notifDrawer"),
  closeDrawerBtn: document.getElementById("closeDrawerBtn"),
  permStatus: document.getElementById("permStatus"),
  enablePermBtn: document.getElementById("enablePermBtn"),
  markAllReadBtn: document.getElementById("markAllReadBtn"),
  clearNotifsBtn: document.getElementById("clearNotifsBtn"),
  notifList: document.getElementById("notifList"),
  discordDigestStatus: document.getElementById("discordDigestStatus"),
  sendDiscordDigestBtn: document.getElementById("sendDiscordDigestBtn"),
  hide2026Toggle: document.getElementById("hide2026Toggle"),
  hide2026Status: document.getElementById("hide2026Status"),

  detailBackdrop: document.getElementById("detailBackdrop"),
  detailDrawer: document.getElementById("detailDrawer"),
  detailDragArea: document.getElementById("detailDragArea"),
  detailBadges: document.getElementById("detailBadges"),
  detailTitle: document.getElementById("detailTitle"),
  closeDetailBtn: document.getElementById("closeDetailBtn"),
  detailMetaGrid: document.getElementById("detailMetaGrid"),
  detailQuickActions: document.getElementById("detailQuickActions"),
  detailInstructionsHeading: document.getElementById("detailInstructionsHeading"),
  detailDescription: document.getElementById("detailDescription"),
  detailRubricSection: document.getElementById("detailRubricSection"),
  detailRubricTotal: document.getElementById("detailRubricTotal"),
  detailRubricList: document.getElementById("detailRubricList"),
  detailFooter: document.getElementById("detailFooter"),
  detailCanvasLink: document.getElementById("detailCanvasLink"),

  editModalBackdrop: document.getElementById("editModalBackdrop"),
  closeEditModalBtn: document.getElementById("closeEditModalBtn"),
  cancelEditBtn: document.getElementById("cancelEditBtn"),
  editTaskForm: document.getElementById("editTaskForm"),
  editTaskId: document.getElementById("editTaskId"),
  editTaskTitle: document.getElementById("editTaskTitle"),
  editTaskDue: document.getElementById("editTaskDue"),
  editTaskCourse: document.getElementById("editTaskCourse"),
  editTaskNotes: document.getElementById("editTaskNotes"),

  calendarModalBackdrop: document.getElementById("calendarModalBackdrop"),
  closeCalendarModalBtn: document.getElementById("closeCalendarModalBtn"),
  doneCalendarModalBtn: document.getElementById("doneCalendarModalBtn"),
  calendarFeedUrl: document.getElementById("calendarFeedUrl"),
  copyCalendarUrlBtn: document.getElementById("copyCalendarUrlBtn"),

  estimatePopover: document.getElementById("estimatePopover"),
  estimatePopoverSource: document.getElementById("estimatePopoverSource"),
  estimatePopoverReason: document.getElementById("estimatePopoverReason"),
  estimatePresetGrid: document.getElementById("estimatePresetGrid"),
  estimateResetBtn: document.getElementById("estimateResetBtn"),

  toastContainer: document.getElementById("toastContainer"),
};

// ---------------- Formatting & Utilities ----------------

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatCourseName(rawName) {
  if (!rawName) return "";
  let cleaned = String(rawName).trim();
  // Remove leading year/stage prefixes like "Year 12 ", "Yr 11 ", "Stage 6 ", "2026 "
  cleaned = cleaned.replace(/^(?:20\d{2}\s*[-–:]?\s*)?(?:(?:year|yr)\s*\d{1,2}|stage\s*\d)\s*[-–:]?\s*/i, "");
  // Remove trailing academic year / term markers like " 2027", " (2026)", " - 2027", " Term 4"
  cleaned = cleaned.replace(/\s*(?:[-–]\s*)?(?:\(?\s*20\d{2}\s*\)?|\bterm\s*\d\b|\bsem(?:ester)?\s*\d\b)\s*$/i, "");
  // Second pass in case both a term and year trailed
  cleaned = cleaned.replace(/\s*(?:[-–]\s*)?\(?\s*20\d{2}\s*\)?\s*$/i, "");
  cleaned = cleaned.replace(/\s+/g, " ").trim();
  return cleaned || String(rawName).trim();
}

function buildDisambiguatedCourseLabels(courses) {
  const baseNames = new Map();
  const counts = new Map();
  for (const c of courses) {
    const clean = formatCourseName(c.name);
    baseNames.set(String(c.id), clean);
    counts.set(clean.toLowerCase(), (counts.get(clean.toLowerCase()) || 0) + 1);
  }
  const labels = new Map();
  for (const c of courses) {
    const id = String(c.id);
    const clean = baseNames.get(id);
    if ((counts.get(clean.toLowerCase()) || 0) > 1) {
      const yearMatch = String(c.name || "").match(/\b(20\d{2})\b/);
      labels.set(id, yearMatch ? `${clean} (${yearMatch[1]})` : c.name);
    } else {
      labels.set(id, clean);
    }
  }
  return labels;
}

function extractWeighting(item) {
  const plainFromHtml = (item.description_html || "").replace(/<[^>]+>/g, " ");
  const text = `${item.title || ""} ${item.notes || ""} ${plainFromHtml}`;
  if (!text.trim()) return "";

  const patterns = [
    /\bweight(?:ing)?\s*[:=\-–]?\s*(\d{1,3}(?:\.\d+)?)\s*%/i,
    /\bworth\s+(\d{1,3}(?:\.\d+)?)\s*%/i,
    /(\d{1,3}(?:\.\d+)?)\s*%\s*(?:weighting|weight|of\s+(?:final|total|course|overall|assessment))/i,
  ];
  for (const re of patterns) {
    const m = text.match(re);
    if (m) {
      const val = parseFloat(m[1]);
      if (val > 0 && val <= 100) {
        return `${Number.isInteger(val) ? val : val}%`;
      }
    }
  }
  return "";
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || data.sync?.error || `HTTP ${res.status}`);
    err.status = res.status;
    err.payload = data;
    throw err;
  }
  return data;
}

function showToast(title, body = "", variant = "info") {
  const node = document.createElement("div");
  node.className = `toast ${variant === "overdue" ? "toast-overdue" : variant === "today" ? "toast-today" : variant === "success" ? "toast-success" : ""}`;
  node.innerHTML = `<div class="toast-title">${escapeHtml(title)}</div>${body ? `<div class="toast-body">${escapeHtml(body)}</div>` : ""}`;
  el.toastContainer.appendChild(node);
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transform = "translateY(8px)";
    node.style.transition = "opacity 0.2s ease, transform 0.2s ease";
    setTimeout(() => node.remove(), 220);
  }, 4500);
}

function formatRelativeTime(isoStr) {
  if (!isoStr) return "";
  const now = new Date();
  const dt = new Date(isoStr);
  const diffMs = dt.getTime() - now.getTime();
  const absMs = Math.abs(diffMs);
  const mins = Math.round(absMs / 60000);
  const hours = Math.floor(absMs / 3600000);
  const remMins = Math.floor((absMs % 3600000) / 60000);

  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const startOfDueDay = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate());
  const calendarDays = Math.round((startOfDueDay.getTime() - startOfToday.getTime()) / 86400000);

  if (diffMs < 0) {
    if (mins < 1) return "Overdue";
    if (mins < 60) return `-${mins}m`;
    if (hours < 24) return `-${hours}h`;
    const pastDays = Math.max(1, Math.abs(calendarDays));
    return `-${pastDays}d overdue`;
  }
  if (mins < 1) return "Due now";
  if (mins < 60) return `in ${mins}m`;
  if (calendarDays === 0) {
    return remMins > 0 && hours < 6 ? `in ${hours}h ${remMins}m` : `in ${hours}h`;
  }
  if (calendarDays === 1) return "Tomorrow";
  if (calendarDays < 7) return `in ${calendarDays}d`;
  return `in ${calendarDays}d`;
}

function formatExactDue(isoStr) {
  if (!isoStr) return "No due date";
  const dt = new Date(isoStr);
  const sameYear = dt.getFullYear() === new Date().getFullYear();
  return dt.toLocaleString(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
    ...(sameYear ? {} : { year: "numeric" }),
    hour: "numeric",
    minute: "2-digit",
  });
}

function formatAgo(isoStr) {
  if (!isoStr) return "Never";
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(isoStr).getTime()) / 1000));
  if (diffSec < 10) return "just now";
  if (diffSec < 60) return `${diffSec}s ago`;
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.floor(hrs / 24)}d ago`;
}

function formatEstimateLabel(minutes) {
  if (minutes == null || Number.isNaN(Number(minutes))) return "";
  const m = Math.max(15, Math.round(Number(minutes)));
  if (m >= 360) return "~6h+";
  if (m < 60) return `~${m}m`;
  const hrs = Math.floor(m / 60);
  const rem = m % 60;
  return rem > 0 ? `~${hrs}h ${rem}m` : `~${hrs}h`;
}

function formatWorkloadTotal(totalMinutes) {
  const m = Math.round(Number(totalMinutes) || 0);
  if (m <= 0) return "";
  if (m < 60) return `~${m}m`;
  const hrs = Math.floor(m / 60);
  const rem = m % 60;
  return rem > 0 ? `~${hrs}h ${rem}m` : `~${hrs}h`;
}

// ---------------- Theme ----------------

function applyThemeMeta(theme) {
  if (el.themeColorMeta) {
    el.themeColorMeta.setAttribute("content", theme === "dark" ? "#0D0F12" : "#FAFAFA");
  }
  if (el.appleStatusBarMeta) {
    el.appleStatusBarMeta.setAttribute("content", theme === "dark" ? "black-translucent" : "default");
  }
}

function initTheme() {
  const saved = localStorage.getItem("canvasTrackerTheme") || "light";
  document.documentElement.setAttribute("data-theme", saved);
  applyThemeMeta(saved);
}

function toggleTheme() {
  const cur = document.documentElement.getAttribute("data-theme") || "light";
  const next = cur === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  localStorage.setItem("canvasTrackerTheme", next);
  applyThemeMeta(next);
}

// ---------------- Data Loading & Sync ----------------

function applyDashboardData(data) {
  state.courses = data.courses || [];
  state.items = data.items || [];
  state.recentlyGraded = data.recently_graded || [];
  state.notifications = data.notifications || [];
  state.unreadCount = data.unread_count || 0;
  state.firedAlerts = new Set(data.fired_alerts || []);
  state.meta = data.meta || {};
  state.canvasBaseUrl = data.canvas_base_url || "";
  if (typeof data.discord_configured === "boolean") {
    state.discordConfigured = data.discord_configured;
  }
  if (typeof data.hide_2026_subjects === "boolean") {
    state.hide2026Subjects = data.hide_2026_subjects;
  }
  if (typeof data.hidden_2026_count === "number") {
    state.hidden2026Count = data.hidden_2026_count;
  }

  populateCourseDropdowns();
  renderSyncStatus();
  renderDiscordStatus();
  renderSubjectFilterSetting();
  renderDashboard();
  renderRecentlyGraded();
  renderNotifications();
  if (state.activeDetailKey) {
    renderDetailDrawer();
  }
}

async function loadDashboard() {
  try {
    const data = await apiFetch("/api/dashboard");
    applyDashboardData(data);
    checkDueNotifications();
  } catch (err) {
    showToast("Failed to load dashboard", err.message, "overdue");
  }
}

async function syncCanvas({ silent = false } = {}) {
  if (state.syncing) return;
  state.syncing = true;
  el.syncBtn.disabled = true;
  el.syncBtn.classList.add("spinning");
  el.syncStatus.textContent = "Syncing…";

  try {
    const res = await apiFetch("/api/sync", { method: "POST" });
    applyDashboardData(res.dashboard);
    el.syncErrorBanner.classList.add("hidden");
    if (!silent) {
      const c = res.sync.counts || { courses: 0, items: 0 };
      const upd = res.sync.updates || {};
      const extra = [];
      if (upd.new_assignments > 0) extra.push(`${upd.new_assignments} new`);
      if (upd.new_grades > 0) extra.push(`${upd.new_grades} graded`);
      const suffix = extra.length ? ` (${extra.join(", ")})` : "";
      showToast("Canvas Synced", `${c.courses} subjects · ${c.items} items${suffix}`, "success");
    }
    checkDueNotifications();
  } catch (err) {
    if (err.payload?.dashboard) {
      applyDashboardData(err.payload.dashboard);
    }
    el.syncErrorText.textContent = err.message;
    el.syncErrorBanner.classList.remove("hidden");
    renderSyncStatus();
    if (!silent) {
      showToast("Canvas Sync Error", err.message, "overdue");
    }
  } finally {
    state.syncing = false;
    el.syncBtn.disabled = false;
    el.syncBtn.classList.remove("spinning");
  }
}

function renderSyncStatus() {
  const lastAt = state.meta.last_sync_at;
  const lastErr = state.meta.last_sync_error;
  const courseCount = state.courses.length;
  if (lastAt) {
    el.syncStatus.textContent = `Synced ${formatAgo(lastAt)} · ${courseCount} subjects`;
  } else {
    el.syncStatus.textContent = "Not yet synced";
  }
  if (state.meta.last_sync_status === "error" && lastErr) {
    el.syncErrorText.textContent = lastErr;
    el.syncErrorBanner.classList.remove("hidden");
  } else {
    el.syncErrorBanner.classList.add("hidden");
  }
}

// ---------------- Course & Source Custom Dropdowns ----------------

const SOURCE_OPTIONS = [
  { value: "all", label: "All sources" },
  { value: "canvas", label: "Canvas only" },
  { value: "custom", label: "Custom only" },
];

const CHECK_ICON_SVG = `<svg class="filter-dropdown-check" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"></polyline></svg>`;

function closeFilterDropdowns() {
  if (el.courseFilterMenu) el.courseFilterMenu.classList.add("hidden");
  if (el.courseFilterBtn) el.courseFilterBtn.setAttribute("aria-expanded", "false");
  if (el.sourceFilterMenu) el.sourceFilterMenu.classList.add("hidden");
  if (el.sourceFilterBtn) el.sourceFilterBtn.setAttribute("aria-expanded", "false");
}

function toggleFilterDropdown(which) {
  const isCourse = which === "course";
  const btn = isCourse ? el.courseFilterBtn : el.sourceFilterBtn;
  const menu = isCourse ? el.courseFilterMenu : el.sourceFilterMenu;
  if (!btn || !menu) return;
  const willOpen = menu.classList.contains("hidden");
  closeFilterDropdowns();
  if (willOpen) {
    menu.classList.remove("hidden");
    btn.setAttribute("aria-expanded", "true");
  }
}

function renderSourceDropdown() {
  if (!el.sourceFilterMenu || !el.sourceFilterLabel || !el.sourceFilterBtn) return;
  const current = state.filters.source || "all";
  const activeOpt = SOURCE_OPTIONS.find((o) => o.value === current) || SOURCE_OPTIONS[0];
  el.sourceFilterLabel.textContent = activeOpt.label;
  el.sourceFilterBtn.classList.toggle("is-filtered", current !== "all");

  el.sourceFilterMenu.innerHTML = SOURCE_OPTIONS.map((opt) => {
    const sel = opt.value === current;
    return `
      <button type="button" class="filter-dropdown-item ${sel ? "selected" : ""}" role="option" aria-selected="${sel ? "true" : "false"}" data-source-value="${escapeHtml(opt.value)}">
        <span class="filter-dropdown-item-main">${escapeHtml(opt.label)}</span>
        ${CHECK_ICON_SVG}
      </button>
    `;
  }).join("");
}

function populateCourseDropdowns() {
  const labels = buildDisambiguatedCourseLabels(state.courses);
  const items = [
    { value: "all", label: "All subjects", color: "" },
    ...state.courses.map((c) => ({
      value: String(c.id),
      label: labels.get(String(c.id)) || formatCourseName(c.name),
      color: c.color || "#2563EB",
    })),
    { value: "__none__", label: "General / No subject", color: "" },
  ];

  if (!items.some((i) => i.value === String(state.filters.course))) {
    state.filters.course = "all";
  }

  const active = items.find((i) => i.value === String(state.filters.course)) || items[0];
  if (el.courseFilterLabel && el.courseFilterBtn) {
    el.courseFilterLabel.textContent = active.label;
    el.courseFilterBtn.classList.toggle("is-filtered", active.value !== "all");
  }

  if (el.courseFilterMenu) {
    el.courseFilterMenu.innerHTML = items
      .map((opt) => {
        const sel = opt.value === String(state.filters.course);
        const dot = opt.color
          ? `<span class="filter-dropdown-dot" style="background:${escapeHtml(opt.color)}"></span>`
          : "";
        return `
          <button type="button" class="filter-dropdown-item ${sel ? "selected" : ""}" role="option" aria-selected="${sel ? "true" : "false"}" data-course-value="${escapeHtml(opt.value)}">
            <span class="filter-dropdown-item-main">${dot}${escapeHtml(opt.label)}</span>
            ${CHECK_ICON_SVG}
          </button>
        `;
      })
      .join("");
  }

  renderSourceDropdown();

  const modalOptions = ['<option value="">No subject</option>'];
  for (const c of state.courses) {
    const label = labels.get(String(c.id)) || formatCourseName(c.name);
    modalOptions.push(`<option value="${escapeHtml(c.id)}">${escapeHtml(label)}</option>`);
  }
  el.editTaskCourse.innerHTML = modalOptions.join("");
}

function buildCourseSelectHtml(selectedId) {
  const labels = buildDisambiguatedCourseLabels(state.courses);
  const opts = ['<option value="">No subject</option>'];
  for (const c of state.courses) {
    const sel = String(c.id) === String(selectedId) ? " selected" : "";
    const label = labels.get(String(c.id)) || formatCourseName(c.name);
    opts.push(`<option value="${escapeHtml(c.id)}"${sel}>${escapeHtml(label)}</option>`);
  }
  return opts.join("");
}

// ---------------- Expandable Single-Line Quick-Add Bar ----------------

function expandQuickAdd() {
  if (state.quickAddExpanded) {
    el.quickPasteInput.focus();
    return;
  }
  state.quickAddExpanded = true;
  el.quickAddBar.classList.add("is-expanded");
  el.quickAddTrigger.classList.add("hidden");
  el.quickAddTrigger.setAttribute("aria-expanded", "true");
  el.quickAddComposer.classList.remove("hidden");
  el.quickPasteInput.focus();
}

function collapseQuickAdd({ clear = false } = {}) {
  if (clear) {
    el.quickPasteInput.value = "";
    state.parsedDrafts = [];
    el.parsedPreview.classList.add("hidden");
    el.parsedList.innerHTML = "";
    el.saveParsedBtn.disabled = true;
    el.saveParsedBtn.textContent = "Save Task";
  }
  state.quickAddExpanded = false;
  el.quickAddBar.classList.remove("is-expanded");
  el.quickAddComposer.classList.add("hidden");
  el.quickAddTrigger.classList.remove("hidden");
  el.quickAddTrigger.setAttribute("aria-expanded", "false");
}

function updateQuickPastePreview() {
  const text = el.quickPasteInput.value;
  const parsed = parsePastedInput(text, state.courses, new Date());
  state.parsedDrafts = parsed;

  if (!parsed.length) {
    el.parsedPreview.classList.add("hidden");
    el.parsedList.innerHTML = "";
    el.saveParsedBtn.disabled = true;
    el.saveParsedBtn.textContent = "Save Task";
    return;
  }

  el.parsedPreview.classList.remove("hidden");
  el.saveParsedBtn.disabled = false;
  renderParsedDrafts();
}

function renderParsedDrafts() {
  const drafts = state.parsedDrafts;
  if (!drafts.length) {
    el.parsedPreview.classList.add("hidden");
    el.parsedList.innerHTML = "";
    el.saveParsedBtn.disabled = true;
    el.saveParsedBtn.textContent = "Save Task";
    return;
  }

  el.parsedCount.textContent =
    drafts.length === 1 ? "1 task parsed — tweak before saving" : `${drafts.length} tasks parsed — tweak before saving`;
  el.saveParsedBtn.textContent = drafts.length === 1 ? "Save Task" : `Save All (${drafts.length})`;
  el.saveParsedBtn.disabled = false;

  el.parsedList.innerHTML = drafts
    .map(
      (d, idx) => `
      <div class="parsed-row" data-draft-idx="${idx}">
        <input
          type="text"
          class="text-input draft-title"
          value="${escapeHtml(d.title)}"
          placeholder="Task title"
          aria-label="Parsed task title"
        />
        <input
          type="datetime-local"
          class="text-input draft-due"
          value="${escapeHtml(d.dueLocal)}"
          aria-label="Parsed due date and time"
        />
        <select class="select-input draft-course" aria-label="Subject">
          ${buildCourseSelectHtml(d.courseId)}
        </select>
        <button type="button" class="parsed-remove-btn" data-remove-idx="${idx}" title="Remove this task" aria-label="Remove parsed task">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <line x1="18" y1="6" x2="6" y2="18"></line>
            <line x1="6" y1="6" x2="18" y2="18"></line>
          </svg>
        </button>
      </div>
    `
    )
    .join("");
}

async function saveParsedDrafts() {
  const rows = [...el.parsedList.querySelectorAll(".parsed-row")];
  const payloadTasks = [];

  for (const row of rows) {
    const title = row.querySelector(".draft-title").value.trim();
    const dueLocal = row.querySelector(".draft-due").value;
    const courseSelect = row.querySelector(".draft-course");
    const courseId = courseSelect.value || null;
    const matchedCourse = courseId
      ? state.courses.find((c) => String(c.id) === String(courseId))
      : null;
    const courseName = matchedCourse ? matchedCourse.name : "";
    if (!title) continue;
    payloadTasks.push({
      title,
      due_at: fromLocalDateTimeInput(dueLocal),
      course_id: courseId,
      course_name: courseName,
      notes: "",
    });
  }

  if (!payloadTasks.length) {
    showToast("Add a task title first", "Type or paste at least one homework task.", "today");
    return;
  }

  el.saveParsedBtn.disabled = true;
  try {
    await apiFetch("/api/tasks", {
      method: "POST",
      body: JSON.stringify({ tasks: payloadTasks }),
    });
    collapseQuickAdd({ clear: true });
    await loadDashboard();
    showToast(
      payloadTasks.length === 1 ? "Task added" : `${payloadTasks.length} tasks added`,
      payloadTasks[0].title,
      "success"
    );
  } catch (err) {
    showToast("Could not save task", err.message, "overdue");
    el.saveParsedBtn.disabled = false;
  }
}

// ---------------- Dashboard Grouping & Flat Hairline Rendering ----------------

function classifyItem(item, now) {
  if (item.completed) return "completed";
  if (!item.due_at) return "later";

  const due = new Date(item.due_at);
  if (due.getTime() < now.getTime()) return "overdue";

  const endOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 23, 59, 59, 999);
  if (due.getTime() <= endOfToday.getTime()) return "today";

  const endOfWeek = new Date(endOfToday.getTime() + 7 * 86400000);
  if (due.getTime() <= endOfWeek.getTime()) return "week";

  return "later";
}

function getFilteredItems() {
  const { source, course, search, showUndated, quickWinsOnly } = state.filters;
  const q = search.trim().toLowerCase();

  return state.items.filter((item) => {
    if (source !== "all" && item.source !== source) return false;
    if (course === "__none__") {
      if (item.course_id) return false;
    } else if (course !== "all") {
      if (String(item.course_id || "") !== String(course)) return false;
    }
    if (!showUndated && item.source === "canvas" && !item.due_at) return false;
    if (quickWinsOnly && !item.completed) {
      if (item.estimated_minutes == null || Number(item.estimated_minutes) > 30) {
        return false;
      }
    }
    if (q) {
      const hay = `${item.title} ${item.course_name} ${formatCourseName(item.course_name)} ${item.notes}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function sortItemsByDue(items) {
  return [...items].sort((a, b) => {
    if (!a.due_at && !b.due_at) return a.title.localeCompare(b.title);
    if (!a.due_at) return 1;
    if (!b.due_at) return -1;
    return new Date(a.due_at).getTime() - new Date(b.due_at).getTime();
  });
}

function renderTaskRow(item, bucket) {
  const isCanvas = item.source === "canvas";
  const isOverdue = bucket === "overdue";
  const isToday = bucket === "today";

  const rowClasses = [
    "task-row",
    item.completed ? "is-completed" : "",
  ]
    .filter(Boolean)
    .join(" ");

  const cleanCourse = formatCourseName(item.course_name);
  const weighting = extractWeighting(item);
  const subjectColor = item.course_color || (isCanvas ? "#2563EB" : "#6D28D9");

  const metaParts = [];
  if (cleanCourse) {
    metaParts.push(`<span class="subject-label">${escapeHtml(cleanCourse)}</span>`);
  }
  if (!isCanvas) {
    metaParts.push(`<span class="meta-pill meta-pill-custom">Custom</span>`);
  }
  if (weighting) {
    metaParts.push(`<span class="meta-pill meta-pill-weight meta-pill-mono">${escapeHtml(weighting)}</span>`);
  }
  if (isCanvas && item.points_possible != null && Number(item.points_possible) > 0) {
    metaParts.push(`<span class="meta-pill meta-pill-mono">${escapeHtml(formatPointsValue(item.points_possible))}</span>`);
  }
  if (isCanvas && item.canvas_submitted) {
    metaParts.push(`<span class="meta-pill meta-pill-submitted">Submitted</span>`);
  }
  if (isCanvas && Array.isArray(item.rubric) && item.rubric.length > 0) {
    metaParts.push(`<span class="meta-pill meta-pill-mono">Rubric</span>`);
  }
  if (item.muted) {
    metaParts.push(`<span class="meta-pill meta-pill-muted">Muted</span>`);
  }

  const relativeClass = isOverdue
    ? "urgent-overdue"
    : isToday
      ? "urgent-today"
      : bucket === "week"
        ? "urgent-week"
        : "";

  const relativeLabel = item.completed
    ? "Done"
    : item.due_at
      ? formatRelativeTime(item.due_at)
      : "Undated";

  const muteIcon = item.muted
    ? `<svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
         <path d="M13.73 21a2 2 0 0 1-3.46 0"></path>
         <path d="M18.63 13A17.89 17.89 0 0 1 18 8"></path>
         <path d="M6.26 6.26A5.86 5.86 0 0 0 6 8c0 7-3 9-3 9h14"></path>
         <path d="M18 8a6 6 0 0 0-9.33-5"></path>
         <line x1="1" y1="1" x2="23" y2="23"></line>
       </svg>`
    : `<svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
         <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"></path>
         <path d="M13.73 21a2 2 0 0 1-3.46 0"></path>
       </svg>`;

  const canvasLinkAction =
    isCanvas && item.html_url
      ? `<a class="mini-action-btn" href="${escapeHtml(item.html_url)}" target="_blank" rel="noopener noreferrer" title="Open in Canvas" aria-label="Open in Canvas">
           <svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
             <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path>
             <polyline points="15 3 21 3 21 9"></polyline>
             <line x1="10" y1="14" x2="21" y2="3"></line>
           </svg>
         </a>`
      : "";

  const customActions = !isCanvas
    ? `
      <button type="button" class="mini-action-btn" data-action="edit" data-id="${escapeHtml(item.id)}" title="Edit task" aria-label="Edit task">
        <svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"></path>
          <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"></path>
        </svg>
      </button>
      <button type="button" class="mini-action-btn danger" data-action="delete" data-id="${escapeHtml(item.id)}" title="Delete task" aria-label="Delete task">
        <svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <polyline points="3 6 5 6 21 6"></polyline>
          <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path>
          <path d="M10 11v6"></path>
          <path d="M14 11v6"></path>
        </svg>
      </button>
    `
    : "";

  const estMinutes = item.estimated_minutes;
  const estLabel = !item.completed && estMinutes != null ? formatEstimateLabel(estMinutes) : "";
  const estReason = item.estimate_reason || "Estimated study time — click to adjust";
  const estClasses = [
    "estimate-pill",
    estMinutes != null && Number(estMinutes) <= 30 ? "is-quick-win" : "",
    item.is_manual_estimate ? "is-manual" : "",
  ]
    .filter(Boolean)
    .join(" ");

  const estimatePillHtml = estLabel
    ? `<button
         type="button"
         class="${estClasses}"
         data-action="edit-estimate"
         data-task-key="${escapeHtml(item.task_key)}"
         title="${escapeHtml(estReason)}"
         aria-label="Estimated time ${escapeHtml(estLabel)}. ${escapeHtml(estReason)}"
       >
         <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
           <circle cx="12" cy="12" r="10"></circle>
           <polyline points="12 6 12 12 16 14"></polyline>
         </svg>
         <span>${escapeHtml(estLabel)}</span>
       </button>`
    : "";

  return `
    <article
      class="${rowClasses}"
      style="--subject-color:${escapeHtml(subjectColor)}"
      data-task-key="${escapeHtml(item.task_key)}"
      tabindex="0"
      role="button"
      aria-label="View details for ${escapeHtml(item.title)}"
    >
      <div class="task-left">
        <button
          type="button"
          class="check-btn ${item.completed ? "checked" : ""}"
          data-action="toggle-complete"
          data-source="${escapeHtml(item.source)}"
          data-id="${escapeHtml(item.id)}"
          data-completed="${item.completed ? "1" : "0"}"
          title="${item.completed ? "Mark incomplete" : "Mark complete"}"
          aria-label="${item.completed ? "Mark incomplete" : "Mark complete"}"
        >
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="20 6 9 17 4 12"></polyline>
          </svg>
        </button>
        <div class="task-body">
          <div class="task-title-row">
            <span class="task-title">${escapeHtml(item.title)}</span>
          </div>
          ${metaParts.length ? `<div class="task-meta">${metaParts.join("")}</div>` : ""}
        </div>
      </div>

      <div class="task-right">
        ${estimatePillHtml}
        <div class="due-block">
          <div class="due-relative ${relativeClass}">${escapeHtml(relativeLabel)}</div>
          <div class="due-exact">${escapeHtml(formatExactDue(item.due_at))}</div>
        </div>
        <div class="task-actions">
          ${canvasLinkAction}
          <button
            type="button"
            class="mini-action-btn ${item.muted ? "is-muted" : ""}"
            data-action="toggle-mute"
            data-source="${escapeHtml(item.source)}"
            data-id="${escapeHtml(item.id)}"
            data-muted="${item.muted ? "1" : "0"}"
            title="${item.muted ? "Unmute notifications for this task" : "Mute notifications for this task"}"
            aria-label="${item.muted ? "Unmute notifications" : "Mute notifications"}"
          >
            ${muteIcon}
          </button>
          ${customActions}
        </div>
      </div>
    </article>
  `;
}

function renderDashboard() {
  const now = new Date();
  const filtered = getFilteredItems();

  const buckets = {
    overdue: [],
    today: [],
    week: [],
    later: [],
    completed: [],
  };

  for (const item of filtered) {
    buckets[classifyItem(item, now)].push(item);
  }

  for (const key of Object.keys(buckets)) {
    buckets[key] = sortItemsByDue(buckets[key]);
  }
  buckets.completed.reverse();

  const upcomingCount = buckets.overdue.length + buckets.today.length + buckets.week.length + buckets.later.length;
  const thisWeekCount = buckets.today.length + buckets.week.length;

  el.tabCountUpcoming.textContent = String(upcomingCount);
  el.tabCountWeek.textContent = String(thisWeekCount);
  el.tabCountLater.textContent = String(buckets.later.length);
  el.tabCountOverdue.textContent = String(buckets.overdue.length);
  el.tabCountCompleted.textContent = String(buckets.completed.length);

  const overdueTab = document.querySelector('.view-tab[data-view="overdue"]');
  if (overdueTab) {
    overdueTab.classList.toggle("has-items", buckets.overdue.length > 0);
  }

  let groupsToRender = [];
  if (state.activeView === "upcoming") {
    groupsToRender = [
      { key: "overdue", id: "group-overdue", label: "Overdue", cls: "group-overdue" },
      { key: "today", id: "group-today", label: "Due Today", cls: "group-today" },
      { key: "week", id: "group-week", label: "This Week", cls: "group-week" },
      { key: "later", id: "group-later", label: "Later", cls: "group-later" },
    ];
  } else if (state.activeView === "week") {
    groupsToRender = [
      { key: "today", id: "group-today", label: "Due Today", cls: "group-today" },
      { key: "week", id: "group-week", label: "This Week", cls: "group-week" },
    ];
  } else if (state.activeView === "later") {
    groupsToRender = [{ key: "later", id: "group-later", label: "Later", cls: "group-later" }];
  } else if (state.activeView === "overdue") {
    groupsToRender = [{ key: "overdue", id: "group-overdue", label: "Overdue", cls: "group-overdue" }];
  } else if (state.activeView === "completed") {
    groupsToRender = [{ key: "completed", id: "group-completed", label: "Completed", cls: "group-completed" }];
  }

  const htmlParts = [];
  let visibleCount = 0;

  for (const g of groupsToRender) {
    const list = buckets[g.key];
    visibleCount += list.length;
    if (!list.length) continue;
    let workloadHtml = "";
    if (g.key !== "completed") {
      const totalMins = list.reduce((sum, it) => sum + (Number(it.estimated_minutes) || 0), 0);
      const totalStr = formatWorkloadTotal(totalMins);
      if (totalStr) {
        workloadHtml = `<span class="group-workload">· ${escapeHtml(totalStr)}</span>`;
      }
    }
    htmlParts.push(`
      <div class="timeline-group ${g.cls}" id="${g.id}">
        <div class="group-header">
          <span class="group-indicator"></span>
          <h3 class="group-title">${g.label}</h3>
          <span class="group-count">${list.length}</span>
          ${workloadHtml}
        </div>
        <div class="group-list">
          ${list.map((item) => renderTaskRow(item, g.key)).join("")}
        </div>
      </div>
    `);
  }

  if (visibleCount === 0) {
    const emptyTitle =
      state.activeView === "overdue"
        ? "No overdue items"
        : state.activeView === "completed"
          ? "No completed tasks yet"
          : "All caught up";
    const emptyDesc =
      state.activeView === "overdue"
        ? "Nothing is past its deadline right now."
        : state.activeView === "completed"
          ? "Completed Canvas submissions and checked-off tasks will appear here."
          : "No assignments match your current filter. Click + above to add a task or sync Canvas.";
    htmlParts.push(`
      <div class="empty-state">
        <h3>${emptyTitle}</h3>
        <p>${emptyDesc}</p>
      </div>
    `);
  }

  el.timeline.innerHTML = htmlParts.join("");
}

function formatGradedAgo(isoStr) {
  if (!isoStr) return "Graded";
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(isoStr).getTime()) / 1000));
  if (diffSec < 60) return "Graded just now";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `Graded ${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `Graded ${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days < 14) return `Graded ${days}d ago`;
  const weeks = Math.floor(days / 7);
  return `Graded ${weeks}w ago`;
}

function formatGradedScore(item) {
  const score = item.score;
  const pts = item.points_possible;
  const grade = (item.grade || "").trim();

  let label = "Graded";
  let pct = null;

  if (score != null && !Number.isNaN(Number(score)) && pts != null && Number(pts) > 0) {
    const sVal = Number(score);
    const pVal = Number(pts);
    pct = Math.round((sVal / pVal) * 100);
    const sStr = Number.isInteger(sVal) ? String(sVal) : String(Number(sVal.toFixed(1)));
    const pStr = Number.isInteger(pVal) ? String(pVal) : String(Number(pVal.toFixed(1)));
    if (grade.endsWith("%") || pVal === 100) {
      label = `${pct}%`;
    } else {
      label = `${sStr} / ${pStr}`;
    }
  } else if (grade && Number.isNaN(Number(grade))) {
    label = grade.charAt(0).toUpperCase() + grade.slice(1);
    const low = grade.toLowerCase();
    if (low === "complete" || low === "pass" || low.startsWith("a")) {
      pct = 100;
    } else if (low === "incomplete" || low === "fail") {
      pct = 0;
    }
  } else if (score != null && !Number.isNaN(Number(score)) && Number(score) > 0) {
    const sVal = Number(score);
    const sStr = Number.isInteger(sVal) ? String(sVal) : String(Number(sVal.toFixed(1)));
    label = `${sStr} pts`;
  } else if (grade) {
    label = grade;
  }

  let tone = "";
  if (pct != null) {
    tone = pct >= 80 ? "score-high" : pct >= 60 ? "score-mid" : "score-low";
  }

  const tooltip = pct != null ? `${label} (${pct}%)` : label;
  return { label, tone, tooltip };
}

function renderRecentlyGraded() {
  if (!el.recentlyGradedSection || !el.recentlyGradedList) return;

  const selectedCourse = state.filters.course;
  const query = state.filters.search.trim().toLowerCase();

  let list = state.recentlyGraded || [];
  if (selectedCourse && selectedCourse !== "all" && selectedCourse !== "__none__") {
    list = list.filter((g) => String(g.course_id || "") === String(selectedCourse));
  }
  if (query) {
    list = list.filter((g) => {
      const hay = `${g.title} ${g.course_name} ${g.short_course_name} ${g.submission_comment}`.toLowerCase();
      return hay.includes(query);
    });
  }

  if (!list.length) {
    el.recentlyGradedSection.classList.add("hidden");
    el.recentlyGradedList.innerHTML = "";
    return;
  }

  el.recentlyGradedSection.classList.remove("hidden");
  el.recentlyGradedCount.textContent = String(list.length);
  el.recentlyGradedToggle.setAttribute("aria-expanded", state.recentlyGradedExpanded ? "true" : "false");
  el.recentlyGradedList.classList.toggle("hidden", !state.recentlyGradedExpanded);

  el.recentlyGradedList.innerHTML = list
    .map((item) => {
      const subject = item.short_course_name || formatCourseName(item.course_name);
      const color = item.course_color || "#2563EB";
      const { label, tone, tooltip } = formatGradedScore(item);
      const comment = (item.submission_comment || "").trim();
      const href = item.html_url || "#";

      return `
        <a
          class="task-row graded-row"
          style="--subject-color:${escapeHtml(color)}"
          href="${escapeHtml(href)}"
          target="_blank"
          rel="noopener noreferrer"
          title="Open ${escapeHtml(item.title)} in Canvas"
        >
          <div class="task-left">
            <div class="task-body">
              <div class="task-title-row">
                <span class="task-title">${escapeHtml(item.title)}</span>
              </div>
              <div class="task-meta">
                ${subject ? `<span class="subject-label">${escapeHtml(subject)}</span>` : ""}
              </div>
              ${comment ? `<p class="graded-comment">“${escapeHtml(comment)}”</p>` : ""}
            </div>
          </div>

          <div class="graded-right">
            <span class="graded-time">${escapeHtml(formatGradedAgo(item.graded_at))}</span>
            <span class="score-pill ${tone}" title="${escapeHtml(tooltip)}">${escapeHtml(label)}</span>
            <svg class="graded-ext-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path>
              <polyline points="15 3 21 3 21 9"></polyline>
              <line x1="10" y1="14" x2="21" y2="3"></line>
            </svg>
          </div>
        </a>
      `;
    })
    .join("");
}

// ---------------- Task Mutations ----------------

async function toggleComplete(source, id, currentlyCompleted) {
  const nextVal = !currentlyCompleted;
  const endpoint =
    source === "canvas"
      ? `/api/canvas-items/${encodeURIComponent(id)}`
      : `/api/tasks/${encodeURIComponent(id)}`;
  try {
    await apiFetch(endpoint, {
      method: "PATCH",
      body: JSON.stringify({ completed: nextVal }),
    });
    await loadDashboard();
  } catch (err) {
    showToast("Update failed", err.message, "overdue");
  }
}

async function toggleMute(source, id, currentlyMuted) {
  const nextVal = !currentlyMuted;
  const endpoint =
    source === "canvas"
      ? `/api/canvas-items/${encodeURIComponent(id)}`
      : `/api/tasks/${encodeURIComponent(id)}`;
  try {
    await apiFetch(endpoint, {
      method: "PATCH",
      body: JSON.stringify({ muted: nextVal }),
    });
    await loadDashboard();
    showToast(nextVal ? "Task notifications muted" : "Task notifications unmuted");
  } catch (err) {
    showToast("Update failed", err.message, "overdue");
  }
}

async function deleteCustomTask(id) {
  try {
    await apiFetch(`/api/tasks/${encodeURIComponent(id)}`, { method: "DELETE" });
    await loadDashboard();
    showToast("Task deleted");
  } catch (err) {
    showToast("Delete failed", err.message, "overdue");
  }
}

function openEditModal(id) {
  const item = state.items.find((i) => i.source === "custom" && String(i.id) === String(id));
  if (!item) return;
  el.editTaskId.value = item.id;
  el.editTaskTitle.value = item.title;
  el.editTaskDue.value = item.due_at ? toLocalDateTimeInput(new Date(item.due_at)) : "";
  el.editTaskCourse.value = item.course_id ? String(item.course_id) : "";
  el.editTaskNotes.value = item.notes || "";
  el.editModalBackdrop.classList.remove("hidden");
  el.editTaskTitle.focus();
}

function closeEditModal() {
  el.editModalBackdrop.classList.add("hidden");
}

function openCalendarModal() {
  if (!el.calendarModalBackdrop) return;
  closeDetailDrawer();
  closeDrawer();
  const feedUrl = `${window.location.origin}/api/calendar.ics`;
  if (el.calendarFeedUrl) {
    el.calendarFeedUrl.value = feedUrl;
  }
  if (el.copyCalendarUrlBtn) {
    el.copyCalendarUrlBtn.textContent = "Copy URL";
  }
  el.calendarModalBackdrop.classList.remove("hidden");
}

function closeCalendarModal() {
  if (!el.calendarModalBackdrop) return;
  el.calendarModalBackdrop.classList.add("hidden");
}

// ---------------- Time Estimate Popover ----------------

function openEstimatePopover(taskKey, anchorEl) {
  if (!el.estimatePopover) return;
  const item = state.items.find((i) => i.task_key === taskKey);
  if (!item) return;

  if (state.activeEstimateKey === taskKey && !el.estimatePopover.classList.contains("hidden")) {
    closeEstimatePopover();
    return;
  }

  closeFilterDropdowns();
  state.activeEstimateKey = taskKey;

  const src = item.is_manual_estimate
    ? "Manual"
    : item.estimate_source === "gemini"
      ? "Gemini AI"
      : "Smart Est.";
  el.estimatePopoverSource.textContent = src;
  el.estimatePopoverReason.textContent =
    item.estimate_reason || "Estimated study time based on task scope.";

  el.estimatePresetGrid.querySelectorAll(".estimate-preset-btn").forEach((btn) => {
    const mins = Number(btn.dataset.minutes);
    btn.classList.toggle("active", Number(item.estimated_minutes) === mins);
  });

  el.estimatePopover.classList.remove("hidden");

  // Position cleanly near anchor button, clamped within viewport bounds
  const rect = anchorEl.getBoundingClientRect();
  const popRect = el.estimatePopover.getBoundingClientRect();
  const pad = 10;
  let left = rect.right - popRect.width;
  if (left < pad) left = pad;
  if (left + popRect.width > window.innerWidth - pad) {
    left = window.innerWidth - popRect.width - pad;
  }
  let top = rect.bottom + 6;
  if (top + popRect.height > window.innerHeight - pad) {
    top = Math.max(pad, rect.top - popRect.height - 6);
  }
  el.estimatePopover.style.left = `${Math.round(left)}px`;
  el.estimatePopover.style.top = `${Math.round(top)}px`;
}

function closeEstimatePopover() {
  state.activeEstimateKey = null;
  if (el.estimatePopover) {
    el.estimatePopover.classList.add("hidden");
  }
}

async function updateTaskEstimate(taskKey, payload) {
  try {
    const res = await apiFetch(`/api/tasks/${encodeURIComponent(taskKey)}/estimate`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
    const est = res.estimate;
    const item = state.items.find((i) => i.task_key === taskKey);
    if (item && est) {
      item.estimated_minutes = est.estimated_minutes;
      item.estimate_reason = est.estimate_reason;
      item.is_manual_estimate = Boolean(est.is_manual_estimate);
      item.estimate_source = est.estimate_source;
    }
    closeEstimatePopover();
    renderDashboard();
    if (state.activeDetailKey === taskKey) {
      renderDetailDrawer();
    }
    if (payload.reset) {
      showToast("Estimate reset", `${formatEstimateLabel(est?.estimated_minutes)} (${est?.estimate_source === "gemini" ? "Gemini AI" : "Smart Est."})`, "success");
    } else {
      showToast("Estimate updated", `Set to ${formatEstimateLabel(est?.estimated_minutes)}`, "success");
    }
  } catch (err) {
    showToast("Could not update estimate", err.message, "overdue");
  }
}

async function copyCalendarUrl() {
  const url = el.calendarFeedUrl?.value || `${window.location.origin}/api/calendar.ics`;
  let copied = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(url);
      copied = true;
    }
  } catch {
    copied = false;
  }
  if (!copied && el.calendarFeedUrl) {
    el.calendarFeedUrl.select();
    el.calendarFeedUrl.setSelectionRange(0, url.length);
    try {
      copied = document.execCommand("copy");
    } catch {
      copied = false;
    }
  }
  if (el.copyCalendarUrlBtn) {
    el.copyCalendarUrlBtn.textContent = copied ? "Copied!" : "Selected";
    setTimeout(() => {
      if (el.copyCalendarUrlBtn) el.copyCalendarUrlBtn.textContent = "Copy URL";
    }, 2000);
  }
  if (copied) {
    showToast("Calendar URL copied", "Paste it into Apple Calendar or Google Calendar.", "success");
  }
}

async function submitEditModal(e) {
  e.preventDefault();
  const id = el.editTaskId.value;
  const title = el.editTaskTitle.value.trim();
  if (!title) return;
  const dueAt = fromLocalDateTimeInput(el.editTaskDue.value);
  const courseId = el.editTaskCourse.value || null;
  const matchedCourse = courseId
    ? state.courses.find((c) => String(c.id) === String(courseId))
    : null;
  const courseName = matchedCourse ? matchedCourse.name : "";
  const notes = el.editTaskNotes.value.trim();

  try {
    await apiFetch(`/api/tasks/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({
        title,
        due_at: dueAt,
        course_id: courseId,
        course_name: courseName,
        notes,
      }),
    });
    closeEditModal();
    await loadDashboard();
    showToast("Task updated", title, "success");
  } catch (err) {
    showToast("Update failed", err.message, "overdue");
  }
}

// ---------------- Notifications Engine ----------------

function updatePermissionUI() {
  if (!("Notification" in window)) {
    el.permStatus.textContent = "Browser notifications unsupported — using in-app alerts";
    el.enablePermBtn.classList.add("hidden");
    return;
  }
  const perm = Notification.permission;
  if (perm === "granted") {
    el.permStatus.textContent = "Desktop notifications enabled";
    el.enablePermBtn.classList.add("hidden");
  } else if (perm === "denied") {
    el.permStatus.textContent = "Desktop notifications blocked in browser settings";
    el.enablePermBtn.classList.add("hidden");
  } else {
    el.permStatus.textContent = "Desktop notifications not yet enabled";
    el.enablePermBtn.classList.remove("hidden");
  }
}

async function requestNotificationPermission() {
  if (!("Notification" in window)) return "unsupported";
  if (Notification.permission === "default") {
    try {
      await Notification.requestPermission();
    } catch {
      // Ignore if browser blocks auto-prompt without user gesture
    }
  }
  updatePermissionUI();
  return Notification.permission;
}

function fireNativeNotification(title, body, onClick) {
  if (!("Notification" in window) || Notification.permission !== "granted") {
    return false;
  }
  try {
    const n = new Notification(title, { body, tag: `${title}-${Date.now()}` });
    if (onClick) {
      n.onclick = () => {
        window.focus();
        onClick();
        n.close();
      };
    }
    return true;
  } catch {
    return false;
  }
}

async function triggerAlert({ taskKey, alertType, title, message, dueAt = null, variant = "info" }) {
  const dedupKey = `${taskKey}|${alertType}`;
  if (alertType !== "test" && state.firedAlerts.has(dedupKey)) {
    return;
  }
  if (alertType !== "test") {
    state.firedAlerts.add(dedupKey);
  }

  try {
    const res = await apiFetch("/api/notifications", {
      method: "POST",
      body: JSON.stringify({
        task_key: taskKey,
        alert_type: alertType,
        title,
        message,
        due_at: dueAt,
      }),
    });

    if (res.created && res.notification) {
      state.notifications.unshift(res.notification);
      state.unreadCount += 1;
      renderNotifications();
      fireNativeNotification(title, message, () => highlightTask(taskKey));
      showToast(title, message, variant);
    }
  } catch {
    // Non-fatal
  }
}

async function checkDueNotifications() {
  const nowMs = Date.now();
  const ONE_HOUR = 3600 * 1000;
  const ONE_DAY = 24 * ONE_HOUR;

  for (const item of state.items) {
    if (item.completed || item.muted || !item.due_at) continue;
    const dueMs = new Date(item.due_at).getTime();
    if (Number.isNaN(dueMs)) continue;
    const diff = dueMs - nowMs;

    const subject = formatCourseName(item.course_name);
    const label = subject ? `${item.title} (${subject})` : item.title;

    if (diff <= 0) {
      if (diff >= -ONE_DAY) {
        await triggerAlert({
          taskKey: item.task_key,
          alertType: "overdue",
          title: "Assignment Overdue",
          message: `${label} is now overdue (due ${formatExactDue(item.due_at)}).`,
          dueAt: item.due_at,
          variant: "overdue",
        });
      }
    } else if (diff <= ONE_HOUR) {
      await triggerAlert({
        taskKey: item.task_key,
        alertType: "1h",
        title: "Due in Under 1 Hour",
        message: `${label} is due at ${formatExactDue(item.due_at)}.`,
        dueAt: item.due_at,
        variant: "today",
      });
    } else if (diff <= ONE_DAY) {
      await triggerAlert({
        taskKey: item.task_key,
        alertType: "24h",
        title: "Due Within 24 Hours",
        message: `${label} is due ${formatExactDue(item.due_at)}.`,
        dueAt: item.due_at,
        variant: "info",
      });
    }
  }
}

async function sendTestNotification() {
  await requestNotificationPermission();
  const perm = "Notification" in window ? Notification.permission : "unsupported";
  const permNote =
    perm === "granted"
      ? "Native desktop notification sent!"
      : "In-app alert triggered (enable browser notifications to also receive OS popups).";

  await triggerAlert({
    taskKey: `test:${Date.now()}`,
    alertType: "test",
    title: "Canvas Tracker Test Alert",
    message: `Reminders for 24h, 1h, and overdue deadlines are working. ${permNote}`,
    variant: "success",
  });
}

function renderDiscordStatus() {
  if (!el.discordDigestStatus) return;
  if (!state.discordConfigured) {
    el.discordDigestStatus.textContent = "Webhook not configured — set DISCORD_WEBHOOK_URL in env";
    return;
  }
  const lastAuto = state.meta.last_discord_digest_sent_at;
  const lastTest = state.meta.last_discord_digest_test_at;
  const latest = [lastAuto, lastTest].filter(Boolean).sort().pop();
  el.discordDigestStatus.textContent = latest
    ? `Webhook ready · Last sent ${formatAgo(latest)}`
    : "Webhook ready · Click below to test in Discord";
}

function renderSubjectFilterSetting() {
  if (el.hide2026Toggle) {
    el.hide2026Toggle.checked = Boolean(state.hide2026Subjects);
  }
  if (el.hide2026Status) {
    const n = state.hidden2026Count || 0;
    if (state.hide2026Subjects) {
      el.hide2026Status.textContent =
        n > 0
          ? `Showing 2027 subjects only (${n} hidden)`
          : "Showing 2027 subjects only";
    } else {
      el.hide2026Status.textContent =
        n > 0
          ? `Showing all subjects (including ${n} from 2026)`
          : "Showing all active subjects";
    }
  }
}

async function toggleHide2026Subjects(enabled) {
  if (el.hide2026Toggle) el.hide2026Toggle.disabled = true;
  try {
    const res = await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify({ hide_2026_subjects: Boolean(enabled) }),
    });
    if (res.dashboard) {
      applyDashboardData(res.dashboard);
    }
    showToast(
      enabled ? "2026 subjects hidden" : "2026 subjects shown",
      enabled ? "Only active 2027 subjects are displayed." : "All 2026 and 2027 subjects are now displayed.",
      "success"
    );
  } catch (err) {
    showToast("Could not update filter", err.message, "overdue");
    renderSubjectFilterSetting();
  } finally {
    if (el.hide2026Toggle) el.hide2026Toggle.disabled = false;
  }
}

async function sendTestDiscordDigest() {
  if (state.sendingDigest || !el.sendDiscordDigestBtn) return;
  state.sendingDigest = true;
  el.sendDiscordDigestBtn.disabled = true;
  el.sendDiscordDigestBtn.textContent = "Sending to Discord…";

  try {
    const res = await apiFetch("/api/digest/discord?verbose=1", {
      method: "POST",
      body: JSON.stringify({ manual: true, verbose: true }),
    });
    const c = res.counts || {};
    const summary = res.all_clear
      ? "All clear for today! Digest sent to Discord."
      : res.counts
        ? `${c.overdue || 0} overdue · ${c.due_today || 0} today · ${c.due_tomorrow || 0} tomorrow · ${c.next_7_days || 0} next 7d`
        : `Digest sent for ${res.date || "today"}`;
    showToast("Discord Digest Sent", summary, "success");
    await loadDashboard();
  } catch (err) {
    showToast("Discord Digest Failed", err.message, "overdue");
  } finally {
    state.sendingDigest = false;
    el.sendDiscordDigestBtn.disabled = false;
    el.sendDiscordDigestBtn.textContent = "Send Test Discord Digest";
  }
}

function renderNotifications() {
  if (state.unreadCount > 0) {
    el.notifBadge.textContent = state.unreadCount > 99 ? "99+" : String(state.unreadCount);
    el.notifBadge.classList.remove("hidden");
  } else {
    el.notifBadge.classList.add("hidden");
  }

  if (!state.notifications.length) {
    el.notifList.innerHTML = `
      <div class="empty-state" style="padding: 24px 14px;">
        <h3>No notifications yet</h3>
        <p>Alerts trigger at 24h, 1h, and newly overdue deadlines.</p>
      </div>
    `;
    return;
  }

  el.notifList.innerHTML = state.notifications
    .map((n) => {
      const pillClass = `alert-pill-${n.alert_type}`;
      const pillText =
        n.alert_type === "24h"
          ? "24h left"
          : n.alert_type === "1h"
            ? "1h left"
            : n.alert_type === "overdue"
              ? "Overdue"
              : "Test";
      return `
        <div class="notif-item ${n.read_at ? "" : "unread"}" data-notif-id="${n.id}" data-task-key="${escapeHtml(n.task_key)}">
          <div class="notif-item-top">
            <span class="alert-pill ${pillClass}">${pillText}</span>
            <span class="notif-time">${escapeHtml(formatAgo(n.created_at))}</span>
          </div>
          <div class="notif-title">${escapeHtml(n.title)}</div>
          <div class="notif-msg">${escapeHtml(n.message)}</div>
        </div>
      `;
    })
    .join("");
}

function openDrawer() {
  closeDetailDrawer();
  updatePermissionUI();
  renderDiscordStatus();
  el.drawerBackdrop.classList.remove("hidden");
  el.notifDrawer.classList.add("open");
  el.notifDrawer.setAttribute("aria-hidden", "false");
}

function closeDrawer() {
  el.drawerBackdrop.classList.add("hidden");
  el.notifDrawer.classList.remove("open");
  el.notifDrawer.setAttribute("aria-hidden", "true");
}

// ---------------- Assignment Detail Drawer ----------------

const SUBMISSION_TYPE_LABELS = {
  online_upload: "File upload",
  online_text_entry: "Text entry",
  online_url: "Website URL",
  external_tool: "External tool",
  online_quiz: "Canvas quiz",
  discussion_topic: "Discussion",
  media_recording: "Media recording",
  student_annotation: "Annotation",
  on_paper: "On paper",
  none: "No submission",
  not_graded: "Not graded",
};

function formatPointsValue(pts) {
  if (pts == null || Number.isNaN(Number(pts)) || Number(pts) <= 0) {
    return "Ungraded";
  }
  const num = Number(pts);
  return `${Number.isInteger(num) ? num : Number(num.toFixed(1))} pts`;
}

function formatSubmissionTypes(types) {
  if (!Array.isArray(types) || !types.length) return "";
  return types
    .map((t) => SUBMISSION_TYPE_LABELS[t] || String(t).replaceAll("_", " "))
    .join(", ");
}

function sanitizeFragmentHtml(rawHtml) {
  if (!rawHtml) return "";
  const tpl = document.createElement("template");
  tpl.innerHTML = rawHtml;
  const blocked = tpl.content.querySelectorAll(
    "script, style, iframe, object, embed, form, input, button, textarea, select, svg, math, meta, link"
  );
  blocked.forEach((node) => node.remove());

  const allNodes = tpl.content.querySelectorAll("*");
  allNodes.forEach((node) => {
    const tag = node.tagName.toLowerCase();
    for (const attr of [...node.attributes]) {
      const name = attr.name.toLowerCase();
      if (tag === "a" && (name === "href" || name === "target" || name === "rel")) {
        continue;
      }
      node.removeAttribute(attr.name);
    }
    if (tag === "a") {
      const href = (node.getAttribute("href") || "").trim();
      if (/^(https?:|mailto:)/i.test(href)) {
        node.setAttribute("target", "_blank");
        node.setAttribute("rel", "noopener noreferrer");
      } else {
        node.removeAttribute("href");
      }
    }
  });
  return tpl.innerHTML.trim();
}

function openDetailDrawer(taskKey) {
  const item = state.items.find((i) => i.task_key === taskKey);
  if (!item) return;
  closeDrawer();
  state.activeDetailKey = taskKey;
  renderDetailDrawer();
  el.detailBackdrop.classList.remove("hidden");
  el.detailDrawer.classList.add("open");
  el.detailDrawer.setAttribute("aria-hidden", "false");
  document.body.classList.add("drawer-open");
}

function closeDetailDrawer() {
  state.activeDetailKey = null;
  el.detailBackdrop.classList.add("hidden");
  el.detailDrawer.classList.remove("open");
  el.detailDrawer.style.transform = "";
  el.detailDrawer.setAttribute("aria-hidden", "true");
  document.body.classList.remove("drawer-open");
}

function renderDetailDrawer() {
  if (!state.activeDetailKey) return;
  const item = state.items.find((i) => i.task_key === state.activeDetailKey);
  if (!item) {
    closeDetailDrawer();
    return;
  }

  const isCanvas = item.source === "canvas";
  const bucket = classifyItem(item, new Date());
  const cleanCourse = formatCourseName(item.course_name);
  const weighting = extractWeighting(item);

  const badges = [];
  if (cleanCourse) {
    badges.push(
      `<span class="detail-course-chip"><span class="detail-course-dot" style="background:${escapeHtml(item.course_color || "#2563EB")}"></span>${escapeHtml(cleanCourse)}</span>`
    );
  }
  if (!isCanvas) {
    badges.push(`<span class="meta-pill meta-pill-custom">Custom</span>`);
  }
  if (weighting) {
    badges.push(`<span class="meta-pill meta-pill-weight meta-pill-mono">${escapeHtml(weighting)} weighting</span>`);
  }
  if (isCanvas && item.canvas_submitted) {
    badges.push(`<span class="meta-pill meta-pill-submitted">Submitted</span>`);
  } else if (item.completed) {
    badges.push(`<span class="meta-pill meta-pill-submitted">Completed</span>`);
  }
  el.detailBadges.innerHTML = badges.join("");
  el.detailTitle.textContent = item.title;

  const relativeClass = item.completed
    ? "urgent-done"
    : bucket === "overdue"
      ? "urgent-overdue"
      : bucket === "today"
        ? "urgent-today"
        : bucket === "week"
          ? "urgent-week"
          : "";
  const relativeText = item.completed
    ? "Completed"
    : item.due_at
      ? formatRelativeTime(item.due_at)
      : "No due date";

  const metaBoxes = [
    `
      <div class="detail-meta-box">
        <span class="detail-meta-label">Due Date</span>
        <span class="detail-meta-value mono ${relativeClass}">${escapeHtml(relativeText)}</span>
        <span class="detail-meta-sub">${escapeHtml(formatExactDue(item.due_at))}</span>
      </div>
    `,
    `
      <div class="detail-meta-box">
        <span class="detail-meta-label">Points</span>
        <span class="detail-meta-value mono">${escapeHtml(formatPointsValue(item.points_possible))}</span>
        <span class="detail-meta-sub">${isCanvas ? (item.submission_state ? `Status: ${escapeHtml(item.submission_state.replaceAll("_", " "))}` : "Canvas") : "Custom task"}</span>
      </div>
    `,
  ];

  const subTypesText = formatSubmissionTypes(item.submission_types);
  if (subTypesText) {
    metaBoxes.push(`
      <div class="detail-meta-box">
        <span class="detail-meta-label">Submission</span>
        <span class="detail-meta-value">${escapeHtml(subTypesText)}</span>
      </div>
    `);
  }

  if (item.lock_at) {
    metaBoxes.push(`
      <div class="detail-meta-box">
        <span class="detail-meta-label">Locks At</span>
        <span class="detail-meta-value mono">${escapeHtml(formatExactDue(item.lock_at))}</span>
      </div>
    `);
  }

  if (item.estimated_minutes != null && !item.completed) {
    metaBoxes.push(`
      <div class="detail-meta-box">
        <span class="detail-meta-label">Estimated Time</span>
        <span class="detail-meta-value mono">${escapeHtml(formatEstimateLabel(item.estimated_minutes))}</span>
        ${item.estimate_reason ? `<span class="detail-meta-sub" style="font-family:var(--font-sans)">${escapeHtml(item.estimate_reason)}</span>` : ""}
      </div>
    `);
  }

  el.detailMetaGrid.innerHTML = metaBoxes.join("");

  const quickBtns = [
    `
      <button
        type="button"
        class="btn btn-sm ${item.completed ? "btn-subtle" : "btn-primary"}"
        data-detail-action="toggle-complete"
      >
        ${item.completed ? "✓ Completed (Undo)" : "Mark Complete"}
      </button>
    `,
    `
      <button type="button" class="btn btn-sm btn-subtle" data-detail-action="toggle-mute">
        ${item.muted ? "Unmute Alerts" : "Mute Alerts"}
      </button>
    `,
  ];
  if (!isCanvas) {
    quickBtns.push(`
      <button type="button" class="btn btn-sm btn-ghost" data-detail-action="edit">Edit</button>
      <button type="button" class="btn btn-sm btn-ghost" data-detail-action="delete">Delete</button>
    `);
  }
  el.detailQuickActions.innerHTML = quickBtns.join("");

  el.detailInstructionsHeading.textContent = isCanvas ? "Instructions" : "Notes";
  const safeHtml = sanitizeFragmentHtml(item.description_html || "");
  if (safeHtml) {
    el.detailDescription.innerHTML = safeHtml;
  } else if (item.notes && item.notes.trim()) {
    const paragraphs = item.notes
      .trim()
      .split(/\n+/)
      .map((line) => `<p>${escapeHtml(line)}</p>`)
      .join("");
    el.detailDescription.innerHTML = paragraphs;
  } else {
    el.detailDescription.innerHTML = `<p class="detail-empty-prose">No additional instructions provided.</p>`;
  }

  const rubric = Array.isArray(item.rubric) ? item.rubric : [];
  if (rubric.length > 0) {
    const totalPts = rubric.reduce((sum, c) => sum + (Number(c.points) || 0), 0);
    el.detailRubricTotal.textContent =
      totalPts > 0
        ? `${Number.isInteger(totalPts) ? totalPts : Number(totalPts.toFixed(1))} pts total`
        : `${rubric.length} criteria`;
    el.detailRubricList.innerHTML = rubric
      .map((c) => {
        const ratings = Array.isArray(c.ratings) ? c.ratings : [];
        const ratingsHtml = ratings.length
          ? `<div class="rubric-ratings">${ratings
              .map(
                (r) =>
                  `<span class="rubric-rating-chip">${escapeHtml(r.description || "Rating")}${r.points != null ? ` (${escapeHtml(r.points)} pts)` : ""}</span>`
              )
              .join("")}</div>`
          : "";
        return `
          <div class="rubric-item">
            <div class="rubric-item-top">
              <div class="rubric-criterion">${escapeHtml(c.description || "Criterion")}</div>
              <span class="rubric-pts">${escapeHtml(formatPointsValue(c.points))}</span>
            </div>
            ${c.long_description ? `<p class="rubric-long-desc">${escapeHtml(c.long_description)}</p>` : ""}
            ${ratingsHtml}
          </div>
        `;
      })
      .join("");
    el.detailRubricSection.classList.remove("hidden");
  } else {
    el.detailRubricSection.classList.add("hidden");
    el.detailRubricList.innerHTML = "";
  }

  if (isCanvas && item.html_url) {
    el.detailCanvasLink.href = item.html_url;
    el.detailFooter.classList.remove("hidden");
  } else {
    el.detailFooter.classList.add("hidden");
  }
}

function highlightTask(taskKey) {
  if (!taskKey || taskKey.startsWith("test:")) return;
  closeDrawer();
  let row = el.timeline.querySelector(`[data-task-key="${CSS.escape(taskKey)}"]`);
  if (!row && state.activeView !== "upcoming") {
    setActiveView("upcoming");
    row = el.timeline.querySelector(`[data-task-key="${CSS.escape(taskKey)}"]`);
  }
  if (!row) return;
  row.scrollIntoView({ behavior: "smooth", block: "center" });
  row.classList.add("is-highlighted");
  setTimeout(() => row.classList.remove("is-highlighted"), 2000);
}

function setActiveView(view) {
  state.activeView = view;
  document.querySelectorAll(".view-tab[data-view]").forEach((btn) => {
    const active = btn.dataset.view === view;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  renderDashboard();
}

// ---------------- Event Listeners ----------------

function bindEvents() {
  el.themeToggleBtn.addEventListener("click", toggleTheme);
  el.syncBtn.addEventListener("click", () => syncCanvas());
  if (el.calendarBtn) {
    el.calendarBtn.addEventListener("click", openCalendarModal);
  }
  el.retrySyncBtn.addEventListener("click", () => syncCanvas());

  el.testNotifTopBtn.addEventListener("click", sendTestNotification);
  el.testNotifDrawerBtn.addEventListener("click", sendTestNotification);
  if (el.sendDiscordDigestBtn) {
    el.sendDiscordDigestBtn.addEventListener("click", sendTestDiscordDigest);
  }
  if (el.hide2026Toggle) {
    el.hide2026Toggle.addEventListener("change", () => {
      toggleHide2026Subjects(el.hide2026Toggle.checked);
    });
  }
  el.notifBellBtn.addEventListener("click", openDrawer);
  el.closeDrawerBtn.addEventListener("click", closeDrawer);
  el.drawerBackdrop.addEventListener("click", closeDrawer);
  el.enablePermBtn.addEventListener("click", requestNotificationPermission);

  el.markAllReadBtn.addEventListener("click", async () => {
    await apiFetch("/api/notifications/read", {
      method: "POST",
      body: JSON.stringify({ all: true }),
    });
    for (const n of state.notifications) {
      if (!n.read_at) n.read_at = new Date().toISOString();
    }
    state.unreadCount = 0;
    renderNotifications();
  });

  el.clearNotifsBtn.addEventListener("click", async () => {
    await apiFetch("/api/notifications", { method: "DELETE" });
    state.notifications = [];
    state.unreadCount = 0;
    renderNotifications();
  });

  el.notifList.addEventListener("click", async (e) => {
    const item = e.target.closest(".notif-item");
    if (!item) return;
    const notifId = Number(item.dataset.notifId);
    const taskKey = item.dataset.taskKey;
    const match = state.notifications.find((n) => n.id === notifId);
    if (match && !match.read_at) {
      match.read_at = new Date().toISOString();
      state.unreadCount = Math.max(0, state.unreadCount - 1);
      renderNotifications();
      apiFetch("/api/notifications/read", {
        method: "POST",
        body: JSON.stringify({ id: notifId }),
      }).catch(() => {});
    }
    highlightTask(taskKey);
  });

  // View tabs
  document.querySelectorAll(".view-tab[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => setActiveView(btn.dataset.view));
  });

  // Toolbar filters (custom dropdowns)
  if (el.courseFilterBtn) {
    el.courseFilterBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleFilterDropdown("course");
    });
  }
  if (el.sourceFilterBtn) {
    el.sourceFilterBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleFilterDropdown("source");
    });
  }
  if (el.courseFilterMenu) {
    el.courseFilterMenu.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-course-value]");
      if (!btn) return;
      state.filters.course = btn.dataset.courseValue;
      closeFilterDropdowns();
      populateCourseDropdowns();
      renderDashboard();
      renderRecentlyGraded();
    });
  }
  if (el.sourceFilterMenu) {
    el.sourceFilterMenu.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-source-value]");
      if (!btn) return;
      state.filters.source = btn.dataset.sourceValue;
      closeFilterDropdowns();
      renderSourceDropdown();
      renderDashboard();
    });
  }
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".filter-dropdown")) {
      closeFilterDropdowns();
    }
    if (
      state.activeEstimateKey &&
      !e.target.closest("#estimatePopover") &&
      !e.target.closest('[data-action="edit-estimate"]')
    ) {
      closeEstimatePopover();
    }
  });

  if (el.quickWinsBtn) {
    el.quickWinsBtn.addEventListener("click", () => {
      state.filters.quickWinsOnly = !state.filters.quickWinsOnly;
      el.quickWinsBtn.classList.toggle("active", state.filters.quickWinsOnly);
      el.quickWinsBtn.setAttribute("aria-pressed", state.filters.quickWinsOnly ? "true" : "false");
      renderDashboard();
    });
  }

  if (el.estimatePresetGrid) {
    el.estimatePresetGrid.addEventListener("click", (e) => {
      const btn = e.target.closest(".estimate-preset-btn[data-minutes]");
      if (!btn || !state.activeEstimateKey) return;
      updateTaskEstimate(state.activeEstimateKey, {
        estimated_minutes: Number(btn.dataset.minutes),
      });
    });
  }

  if (el.estimateResetBtn) {
    el.estimateResetBtn.addEventListener("click", () => {
      if (!state.activeEstimateKey) return;
      updateTaskEstimate(state.activeEstimateKey, { reset: true });
    });
  }

  el.searchInput.addEventListener("input", () => {
    state.filters.search = el.searchInput.value;
    renderDashboard();
    renderRecentlyGraded();
  });

  if (el.recentlyGradedToggle) {
    el.recentlyGradedToggle.addEventListener("click", () => {
      state.recentlyGradedExpanded = !state.recentlyGradedExpanded;
      renderRecentlyGraded();
    });
  }

  el.showUndatedToggle.addEventListener("change", () => {
    state.filters.showUndated = el.showUndatedToggle.checked;
    renderDashboard();
  });

  // Expandable Quick-Add Bar
  el.quickAddTrigger.addEventListener("click", expandQuickAdd);
  el.quickPasteInput.addEventListener("input", updateQuickPastePreview);
  el.quickPasteInput.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && state.parsedDrafts.length) {
      e.preventDefault();
      saveParsedDrafts();
    } else if (e.key === "Escape" && !el.quickPasteInput.value.trim()) {
      e.preventDefault();
      collapseQuickAdd({ clear: true });
    }
  });
  el.clearPasteBtn.addEventListener("click", () => collapseQuickAdd({ clear: true }));
  el.saveParsedBtn.addEventListener("click", saveParsedDrafts);
  el.parsedList.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-remove-idx]");
    if (!btn) return;
    const idx = Number(btn.dataset.removeIdx);
    state.parsedDrafts.splice(idx, 1);
    renderParsedDrafts();
  });

  // Timeline delegated actions
  el.timeline.addEventListener("click", (e) => {
    const actionBtn = e.target.closest("[data-action]");
    if (actionBtn) {
      const action = actionBtn.dataset.action;
      const id = actionBtn.dataset.id;
      const source = actionBtn.dataset.source;

      if (action === "toggle-complete") {
        toggleComplete(source, id, actionBtn.dataset.completed === "1");
      } else if (action === "toggle-mute") {
        toggleMute(source, id, actionBtn.dataset.muted === "1");
      } else if (action === "edit-estimate") {
        openEstimatePopover(actionBtn.dataset.taskKey, actionBtn);
      } else if (action === "edit") {
        openEditModal(id);
      } else if (action === "delete") {
        deleteCustomTask(id);
      }
      return;
    }

    if (e.target.closest("a[href]")) {
      return;
    }

    const row = e.target.closest(".task-row[data-task-key]");
    if (row) {
      openDetailDrawer(row.dataset.taskKey);
    }
  });

  el.timeline.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const row = e.target.closest(".task-row[data-task-key]");
    if (!row || e.target !== row) return;
    e.preventDefault();
    openDetailDrawer(row.dataset.taskKey);
  });

  // Detail drawer controls & mobile swipe-to-dismiss
  el.closeDetailBtn.addEventListener("click", closeDetailDrawer);
  el.detailBackdrop.addEventListener("click", closeDetailDrawer);

  el.detailQuickActions.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-detail-action]");
    if (!btn || !state.activeDetailKey) return;
    const item = state.items.find((i) => i.task_key === state.activeDetailKey);
    if (!item) return;
    const action = btn.dataset.detailAction;
    if (action === "toggle-complete") {
      toggleComplete(item.source, item.id, item.completed);
    } else if (action === "toggle-mute") {
      toggleMute(item.source, item.id, item.muted);
    } else if (action === "edit") {
      closeDetailDrawer();
      openEditModal(item.id);
    } else if (action === "delete") {
      closeDetailDrawer();
      deleteCustomTask(item.id);
    }
  });

  let touchStartY = 0;
  let touchDeltaY = 0;
  el.detailDragArea.addEventListener(
    "touchstart",
    (e) => {
      if (window.innerWidth > 640 || !e.touches.length) return;
      touchStartY = e.touches[0].clientY;
      touchDeltaY = 0;
      el.detailDrawer.style.transition = "none";
    },
    { passive: true }
  );
  el.detailDragArea.addEventListener(
    "touchmove",
    (e) => {
      if (window.innerWidth > 640 || !touchStartY || !e.touches.length) return;
      const dy = e.touches[0].clientY - touchStartY;
      if (dy > 0) {
        touchDeltaY = dy;
        el.detailDrawer.style.transform = `translateY(${dy}px)`;
      }
    },
    { passive: true }
  );
  el.detailDragArea.addEventListener("touchend", () => {
    if (window.innerWidth > 640) return;
    el.detailDrawer.style.transition = "";
    if (touchDeltaY > 65) {
      closeDetailDrawer();
    } else {
      el.detailDrawer.style.transform = "";
    }
    touchStartY = 0;
    touchDeltaY = 0;
  });

  // Edit modal
  el.closeEditModalBtn.addEventListener("click", closeEditModal);
  el.cancelEditBtn.addEventListener("click", closeEditModal);
  el.editModalBackdrop.addEventListener("click", (e) => {
    if (e.target === el.editModalBackdrop) closeEditModal();
  });
  el.editTaskForm.addEventListener("submit", submitEditModal);

  // Calendar modal
  if (el.closeCalendarModalBtn) {
    el.closeCalendarModalBtn.addEventListener("click", closeCalendarModal);
  }
  if (el.doneCalendarModalBtn) {
    el.doneCalendarModalBtn.addEventListener("click", closeCalendarModal);
  }
  if (el.calendarModalBackdrop) {
    el.calendarModalBackdrop.addEventListener("click", (e) => {
      if (e.target === el.calendarModalBackdrop) closeCalendarModal();
    });
  }
  if (el.copyCalendarUrlBtn) {
    el.copyCalendarUrlBtn.addEventListener("click", copyCalendarUrl);
  }

  // Global keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeEstimatePopover();
      closeFilterDropdowns();
      closeDetailDrawer();
      closeDrawer();
      closeEditModal();
      closeCalendarModal();
    }
  });
}

// ---------------- PWA Bootstrap ----------------

function registerServiceWorker() {
  if ("serviceWorker" in navigator) {
    const hadController = Boolean(navigator.serviceWorker.controller);
    let reloaded = false;
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      if (hadController && !reloaded) {
        reloaded = true;
        window.location.reload();
      }
    });
    navigator.serviceWorker
      .register("/sw.js", { updateViaCache: "none" })
      .then((reg) => reg.update().catch(() => {}))
      .catch(() => {});
  }
}

async function init() {
  initTheme();
  bindEvents();
  registerServiceWorker();

  updatePermissionUI();
  requestNotificationPermission();

  await loadDashboard();
  syncCanvas({ silent: true });

  if (!state.timersStarted) {
    state.timersStarted = true;
    setInterval(() => {
      renderDashboard();
      renderSyncStatus();
      checkDueNotifications();
    }, NOTIF_CHECK_INTERVAL_MS);

    setInterval(() => {
      syncCanvas({ silent: true });
    }, AUTO_SYNC_INTERVAL_MS);
  }
}

init();
