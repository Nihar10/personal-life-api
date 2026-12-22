(() => {
  "use strict";

  const PAGE_SIZE = 15;
  const ENDPOINTS = [
    { method: "GET", path: "/api/v1/health", desc: "Server status, DB totals, connectors" },
    { method: "GET", path: "/api/v1/summary", desc: "Streaks, 7d/30d totals, top repos & languages" },
    { method: "GET", path: "/api/v1/feed?limit=5", desc: "Paginated unified personal feed" },
    { method: "GET", path: "/api/v1/stats/heatmap?days=28", desc: "Daily activity counts for charts" },
    { method: "GET", path: "/api/v1/connectors", desc: "Registered data stream connectors" },
    { method: "GET", path: "/api/v1/sync/history", desc: "Recent connector sync logs" },
  ];

  const state = {
    offset: 0,
    total: 0,
    hasMore: false,
    items: [],
    repo: "",
    query: "",
    includeDemo: true,
    activeEndpoint: ENDPOINTS[1],
    apiKeyRequired: false,
    apiKey: sessionStorage.getItem("life_api_key") || "",
    toastTimer: null,
  };

  // ---- Helpers ----
  const $ = (id) => document.getElementById(id);

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    if (!url || typeof url !== "string") return "";
    return url.startsWith("https://") || url.startsWith("http://") ? url : "";
  }

  function relativeTime(iso) {
    if (!iso) return "";
    const ts = Date.parse(iso);
    if (Number.isNaN(ts)) return iso;
    const diffSec = Math.floor((Date.now() - ts) / 1000);
    if (diffSec < 60) return "just now";
    if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
    if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
    if (diffSec < 86400 * 30) return `${Math.floor(diffSec / 86400)}d ago`;
    return new Date(ts).toISOString().slice(0, 10);
  }

  function showToast(message, kind = "ok") {
    const el = $("toast");
    el.textContent = message;
    el.className = `toast ${kind}`;
    el.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => {
      el.hidden = true;
    }, 3200);
  }

  async function apiFetch(path, options = {}) {
    const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
    if (state.apiKey) {
      headers["X-API-Key"] = state.apiKey;
    }
    const resp = await fetch(path, {
      ...options,
      headers,
    });
    let data = {};
    try {
      data = await resp.json();
    } catch {
      data = {};
    }
    if (!resp.ok) {
      if (resp.status === 401 && state.apiKeyRequired) {
        updateApiKeyButton();
      }
      throw new Error(data.error || data.message || `HTTP ${resp.status}`);
    }
    return data;
  }

  function updateApiKeyButton() {
    const btn = $("apiKeyBtn");
    if (!btn) return;
    if (!state.apiKeyRequired) {
      btn.hidden = true;
      return;
    }
    btn.hidden = false;
    if (state.apiKey) {
      btn.textContent = "Writes Unlocked";
      btn.classList.add("btn-unlocked");
    } else {
      btn.textContent = "Unlock Writes";
      btn.classList.remove("btn-unlocked");
    }
  }

  function initApiKeyButton() {
    const btn = $("apiKeyBtn");
    if (!btn) return;
    btn.addEventListener("click", () => {
      const promptMsg = state.apiKey
        ? "Update your LIFE_API_KEY (leave blank to clear from this tab):"
        : "Enter your LIFE_API_KEY to enable Sync, Demo, Ingest, and Delete in this browser tab:";
      const entered = window.prompt(promptMsg, "");
      if (entered === null) return;
      state.apiKey = entered.trim();
      if (state.apiKey) {
        sessionStorage.setItem("life_api_key", state.apiKey);
        showToast("API key saved for this tab.");
      } else {
        sessionStorage.removeItem("life_api_key");
        showToast("API key cleared.");
      }
      updateApiKeyButton();
    });
  }

  // ---- Tabs ----
  function initTabs() {
    const buttons = document.querySelectorAll(".tab");
    buttons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        buttons.forEach((b) => {
          const isActive = b === btn;
          b.classList.toggle("active", isActive);
          b.setAttribute("aria-selected", String(isActive));
        });
        document.querySelectorAll(".tab-panel").forEach((panel) => {
          panel.classList.toggle("active", panel.id === `tab-${target}`);
        });
        if (target === "explorer") {
          runExplorerRequest();
        } else if (target === "ingest") {
          updateIngestCurl();
        }
      });
    });
  }

  // ---- Health & Summary ----
  async function loadHealth() {
    const statusEl = $("healthStatus");
    const textEl = $("healthText");
    try {
      const data = await apiFetch("/api/v1/health");
      statusEl.className = "status-dot ok";
      const storageLabel = data.storage ? ` · ${data.storage}` : "";
      textEl.textContent = `Online · ${data.total_events} events${storageLabel}`;
      $("versionPill").textContent = `v${data.version}`;
      state.apiKeyRequired = Boolean(data.api_key_enabled);
      updateApiKeyButton();
      const banner = $("ephemeralBanner");
      if (banner) {
        banner.hidden = data.storage !== "sqlite-ephemeral";
      }
      if (!$("ghUsername").value && data.default_github_username) {
        $("ghUsername").value = data.default_github_username;
      }
      $("clearDemoBtn").hidden = !(data.demo_events > 0);
    } catch (err) {
      statusEl.className = "status-dot err";
      textEl.textContent = "Offline";
    }
  }

  async function loadSummary() {
    const data = await apiFetch(`/api/v1/summary?include_demo=${state.includeDemo}`);
    $("kpiTotal").textContent = data.total_events.toLocaleString();
    $("kpiBreakdown").textContent = `${data.real_events} live · ${data.demo_events} demo`;
    $("kpiStreak").textContent = `${data.current_streak_days}d`;
    $("kpiLongestStreak").textContent = `longest: ${data.longest_streak_days}d`;
    $("kpiWeek").textContent = data.events_last_7d.toLocaleString();
    $("kpiMonth").textContent = `last 30d: ${data.events_last_30d.toLocaleString()}`;
    $("kpiActiveDays").textContent = data.active_days.toLocaleString();
    $("kpiRepoCount").textContent = `${data.top_repos.length} top repositories`;
    $("clearDemoBtn").hidden = !(data.demo_events > 0);

    renderStatList("topReposList", data.top_repos, true);
    renderStatList("languagesList", data.top_languages, false);
  }

  function renderStatList(containerId, items, clickable) {
    const container = $(containerId);
    if (!items || !items.length) {
      container.innerHTML = `<p class="muted" style="margin:4px 0;font-size:12px;">No data yet.</p>`;
      return;
    }
    const maxVal = Math.max(...items.map((i) => i.count), 1);
    container.innerHTML = items
      .map((item) => {
        const pct = Math.max(6, Math.round((item.count / maxVal) * 100));
        const activeClass = clickable && state.repo === item.name ? "active" : "";
        const fillClass = clickable ? "stat-bar-fill" : "stat-bar-fill cyan";
        const tag = clickable ? "button" : "div";
        const typeAttr = clickable ? `type="button" data-repo="${escapeHtml(item.name)}"` : "";
        return `
          <${tag} class="stat-item ${activeClass}" ${typeAttr}>
            <div class="stat-item-top">
              <span class="stat-name ${clickable ? "mono" : ""}">${escapeHtml(item.name)}</span>
              <span class="muted">${item.count}</span>
            </div>
            <div class="stat-bar-track">
              <div class="${fillClass}" style="width:${pct}%"></div>
            </div>
          </${tag}>
        `;
      })
      .join("");

    if (clickable) {
      container.querySelectorAll("[data-repo]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const repo = btn.dataset.repo;
          state.repo = state.repo === repo ? "" : repo;
          updateRepoFilterPill();
          loadFeed(true);
          loadSummary();
        });
      });
    }
  }

  function updateRepoFilterPill() {
    const pill = $("activeRepoPill");
    if (state.repo) {
      $("activeRepoLabel").textContent = state.repo;
      pill.hidden = false;
    } else {
      pill.hidden = true;
    }
  }

  // ---- Heatmap ----
  async function loadHeatmap() {
    const data = await apiFetch(`/api/v1/stats/heatmap?days=112&include_demo=${state.includeDemo}`);
    const grid = $("heatmapGrid");
    const maxCount = Math.max(data.max_count || 0, 1);

    $("heatmapSubtitle").textContent = `${data.total_events.toLocaleString()} events over the last ${data.days} days`;
    $("heatmapRange").textContent = `${data.start_date} → ${data.end_date}`;

    grid.innerHTML = data.series
      .map((point) => {
        let lvl = 0;
        if (point.count > 0) {
          const ratio = point.count / maxCount;
          lvl = ratio <= 0.25 ? 1 : ratio <= 0.5 ? 2 : ratio <= 0.75 ? 3 : 4;
        }
        return `<div class="cell lvl-${lvl}" data-date="${escapeHtml(point.date)}" data-count="${point.count}" title="${escapeHtml(point.date)}: ${point.count} event(s)"></div>`;
      })
      .join("");

    const tooltip = $("heatmapTooltip");
    grid.querySelectorAll(".cell").forEach((cell) => {
      cell.addEventListener("mouseenter", () => {
        const c = Number(cell.dataset.count);
        tooltip.textContent = `${cell.dataset.date} · ${c} event${c === 1 ? "" : "s"}`;
      });
    });
  }

  // ---- Feed ----
  async function loadFeed(reset = false) {
    if (reset) {
      state.offset = 0;
      state.items = [];
    }
    const params = new URLSearchParams({
      limit: String(PAGE_SIZE),
      offset: String(state.offset),
      include_demo: String(state.includeDemo),
    });
    if (state.repo) params.set("repo", state.repo);
    if (state.query) params.set("q", state.query);

    const data = await apiFetch(`/api/v1/feed?${params.toString()}`);
    state.total = data.total;
    state.hasMore = data.has_more;
    state.items = reset ? data.items : [...state.items, ...data.items];
    state.offset = state.items.length;

    $("feedCountPill").textContent = String(state.total);
    renderFeed();
    $("loadMoreBtn").hidden = !state.hasMore;
  }

  function renderFeed() {
    const list = $("feedList");
    if (!state.items.length) {
      list.innerHTML = `
        <div class="empty-state">
          <h3>Your unified feed is empty</h3>
          <p>Enter a GitHub username above to sync real commits, load demo data to preview, or push a custom event from the Ingest tab.</p>
        </div>
      `;
      return;
    }

    list.innerHTML = state.items
      .map((ev) => {
        const meta = ev.metadata || {};
        const url = safeUrl(ev.url);
        const repoBadge = meta.repo
          ? `<span class="pill pill-github mono">${escapeHtml(meta.repo)}</span>`
          : "";
        const shaBadge = meta.short_sha
          ? `<span class="pill pill-mono">${escapeHtml(meta.short_sha)}</span>`
          : "";
        const demoBadge = ev.is_demo ? `<span class="pill pill-demo">demo</span>` : "";
        const sourceBadge = `<span class="pill pill-source">${escapeHtml(ev.source)}:${escapeHtml(ev.event_type)}</span>`;
        const langText = meta.language ? `<span>${escapeHtml(meta.language)}</span>` : "";
        const authorText = meta.author ? `<span>@${escapeHtml(meta.author)}</span>` : "";
        const linkHtml = url
          ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">Open ↗</a>`
          : "";

        return `
          <article class="event-card">
            <div class="event-top">
              <div class="event-badges">
                ${sourceBadge}
                ${repoBadge}
                ${shaBadge}
                ${demoBadge}
              </div>
              <span class="event-time" title="${escapeHtml(ev.occurred_at)}">${escapeHtml(relativeTime(ev.occurred_at))}</span>
            </div>
            <h3 class="event-title">${escapeHtml(ev.title)}</h3>
            ${ev.summary ? `<p class="event-summary">${escapeHtml(ev.summary)}</p>` : ""}
            <div class="event-bottom">
              <div class="event-meta-left">
                ${authorText}
                ${langText}
                ${(ev.tags || []).slice(0, 4).map((t) => `<span class="mono">#${escapeHtml(t)}</span>`).join("")}
              </div>
              <div class="event-actions">
                ${linkHtml}
                <button type="button" class="link-btn" data-delete-id="${ev.id}">Delete</button>
              </div>
            </div>
          </article>
        `;
      })
      .join("");

    list.querySelectorAll("[data-delete-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.deleteId;
        try {
          await apiFetch(`/api/v1/events/${id}`, { method: "DELETE" });
          showToast("Event deleted.");
          await refreshAll();
        } catch (err) {
          showToast(err.message, "err");
        }
      });
    });
  }

  // ---- Sync History ----
  async function loadSyncHistory() {
    const data = await apiFetch("/api/v1/sync/history?limit=6");
    const box = $("syncHistoryList");
    if (!data.runs || !data.runs.length) {
      box.innerHTML = `<p class="muted" style="margin:4px 0;font-size:12px;">No sync runs yet.</p>`;
      return;
    }
    box.innerHTML = data.runs
      .map((r) => {
        const badgeClass =
          r.status === "success" ? "pill-source" : r.status === "partial" ? "pill-demo" : "pill";
        return `
          <div class="sync-run-item">
            <div class="sync-run-top">
              <span class="pill ${badgeClass}">${escapeHtml(r.source)} · ${escapeHtml(r.status)}</span>
              <span class="event-time">${escapeHtml(relativeTime(r.ran_at))}</span>
            </div>
            <div class="sync-run-msg">${escapeHtml(r.message || `Fetched ${r.items_fetched}, inserted ${r.items_inserted}`)}</div>
          </div>
        `;
      })
      .join("");
  }

  // ---- Sync Actions ----
  function initSyncForm() {
    $("githubSyncForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = $("syncBtn");
      const feedback = $("syncFeedback");
      const username = $("ghUsername").value.trim();
      const token = $("ghToken").value.trim();
      const maxRepos = Number($("ghMaxRepos").value) || 8;

      btn.disabled = true;
      btn.textContent = "Syncing…";
      feedback.className = "sync-feedback";
      feedback.textContent = `Fetching commits for @${username}…`;

      try {
        const payload = { username, max_repos: maxRepos, commits_per_repo: 20 };
        if (token) payload.token = token;
        const data = await apiFetch("/api/v1/github/sync", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        const rl = data.meta && data.meta.rate_limit;
        const rlText = rl && rl.remaining != null ? ` · GitHub quota left: ${rl.remaining}/${rl.limit}` : "";
        feedback.className = "sync-feedback ok";
        feedback.textContent = `${data.message} (+${data.inserted} new)${rlText}`;
        $("ghToken").value = "";
        showToast(`Synced ${data.inserted} new commit(s) from @${username}.`);
        await refreshAll();
      } catch (err) {
        feedback.className = "sync-feedback err";
        feedback.textContent = err.message;
        showToast(err.message, "err");
        await loadSyncHistory();
      } finally {
        btn.disabled = false;
        btn.textContent = "Sync GitHub";
      }
    });

    $("seedDemoBtn").addEventListener("click", async () => {
      const btn = $("seedDemoBtn");
      btn.disabled = true;
      try {
        const data = await apiFetch("/api/v1/demo/seed", { method: "POST" });
        showToast(data.message);
        await refreshAll();
      } catch (err) {
        showToast(err.message, "err");
      } finally {
        btn.disabled = false;
      }
    });

    $("clearDemoBtn").addEventListener("click", async () => {
      try {
        const data = await apiFetch("/api/v1/demo", { method: "DELETE" });
        showToast(data.message);
        await refreshAll();
      } catch (err) {
        showToast(err.message, "err");
      }
    });
  }

  // ---- Search & Filters ----
  function initFilters() {
    let timer = null;
    $("searchInput").addEventListener("input", (e) => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        state.query = e.target.value.trim();
        loadFeed(true);
      }, 220);
    });

    $("includeDemoToggle").addEventListener("change", async (e) => {
      state.includeDemo = e.target.checked;
      await refreshAll();
    });

    $("clearRepoFilter").addEventListener("click", async () => {
      state.repo = "";
      updateRepoFilterPill();
      await loadFeed(true);
      await loadSummary();
    });

    $("loadMoreBtn").addEventListener("click", () => loadFeed(false));
  }

  // ---- API Explorer ----
  function initExplorer() {
    const list = $("endpointList");
    list.innerHTML = ENDPOINTS.map(
      (ep, i) => `
        <button type="button" class="endpoint-btn ${i === 1 ? "active" : ""}" data-ep-index="${i}">
          <span class="endpoint-path">${escapeHtml(ep.method)} ${escapeHtml(ep.path)}</span>
          <span class="endpoint-desc">${escapeHtml(ep.desc)}</span>
        </button>
      `
    ).join("");

    list.querySelectorAll(".endpoint-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        list.querySelectorAll(".endpoint-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.activeEndpoint = ENDPOINTS[Number(btn.dataset.epIndex)];
        runExplorerRequest();
      });
    });

    $("runEndpointBtn").addEventListener("click", runExplorerRequest);
    $("copyCurlBtn").addEventListener("click", async () => {
      const cmd = $("curlPreview").textContent;
      try {
        await navigator.clipboard.writeText(cmd);
        showToast("Copied curl command.");
      } catch {
        showToast("Could not copy to clipboard.", "err");
      }
    });
  }

  async function runExplorerRequest() {
    const ep = state.activeEndpoint;
    const base = window.location.origin;
    $("explorerActiveTitle").textContent = `${ep.method} ${ep.path}`;
    $("curlPreview").textContent = `curl -s "${base}${ep.path}" | python -m json.tool`;
    $("explorerMeta").textContent = "Fetching…";
    const t0 = performance.now();
    try {
      const data = await apiFetch(ep.path);
      const ms = Math.round(performance.now() - t0);
      $("explorerMeta").textContent = `200 OK · ${ms} ms`;
      $("jsonPreview").textContent = JSON.stringify(data, null, 2);
    } catch (err) {
      $("explorerMeta").textContent = `Error: ${err.message}`;
      $("jsonPreview").textContent = JSON.stringify({ error: err.message }, null, 2);
    }
  }

  // ---- Ingest Event Tab ----
  function buildIngestPayload() {
    const tags = $("evTags")
      .value.split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    const payload = {
      source: $("evSource").value.trim() || "custom",
      event_type: $("evType").value.trim() || "milestone",
      title: $("evTitle").value.trim() || "Shipped Personal Life API v1",
    };
    const summary = $("evSummary").value.trim();
    const url = $("evUrl").value.trim();
    if (summary) payload.summary = summary;
    if (tags.length) payload.tags = tags;
    if (url) payload.url = url;
    return payload;
  }

  function updateIngestCurl() {
    const payload = buildIngestPayload();
    const base = window.location.origin;
    const body = JSON.stringify(payload, null, 2);
    $("ingestCurlPreview").textContent = `curl -X POST "${base}/api/v1/events" \\\n  -H "Content-Type: application/json" \\\n  -d '${body}'`;
  }

  function initIngest() {
    ["evSource", "evType", "evTitle", "evSummary", "evTags", "evUrl"].forEach((id) => {
      $(id).addEventListener("input", updateIngestCurl);
    });
    updateIngestCurl();

    $("copyIngestCurlBtn").addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText($("ingestCurlPreview").textContent);
        showToast("Copied POST curl command.");
      } catch {
        showToast("Could not copy to clipboard.", "err");
      }
    });

    $("ingestForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const payload = buildIngestPayload();
        const data = await apiFetch("/api/v1/events", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        showToast(`Event #${data.event.id} saved to your Personal API.`);
        $("evTitle").value = "";
        $("evSummary").value = "";
        updateIngestCurl();
        await refreshAll();
      } catch (err) {
        showToast(err.message, "err");
      }
    });
  }

  async function refreshAll() {
    await Promise.all([
      loadHealth(),
      loadSummary(),
      loadHeatmap(),
      loadFeed(true),
      loadSyncHistory(),
    ]);
  }

  // ---- Boot ----
  initTabs();
  initApiKeyButton();
  initSyncForm();
  initFilters();
  initExplorer();
  initIngest();
  refreshAll();
})();
