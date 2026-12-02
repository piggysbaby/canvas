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
  notifications: [],
  unreadCount: 0,
  firedAlerts: new Set(),
  meta: {},
  canvasBaseUrl: "",
  discordConfigured: false,
  sendingDigest: false,
  filters: {
    source: "all",
    course: "all",
    search: "",
    showUndated: false,
  },
  completedExpanded: false,
  parsedDrafts: [],
  syncing: false,
  authEnabled: false,
  authenticated: false,
  timersStarted: false,
  activeDetailKey: null,
};

// DOM References
const el = {
  appShell: document.getElementById("appShell"),
  loginScreen: document.getElementById("loginScreen"),
  loginForm: document.getElementById("loginForm"),
  loginPasswordInput: document.getElementById("loginPasswordInput"),
  togglePasswordBtn: document.getElementById("togglePasswordBtn"),
  loginError: document.getElementById("loginError"),
  loginSubmitBtn: document.getElementById("loginSubmitBtn"),
  logoutBtn: document.getElementById("logoutBtn"),
  themeColorMeta: document.getElementById("themeColorMeta"),
  appleStatusBarMeta: document.getElementById("appleStatusBarMeta"),

  syncStatus: document.getElementById("syncStatus"),
  syncBtn: document.getElementById("syncBtn"),
  retrySyncBtn: document.getElementById("retrySyncBtn"),
  syncErrorBanner: document.getElementById("syncErrorBanner"),
  syncErrorText: document.getElementById("syncErrorText"),
  testNotifTopBtn: document.getElementById("testNotifTopBtn"),
  testNotifDrawerBtn: document.getElementById("testNotifDrawerBtn"),
  notifBellBtn: document.getElementById("notifBellBtn"),
  notifBadge: document.getElementById("notifBadge"),
  themeToggleBtn: document.getElementById("themeToggleBtn"),

  quickPasteInput: document.getElementById("quickPasteInput"),
  clearPasteBtn: document.getElementById("clearPasteBtn"),
  parsedPreview: document.getElementById("parsedPreview"),
  parsedCount: document.getElementById("parsedCount"),
  parsedList: document.getElementById("parsedList"),
  saveParsedBtn: document.getElementById("saveParsedBtn"),

  statOverdue: document.getElementById("statOverdue"),
  statToday: document.getElementById("statToday"),
  statWeek: document.getElementById("statWeek"),
  statLater: document.getElementById("statLater"),
  statDone: document.getElementById("statDone"),

  courseFilter: document.getElementById("courseFilter"),
  searchInput: document.getElementById("searchInput"),
  showUndatedToggle: document.getElementById("showUndatedToggle"),
  timeline: document.getElementById("timeline"),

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

  toastContainer: document.getElementById("toastContainer"),
};

// ---------------- Utilities ----------------

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && data.auth_required && !url.startsWith("/api/auth/")) {
      showLoginScreen();
    }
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
    if (mins < 1) return "Just overdue";
    if (mins < 60) return `Overdue by ${mins}m`;
    if (hours < 24) return `Overdue by ${hours}h`;
    const pastDays = Math.max(1, Math.abs(calendarDays));
    return `Overdue by ${pastDays}d`;
  }
  if (mins < 1) return "Due now";
  if (mins < 60) return `Due in ${mins}m`;
  if (calendarDays === 0) {
    return remMins > 0 && hours < 6 ? `Due in ${hours}h ${remMins}m` : `Due in ${hours}h`;
  }
  if (calendarDays === 1) return "Due tomorrow";
  if (calendarDays < 7) return `Due in ${calendarDays} days`;
  return `In ${calendarDays} days`;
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

// ---------------- Theme ----------------

function applyThemeMeta(theme) {
  if (el.themeColorMeta) {
    el.themeColorMeta.setAttribute("content", theme === "dark" ? "#111827" : "#2563eb");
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
  state.notifications = data.notifications || [];
  state.unreadCount = data.unread_count || 0;
  state.firedAlerts = new Set(data.fired_alerts || []);
  state.meta = data.meta || {};
  state.canvasBaseUrl = data.canvas_base_url || "";
  if (typeof data.discord_configured === "boolean") {
    state.discordConfigured = data.discord_configured;
  }

  populateCourseDropdowns();
  renderSyncStatus();
  renderDiscordStatus();
  renderDashboard();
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
  el.syncStatus.textContent = "Syncing with Canvas…";

  try {
    const res = await apiFetch("/api/sync", { method: "POST" });
    applyDashboardData(res.dashboard);
    el.syncErrorBanner.classList.add("hidden");
    if (!silent) {
      const c = res.sync.counts || { courses: 0, items: 0 };
      showToast("Canvas Synced", `${c.courses} active courses · ${c.items} assignments/events`, "success");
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
    el.syncStatus.textContent = `Synced ${formatAgo(lastAt)} · ${courseCount} active course${courseCount === 1 ? "" : "s"}`;
  } else {
    el.syncStatus.textContent = "Not yet synced with Canvas";
  }
  if (state.meta.last_sync_status === "error" && lastErr) {
    el.syncErrorText.textContent = lastErr;
    el.syncErrorBanner.classList.remove("hidden");
  } else {
    el.syncErrorBanner.classList.add("hidden");
  }
}

// ---------------- Course Options ----------------

function populateCourseDropdowns() {
  const prevFilter = el.courseFilter.value || "all";
  const options = ['<option value="all">All courses</option>'];
  for (const c of state.courses) {
    options.push(`<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`);
  }
  options.push('<option value="__none__">No course / General</option>');
  el.courseFilter.innerHTML = options.join("");
  if ([...el.courseFilter.options].some((o) => o.value === prevFilter)) {
    el.courseFilter.value = prevFilter;
  } else {
    el.courseFilter.value = "all";
    state.filters.course = "all";
  }

  // Edit modal course dropdown
  const modalOptions = ['<option value="">No course</option>'];
  for (const c of state.courses) {
    modalOptions.push(`<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`);
  }
  el.editTaskCourse.innerHTML = modalOptions.join("");
}

function buildCourseSelectHtml(selectedId) {
  const opts = [`<option value="">No course</option>`];
  for (const c of state.courses) {
    const sel = String(c.id) === String(selectedId) ? " selected" : "";
    opts.push(`<option value="${escapeHtml(c.id)}"${sel}>${escapeHtml(c.name)}</option>`);
  }
  return opts.join("");
}

// ---------------- Quick-Paste Box ----------------

function updateQuickPastePreview() {
  const text = el.quickPasteInput.value;
  el.clearPasteBtn.classList.toggle("hidden", !text.trim());
  const parsed = parsePastedInput(text, state.courses, new Date());
  state.parsedDrafts = parsed;

  if (!parsed.length) {
    el.parsedPreview.classList.add("hidden");
    el.parsedList.innerHTML = "";
    return;
  }

  el.parsedPreview.classList.remove("hidden");
  renderParsedDrafts();
}

function renderParsedDrafts() {
  const drafts = state.parsedDrafts;
  if (!drafts.length) {
    el.parsedPreview.classList.add("hidden");
    el.parsedList.innerHTML = "";
    return;
  }

  el.parsedCount.textContent =
    drafts.length === 1 ? "1 task parsed — tweak before saving" : `${drafts.length} tasks parsed — tweak before saving`;
  el.saveParsedBtn.textContent = drafts.length === 1 ? "Save Task" : `Save All (${drafts.length})`;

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
        <select class="select-input draft-course" aria-label="Course">
          ${buildCourseSelectHtml(d.courseId)}
        </select>
        <button type="button" class="parsed-remove-btn" data-remove-idx="${idx}" title="Remove this task" aria-label="Remove parsed task">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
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
    const courseName = courseId ? courseSelect.options[courseSelect.selectedIndex]?.textContent || "" : "";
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
    el.quickPasteInput.value = "";
    state.parsedDrafts = [];
    el.parsedPreview.classList.add("hidden");
    el.clearPasteBtn.classList.add("hidden");
    await loadDashboard();
    showToast(
      payloadTasks.length === 1 ? "Task added" : `${payloadTasks.length} tasks added`,
      payloadTasks[0].title,
      "success"
    );
  } catch (err) {
    showToast("Could not save task", err.message, "overdue");
  } finally {
    el.saveParsedBtn.disabled = false;
  }
}

// ---------------- Dashboard Grouping & Rendering ----------------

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
  const { source, course, search, showUndated } = state.filters;
  const q = search.trim().toLowerCase();

  return state.items.filter((item) => {
    if (source !== "all" && item.source !== source) return false;
    if (course === "__none__") {
      if (item.course_id) return false;
    } else if (course !== "all") {
      if (String(item.course_id || "") !== String(course)) return false;
    }
    if (!showUndated && item.source === "canvas" && !item.due_at) return false;
    if (q) {
      const hay = `${item.title} ${item.course_name} ${item.notes}`.toLowerCase();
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

function renderTaskCard(item, bucket) {
  const isCanvas = item.source === "canvas";
  const isOverdue = bucket === "overdue";
  const isToday = bucket === "today";

  const cardClasses = [
    "task-card",
    isOverdue ? "is-overdue" : "",
    isToday ? "is-today" : "",
    item.completed ? "is-completed" : "",
  ]
    .filter(Boolean)
    .join(" ");

  const titleHtml = `<span class="task-title">${escapeHtml(item.title)}</span>`;

  const sourceTag = isCanvas
    ? `<span class="tag tag-canvas"><span class="dot dot-canvas"></span>Canvas</span>`
    : `<span class="tag tag-custom"><span class="dot dot-custom"></span>Custom</span>`;

  const courseTag = item.course_name
    ? `<span class="tag tag-course"><span class="dot" style="background:${escapeHtml(item.course_color || "#2563eb")}"></span>${escapeHtml(item.course_name)}</span>`
    : "";

  const submittedTag =
    isCanvas && item.canvas_submitted
      ? `<span class="tag tag-submitted">Submitted on Canvas</span>`
      : "";

  const pointsTag =
    isCanvas && item.points_possible != null && Number(item.points_possible) > 0
      ? `<span class="tag tag-points">${escapeHtml(formatPointsValue(item.points_possible))}</span>`
      : "";

  const rubricTag =
    isCanvas && Array.isArray(item.rubric) && item.rubric.length > 0
      ? `<span class="tag tag-points">Rubric</span>`
      : "";

  const mutedTag = item.muted ? `<span class="tag tag-muted">Muted</span>` : "";

  const relativeClass = isOverdue
    ? "urgent-overdue"
    : isToday
      ? "urgent-today"
      : bucket === "week"
        ? "urgent-week"
        : "";

  const relativeLabel = item.completed
    ? "Completed"
    : item.due_at
      ? formatRelativeTime(item.due_at)
      : "No due date";

  const muteIcon = item.muted
    ? `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
         <path d="M13.73 21a2 2 0 0 1-3.46 0"></path>
         <path d="M18.63 13A17.89 17.89 0 0 1 18 8"></path>
         <path d="M6.26 6.26A5.86 5.86 0 0 0 6 8c0 7-3 9-3 9h14"></path>
         <path d="M18 8a6 6 0 0 0-9.33-5"></path>
         <line x1="1" y1="1" x2="23" y2="23"></line>
       </svg>`
    : `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
         <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"></path>
         <path d="M13.73 21a2 2 0 0 1-3.46 0"></path>
       </svg>`;

  const canvasLinkAction =
    isCanvas && item.html_url
      ? `<a class="mini-action-btn" href="${escapeHtml(item.html_url)}" target="_blank" rel="noopener noreferrer" title="Open in Canvas" aria-label="Open in Canvas">
           <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
             <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path>
             <polyline points="15 3 21 3 21 9"></polyline>
             <line x1="10" y1="14" x2="21" y2="3"></line>
           </svg>
         </a>`
      : "";

  const customActions = !isCanvas
    ? `
      <button type="button" class="mini-action-btn" data-action="edit" data-id="${escapeHtml(item.id)}" title="Edit task" aria-label="Edit task">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"></path>
          <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"></path>
        </svg>
      </button>
      <button type="button" class="mini-action-btn danger" data-action="delete" data-id="${escapeHtml(item.id)}" title="Delete task" aria-label="Delete task">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <polyline points="3 6 5 6 21 6"></polyline>
          <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path>
          <path d="M10 11v6"></path>
          <path d="M14 11v6"></path>
        </svg>
      </button>
    `
    : "";

  return `
    <article class="${cardClasses}" data-task-key="${escapeHtml(item.task_key)}" tabindex="0" role="button" aria-label="View details for ${escapeHtml(item.title)}">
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
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="20 6 9 17 4 12"></polyline>
          </svg>
        </button>
        <div class="task-body">
          <div class="task-title-row">${titleHtml}</div>
          ${item.notes ? `<p class="task-notes">${escapeHtml(item.notes)}</p>` : ""}
          <div class="task-meta">
            ${sourceTag}
            ${courseTag}
            ${submittedTag}
            ${pointsTag}
            ${rubricTag}
            ${mutedTag}
          </div>
        </div>
      </div>

      <div class="task-right">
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
  // Completed items look best with most recently due at top
  buckets.completed.reverse();

  el.statOverdue.textContent = String(buckets.overdue.length);
  el.statToday.textContent = String(buckets.today.length);
  el.statWeek.textContent = String(buckets.week.length);
  el.statLater.textContent = String(buckets.later.length);
  el.statDone.textContent = String(buckets.completed.length);

  const activeGroups = [
    { key: "overdue", id: "group-overdue", label: "Overdue", cls: "group-overdue" },
    { key: "today", id: "group-today", label: "Due Today", cls: "group-today" },
    { key: "week", id: "group-week", label: "This Week", cls: "group-week" },
    { key: "later", id: "group-later", label: "Later", cls: "group-later" },
  ];

  const htmlParts = [];
  let activeCount = 0;

  for (const g of activeGroups) {
    const list = buckets[g.key];
    activeCount += list.length;
    if (!list.length) continue;
    htmlParts.push(`
      <div class="timeline-group ${g.cls}" id="${g.id}">
        <div class="group-header">
          <div class="group-title-wrap">
            <span class="group-indicator"></span>
            <h3 class="group-title">${g.label}</h3>
            <span class="group-count">${list.length}</span>
          </div>
        </div>
        <div class="group-list">
          ${list.map((item) => renderTaskCard(item, g.key)).join("")}
        </div>
      </div>
    `);
  }

  if (activeCount === 0 && buckets.completed.length === 0) {
    htmlParts.push(`
      <div class="empty-state">
        <h3>Nothing matches your current view</h3>
        <p>Paste a homework task above, adjust your filters, or click <strong>Sync Canvas</strong> to pull upcoming assignments.</p>
      </div>
    `);
  } else if (activeCount === 0) {
    htmlParts.push(`
      <div class="empty-state">
        <h3>All caught up!</h3>
        <p>You have no upcoming or overdue items in this view.</p>
      </div>
    `);
  }

  if (buckets.completed.length > 0) {
    htmlParts.push(`
      <div class="timeline-group group-completed" id="group-completed">
        <button
          type="button"
          class="group-header collapsible-header"
          id="toggleCompletedBtn"
          aria-expanded="${state.completedExpanded ? "true" : "false"}"
        >
          <div class="group-title-wrap">
            <span class="group-indicator"></span>
            <h3 class="group-title">Completed</h3>
            <span class="group-count">${buckets.completed.length}</span>
          </div>
          <svg class="chevron" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="6 9 12 15 18 9"></polyline>
          </svg>
        </button>
        <div class="group-list ${state.completedExpanded ? "" : "hidden"}" id="completedList">
          ${buckets.completed.map((item) => renderTaskCard(item, "completed")).join("")}
        </div>
      </div>
    `);
  }

  el.timeline.innerHTML = htmlParts.join("");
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

async function submitEditModal(e) {
  e.preventDefault();
  const id = el.editTaskId.value;
  const title = el.editTaskTitle.value.trim();
  if (!title) return;
  const dueAt = fromLocalDateTimeInput(el.editTaskDue.value);
  const courseId = el.editTaskCourse.value || null;
  const courseName = courseId
    ? el.editTaskCourse.options[el.editTaskCourse.selectedIndex]?.textContent || ""
    : "";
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

    const label = item.course_name ? `${item.title} (${item.course_name})` : item.title;

    if (diff <= 0) {
      // Notify for newly overdue tasks (within last 24h) so older past-due syncs don't flood popups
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

async function sendTestDiscordDigest() {
  if (state.sendingDigest || !el.sendDiscordDigestBtn) return;
  state.sendingDigest = true;
  el.sendDiscordDigestBtn.disabled = true;
  el.sendDiscordDigestBtn.textContent = "Sending to Discord…";

  try {
    const res = await apiFetch("/api/digest/discord", {
      method: "POST",
      body: JSON.stringify({ manual: true }),
    });
    const c = res.counts || {};
    const summary = res.all_clear
      ? "All clear for today! Digest sent to Discord."
      : `${c.overdue || 0} overdue · ${c.due_today || 0} today · ${c.due_tomorrow || 0} tomorrow · ${c.next_7_days || 0} next 7d`;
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
      <div class="empty-state" style="padding: 28px 16px;">
        <h3>No notifications yet</h3>
        <p>You'll get alerts when tasks are 24 hours away, 1 hour away, or newly overdue.</p>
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

  // Header badges
  const badges = [
    isCanvas
      ? `<span class="tag tag-canvas"><span class="dot dot-canvas"></span>Canvas</span>`
      : `<span class="tag tag-custom"><span class="dot dot-custom"></span>Custom</span>`,
  ];
  if (item.course_name) {
    badges.push(
      `<span class="tag tag-course"><span class="dot" style="background:${escapeHtml(item.course_color || "#2563eb")}"></span>${escapeHtml(item.course_name)}</span>`
    );
  }
  if (isCanvas && item.canvas_submitted) {
    badges.push(`<span class="tag tag-submitted">Submitted on Canvas</span>`);
  } else if (item.completed) {
    badges.push(`<span class="tag tag-submitted">Completed</span>`);
  }
  el.detailBadges.innerHTML = badges.join("");
  el.detailTitle.textContent = item.title;

  // Metadata grid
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
        <span class="detail-meta-value ${relativeClass}">${escapeHtml(relativeText)}</span>
        <span class="detail-meta-sub">${escapeHtml(formatExactDue(item.due_at))}</span>
      </div>
    `,
    `
      <div class="detail-meta-box">
        <span class="detail-meta-label">Points</span>
        <span class="detail-meta-value">${escapeHtml(formatPointsValue(item.points_possible))}</span>
        <span class="detail-meta-sub">${isCanvas ? (item.submission_state ? `Status: ${escapeHtml(item.submission_state.replaceAll("_", " "))}` : "Canvas assignment") : "Custom task"}</span>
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
        <span class="detail-meta-value">${escapeHtml(formatExactDue(item.lock_at))}</span>
      </div>
    `);
  }

  el.detailMetaGrid.innerHTML = metaBoxes.join("");

  // Quick actions inside drawer
  const quickBtns = [
    `
      <button
        type="button"
        class="btn btn-sm ${item.completed ? "btn-secondary" : "btn-primary"}"
        data-detail-action="toggle-complete"
      >
        ${item.completed ? "✓ Completed (Undo)" : "Mark Complete"}
      </button>
    `,
    `
      <button type="button" class="btn btn-sm btn-secondary" data-detail-action="toggle-mute">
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

  // Description / Instructions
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

  // Rubric breakdown
  const rubric = Array.isArray(item.rubric) ? item.rubric : [];
  if (rubric.length > 0) {
    const totalPts = rubric.reduce((sum, c) => sum + (Number(c.points) || 0), 0);
    el.detailRubricTotal.textContent = totalPts > 0 ? `${Number.isInteger(totalPts) ? totalPts : Number(totalPts.toFixed(1))} pts total` : `${rubric.length} criteria`;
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

  // Footer with Open in Canvas ↗ primary CTA
  if (isCanvas && item.html_url) {
    el.detailCanvasLink.href = item.html_url;
    el.detailFooter.classList.remove("hidden");
  } else {
    el.detailFooter.classList.add("hidden");
  }
}

function highlightTask(taskKey) {
  if (!taskKey || taskKey.startsWith("test:")) return;
  const card = el.timeline.querySelector(`[data-task-key="${CSS.escape(taskKey)}"]`);
  if (!card) return;
  closeDrawer();
  card.scrollIntoView({ behavior: "smooth", block: "center" });
  card.classList.add("is-highlighted");
  setTimeout(() => card.classList.remove("is-highlighted"), 2200);
}

// ---------------- Event Listeners ----------------

function bindEvents() {
  el.themeToggleBtn.addEventListener("click", toggleTheme);
  el.syncBtn.addEventListener("click", () => syncCanvas());
  el.retrySyncBtn.addEventListener("click", () => syncCanvas());

  el.testNotifTopBtn.addEventListener("click", sendTestNotification);
  el.testNotifDrawerBtn.addEventListener("click", sendTestNotification);
  if (el.sendDiscordDigestBtn) {
    el.sendDiscordDigestBtn.addEventListener("click", sendTestDiscordDigest);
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

  // Quick-paste events
  el.quickPasteInput.addEventListener("input", updateQuickPastePreview);
  el.quickPasteInput.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && state.parsedDrafts.length) {
      e.preventDefault();
      saveParsedDrafts();
    }
  });
  el.clearPasteBtn.addEventListener("click", () => {
    el.quickPasteInput.value = "";
    updateQuickPastePreview();
    el.quickPasteInput.focus();
  });
  el.saveParsedBtn.addEventListener("click", saveParsedDrafts);
  el.parsedList.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-remove-idx]");
    if (!btn) return;
    const idx = Number(btn.dataset.removeIdx);
    state.parsedDrafts.splice(idx, 1);
    renderParsedDrafts();
  });

  // Stat jump buttons
  document.querySelectorAll(".stat-card[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.jump;
      if (id === "group-completed" && !state.completedExpanded) {
        state.completedExpanded = true;
        renderDashboard();
      }
      const target = document.getElementById(id);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });

  // Filters
  document.querySelectorAll(".seg-btn[data-source]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".seg-btn[data-source]").forEach((b) => {
        b.classList.remove("active");
        b.setAttribute("aria-selected", "false");
      });
      btn.classList.add("active");
      btn.setAttribute("aria-selected", "true");
      state.filters.source = btn.dataset.source;
      renderDashboard();
    });
  });

  el.courseFilter.addEventListener("change", () => {
    state.filters.course = el.courseFilter.value;
    renderDashboard();
  });

  el.searchInput.addEventListener("input", () => {
    state.filters.search = el.searchInput.value;
    renderDashboard();
  });

  el.showUndatedToggle.addEventListener("change", () => {
    state.filters.showUndated = el.showUndatedToggle.checked;
    renderDashboard();
  });

  // Timeline delegated actions
  el.timeline.addEventListener("click", (e) => {
    const collapseBtn = e.target.closest("#toggleCompletedBtn");
    if (collapseBtn) {
      state.completedExpanded = !state.completedExpanded;
      renderDashboard();
      return;
    }

    const actionBtn = e.target.closest("[data-action]");
    if (actionBtn) {
      const action = actionBtn.dataset.action;
      const id = actionBtn.dataset.id;
      const source = actionBtn.dataset.source;

      if (action === "toggle-complete") {
        toggleComplete(source, id, actionBtn.dataset.completed === "1");
      } else if (action === "toggle-mute") {
        toggleMute(source, id, actionBtn.dataset.muted === "1");
      } else if (action === "edit") {
        openEditModal(id);
      } else if (action === "delete") {
        deleteCustomTask(id);
      }
      return;
    }

    // Allow direct external link icon clicks without opening the drawer
    if (e.target.closest("a[href]")) {
      return;
    }

    const card = e.target.closest(".task-card[data-task-key]");
    if (card) {
      openDetailDrawer(card.dataset.taskKey);
    }
  });

  el.timeline.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const card = e.target.closest(".task-card[data-task-key]");
    if (!card || e.target !== card) return;
    e.preventDefault();
    openDetailDrawer(card.dataset.taskKey);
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

  // Escape key closes drawer or modal
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeDetailDrawer();
      closeDrawer();
      closeEditModal();
    }
  });

  // Privacy login screen & sign-out
  el.togglePasswordBtn.addEventListener("click", () => {
    const isHidden = el.loginPasswordInput.type === "password";
    el.loginPasswordInput.type = isHidden ? "text" : "password";
    el.togglePasswordBtn.textContent = isHidden ? "Hide" : "Show";
    el.togglePasswordBtn.setAttribute("aria-label", isHidden ? "Hide password" : "Show password");
  });

  el.loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const password = el.loginPasswordInput.value;
    if (!password) return;
    el.loginSubmitBtn.disabled = true;
    el.loginError.classList.add("hidden");
    try {
      await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      state.authenticated = true;
      el.loginPasswordInput.value = "";
      await enterDashboard();
    } catch (err) {
      el.loginError.textContent = err.message || "Incorrect password";
      el.loginError.classList.remove("hidden");
      el.loginPasswordInput.select();
    } finally {
      el.loginSubmitBtn.disabled = false;
    }
  });

  el.logoutBtn.addEventListener("click", async () => {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } catch {
      // Ignore
    }
    state.authenticated = false;
    closeDetailDrawer();
    closeDrawer();
    closeEditModal();
    showLoginScreen();
  });
}

// ---------------- Auth & PWA Bootstrap ----------------

function showLoginScreen() {
  el.appShell.classList.add("hidden");
  el.loginScreen.classList.remove("hidden");
  el.loginError.classList.add("hidden");
  setTimeout(() => el.loginPasswordInput.focus(), 50);
}

async function enterDashboard() {
  el.loginScreen.classList.add("hidden");
  el.appShell.classList.remove("hidden");
  el.logoutBtn.classList.toggle("hidden", !state.authEnabled);

  updatePermissionUI();
  requestNotificationPermission();

  // 1. Load cached SQLite dashboard immediately for instant startup
  await loadDashboard();

  // 2. Sync live Canvas assignments in the background on load
  syncCanvas({ silent: true });

  // 3. Periodic background checks (start once)
  if (!state.timersStarted) {
    state.timersStarted = true;
    setInterval(() => {
      if (!state.authenticated && state.authEnabled) return;
      renderDashboard();
      renderSyncStatus();
      checkDueNotifications();
    }, NOTIF_CHECK_INTERVAL_MS);

    setInterval(() => {
      if (!state.authenticated && state.authEnabled) return;
      syncCanvas({ silent: true });
    }, AUTO_SYNC_INTERVAL_MS);
  }
}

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

  try {
    const auth = await apiFetch("/api/auth/status");
    state.authEnabled = Boolean(auth.auth_enabled);
    state.authenticated = Boolean(auth.authenticated);
  } catch {
    state.authEnabled = false;
    state.authenticated = true;
  }

  if (state.authEnabled && !state.authenticated) {
    showLoginScreen();
  } else {
    await enterDashboard();
  }
}

init();
