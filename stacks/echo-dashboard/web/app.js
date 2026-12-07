(() => {
  "use strict";

  const POLL_INTERVAL_MS = 60_000;
  const FETCH_TIMEOUT_MS = 8_000;
  const STALE_CLIENT_MIN = 20;
  const THEME_STORAGE_KEY = "echo_dashboard_theme";

  const WEEKDAYS_JA = ["日", "月", "火", "水", "木", "金", "土"];

  const STATUS_LABELS = {
    ok: "正常",
    warn: "注意",
    stale: "遅延",
    error: "異常",
    unknown: "不明",
  };

  const els = {
    overallBadge: document.getElementById("overall-badge"),
    syncMeta: document.getElementById("sync-meta"),
    themeBtn: document.getElementById("theme-btn"),
    fullscreenBtn: document.getElementById("fullscreen-btn"),
    keepaliveBtn: document.getElementById("keepalive-btn"),
    keepaliveAudio: document.getElementById("keepalive-audio"),
    clockHm: document.getElementById("clock-hm"),
    clockSec: document.getElementById("clock-sec"),
    clockDate: document.getElementById("clock-date"),
    kpiZabbix: document.getElementById("kpi-zabbix"),
    kpiContainers: document.getElementById("kpi-containers"),
    kpiUptime: document.getElementById("kpi-uptime"),
    noticeBar: document.getElementById("notice-bar"),
    hostLoad: document.getElementById("host-load"),
    resourceList: document.getElementById("resource-list"),
    jobsSummary: document.getElementById("jobs-summary"),
    zabbixProblemStrip: document.getElementById("zabbix-problem-strip"),
    jobsList: document.getElementById("jobs-list"),
  };

  let lastData = null;
  let lastFetchOkAt = null;
  let consecutiveFailures = 0;
  let keepAliveDesired = false;
  let wakeLockSentinel = null;

  function pad2(n) {
    return String(n).padStart(2, "0");
  }

  function updateClock() {
    const now = new Date();
    els.clockHm.textContent = `${pad2(now.getHours())}:${pad2(now.getMinutes())}`;
    els.clockSec.textContent = `:${pad2(now.getSeconds())}`;
    els.clockDate.textContent = `${now.getFullYear()}年${now.getMonth() + 1}月${now.getDate()}日 (${WEEKDAYS_JA[now.getDay()]})`;
  }

  /* Theme toggle (Horizon Morning / Evening) */
  function applyTheme(theme) {
    const normalized = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", normalized);
    els.themeBtn.textContent = normalized === "dark" ? "昼間" : "夜間";
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, normalized);
    } catch (_err) {
      // Ignore storage restriction on kiosk/private contexts
    }
  }

  function initTheme() {
    let saved = "light";
    try {
      saved = window.localStorage.getItem(THEME_STORAGE_KEY) || "light";
    } catch (_err) {
      saved = "light";
    }
    applyTheme(saved);
    els.themeBtn.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme");
      applyTheme(current === "dark" ? "light" : "dark");
    });
  }

  /* Fullscreen helper */
  function syncFullscreenButton() {
    if (!document.fullscreenEnabled) {
      els.fullscreenBtn.hidden = true;
      return;
    }
    els.fullscreenBtn.hidden = false;
    els.fullscreenBtn.textContent = document.fullscreenElement ? "通常" : "全画面";
  }

  function initFullscreen() {
    syncFullscreenButton();
    if (!document.fullscreenEnabled) {
      return;
    }
    els.fullscreenBtn.addEventListener("click", () => {
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
      } else {
        document.documentElement.requestFullscreen().catch(() => {});
      }
    });
    document.addEventListener("fullscreenchange", syncFullscreenButton);
  }

  /* Silk Browser Keep-Awake (silent audio loop + Wake Lock API + watchdog) */
  function isKeepAlivePlaying() {
    return Boolean(els.keepaliveAudio && !els.keepaliveAudio.paused && !els.keepaliveAudio.ended);
  }

  function renderKeepAliveState() {
    const active = isKeepAlivePlaying();
    els.keepaliveBtn.setAttribute("aria-pressed", active ? "true" : "false");
    els.keepaliveBtn.classList.remove("ctrl-primary", "ctrl-active");
    if (active) {
      els.keepaliveBtn.textContent = "常時表示 ON";
      els.keepaliveBtn.classList.add("ctrl-active");
    } else {
      els.keepaliveBtn.textContent = "常時表示 OFF";
      els.keepaliveBtn.classList.add("ctrl-primary");
    }
    renderNoticeBar();
  }

  async function requestScreenWakeLock() {
    if (!("wakeLock" in navigator) || !navigator.wakeLock || typeof navigator.wakeLock.request !== "function") {
      return;
    }
    try {
      wakeLockSentinel = await navigator.wakeLock.request("screen");
      wakeLockSentinel.addEventListener("release", () => {
        wakeLockSentinel = null;
      });
    } catch (_err) {
      // Optional enhancement; silent audio handles Silk keep-awake
    }
  }

  function releaseScreenWakeLock() {
    if (wakeLockSentinel) {
      wakeLockSentinel.release().catch(() => {});
      wakeLockSentinel = null;
    }
  }

  async function startKeepAlive(fromUserTap) {
    keepAliveDesired = true;
    try {
      els.keepaliveAudio.volume = 0.01;
      els.keepaliveAudio.loop = true;
      const playPromise = els.keepaliveAudio.play();
      if (playPromise && typeof playPromise.then === "function") {
        await playPromise;
      }
      await requestScreenWakeLock();
      if (fromUserTap && document.fullscreenEnabled && !document.fullscreenElement) {
        document.documentElement.requestFullscreen().catch(() => {});
      }
    } catch (_err) {
      if (!fromUserTap) {
        keepAliveDesired = false;
      }
    }
    renderKeepAliveState();
  }

  function stopKeepAlive() {
    keepAliveDesired = false;
    try {
      els.keepaliveAudio.pause();
    } catch (_err) {
      // Ignore
    }
    releaseScreenWakeLock();
    renderKeepAliveState();
  }

  function initKeepAlive() {
    els.keepaliveBtn.addEventListener("click", () => {
      if (isKeepAlivePlaying()) {
        stopKeepAlive();
      } else {
        startKeepAlive(true);
      }
    });

    els.noticeBar.addEventListener("click", () => {
      if (els.noticeBar.classList.contains("is-actionable") && !isKeepAlivePlaying()) {
        startKeepAlive(true);
      }
    });

    const recoverIfDesired = () => {
      if (keepAliveDesired && !isKeepAlivePlaying()) {
        startKeepAlive(false);
      } else {
        renderKeepAliveState();
      }
    };

    els.keepaliveAudio.addEventListener("play", renderKeepAliveState);
    els.keepaliveAudio.addEventListener("pause", renderKeepAliveState);
    els.keepaliveAudio.addEventListener("ended", recoverIfDesired);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible" && keepAliveDesired) {
        recoverIfDesired();
      }
    });

    window.setInterval(() => {
      if (keepAliveDesired && !isKeepAlivePlaying()) {
        startKeepAlive(false);
      }
    }, 30_000);

    // Optimistic silent start (succeeds if browser allows; stays OFF gracefully on Silk until 1 tap)
    startKeepAlive(false);
  }

  /* Rendering helpers (DOM API only — zero innerHTML) */
  function setStatusPill(el, status) {
    const norm = STATUS_LABELS[status] ? status : "unknown";
    el.className = `status-pill status-${norm}`;
    el.textContent = STATUS_LABELS[norm];
  }

  function formatIsoHm(iso) {
    if (!iso) return "--:--";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "--:--";
    return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }

  function computeClientStale(data) {
    if (!data || !data.generated_at) return false;
    const ts = new Date(data.generated_at).getTime();
    if (Number.isNaN(ts)) return false;
    return (Date.now() - ts) / 60_000 > STALE_CLIENT_MIN;
  }

  function renderNoticeBar() {
    const alerts = lastData && Array.isArray(lastData.alerts) ? lastData.alerts.slice() : [];
    const clientStale = computeClientStale(lastData);
    if (clientStale && !alerts.includes("監視データ更新遅延")) {
      alerts.push("監視データ更新遅延");
    }
    if (consecutiveFailures > 0) {
      alerts.push("通信一時断（前回値を表示中）");
    }

    els.noticeBar.classList.remove("notice-warn", "notice-error", "is-actionable");
    if (alerts.length > 0) {
      els.noticeBar.hidden = false;
      els.noticeBar.textContent = alerts.join(" / ");
      const isErr = lastData && lastData.overall_status === "error";
      els.noticeBar.classList.add(isErr ? "notice-error" : "notice-warn");
      return;
    }

    if (!isKeepAlivePlaying()) {
      els.noticeBar.hidden = false;
      els.noticeBar.textContent = "右上の「常時表示」をタップで開始";
      els.noticeBar.classList.add("is-actionable");
      return;
    }

    els.noticeBar.hidden = true;
    els.noticeBar.textContent = "";
  }

  function renderResources(host) {
    els.resourceList.replaceChildren();
    const rows = [];
    if (host && typeof host.memory_used_pct === "number") {
      rows.push({ label: "メモリ", pct: host.memory_used_pct, mounted: true });
    }
    const disks = host && Array.isArray(host.disks) ? host.disks : [];
    for (const d of disks) {
      rows.push({
        label: String(d.label || "ディスク"),
        pct: typeof d.used_pct === "number" ? d.used_pct : null,
        mounted: d.mounted !== false,
      });
    }

    if (rows.length === 0) {
      rows.push({ label: "メモリ", pct: null, mounted: true });
    }

    for (const item of rows) {
      const row = document.createElement("div");
      row.className = "res-row";

      const labelEl = document.createElement("span");
      labelEl.className = "res-label";
      labelEl.textContent = item.label;

      const track = document.createElement("div");
      track.className = "res-track";
      const fill = document.createElement("div");
      fill.className = "res-fill";
      const clamped = item.pct === null ? 0 : Math.max(0, Math.min(100, item.pct));
      fill.style.inlineSize = `${clamped}%`;
      if (!item.mounted || (item.pct !== null && item.pct >= 90)) {
        fill.classList.add("bar-error");
      } else if (item.pct !== null && item.pct >= 80) {
        fill.classList.add("bar-warn");
      }
      track.appendChild(fill);

      const pctEl = document.createElement("span");
      pctEl.className = "res-pct num";
      pctEl.textContent = !item.mounted
        ? "未接続"
        : item.pct === null
          ? "--%"
          : `${Math.round(item.pct)}%`;

      row.append(labelEl, track, pctEl);
      els.resourceList.appendChild(row);
    }
  }

  function renderJobs(jobs, zabbix) {
    els.jobsList.replaceChildren();
    const list = Array.isArray(jobs) ? jobs : [];
    const okCount = list.filter((j) => j.status === "ok").length;
    els.jobsSummary.textContent = list.length > 0 ? `${okCount} / ${list.length} 正常` : "--";

    if (zabbix && zabbix.active_problems_count > 0) {
      const probs = Array.isArray(zabbix.problems) ? zabbix.problems : [];
      const detail = probs
        .map((p) => (p.since ? `${p.severity_label} (${p.since}〜)` : p.severity_label))
        .filter(Boolean)
        .join(" / ");
      els.zabbixProblemStrip.hidden = false;
      els.zabbixProblemStrip.textContent = detail
        ? `Zabbix 未解決障害 ${zabbix.active_problems_count} 件: ${detail}`
        : `Zabbix 未解決障害 ${zabbix.active_problems_count} 件`;
    } else {
      els.zabbixProblemStrip.hidden = true;
      els.zabbixProblemStrip.textContent = "";
    }

    for (const job of list) {
      const row = document.createElement("div");
      row.className = "job-row";

      const nameEl = document.createElement("span");
      nameEl.className = "job-name";
      nameEl.textContent = String(job.label || job.id || "");

      const timeEl = document.createElement("span");
      timeEl.className = "job-time num";
      if (job.last_run_hhmm && typeof job.hours_ago === "number") {
        timeEl.textContent = `${job.last_run_hhmm} (${job.hours_ago.toFixed(1)}h前)`;
      } else if (typeof job.hours_ago === "number") {
        timeEl.textContent = `${job.hours_ago.toFixed(1)}h前`;
      } else {
        timeEl.textContent = "--";
      }

      const badgeEl = document.createElement("span");
      setStatusPill(badgeEl, job.status);

      row.append(nameEl, timeEl, badgeEl);
      els.jobsList.appendChild(row);
    }
  }

  function renderStatus(data) {
    const clientStale = computeClientStale(data);
    let overall = data.overall_status || "unknown";
    if (clientStale && overall === "ok") {
      overall = "warn";
    }
    setStatusPill(els.overallBadge, overall);

    const updatedHm = formatIsoHm(data.source_generated_at || data.generated_at);
    if (consecutiveFailures > 0) {
      els.syncMeta.textContent = `再試行中 · ${updatedHm}`;
      els.syncMeta.classList.add("is-warn");
    } else if (clientStale) {
      els.syncMeta.textContent = `更新遅延 · ${updatedHm}`;
      els.syncMeta.classList.add("is-warn");
    } else {
      els.syncMeta.textContent = `更新 ${updatedHm}`;
      els.syncMeta.classList.remove("is-warn");
    }

    const zabbix = data.zabbix || {};
    const zCount = typeof zabbix.active_problems_count === "number" ? zabbix.active_problems_count : null;
    els.kpiZabbix.textContent = zCount === null ? "--" : `${zCount} 件`;
    els.kpiZabbix.className = "kpi-value num";
    if (zCount === 0) {
      els.kpiZabbix.classList.add("val-ok");
    } else if (zCount !== null && zCount > 0) {
      els.kpiZabbix.classList.add("val-error");
    }

    const cont = data.containers || {};
    const running = typeof cont.running === "number" ? cont.running : null;
    const total = typeof cont.total === "number" ? cont.total : null;
    els.kpiContainers.textContent =
      running !== null && total !== null ? `${running} / ${total}` : "--/--";
    els.kpiContainers.className = "kpi-value num";
    if (cont.unhealthy > 0 || cont.anomalies_count > 0) {
      els.kpiContainers.classList.add("val-error");
    } else if (total !== null && running !== null && running < total) {
      els.kpiContainers.classList.add("val-warn");
    } else if (total !== null && total > 0) {
      els.kpiContainers.classList.add("val-ok");
    }

    const host = data.host || {};
    if (typeof host.uptime_days === "number") {
      els.kpiUptime.textContent =
        host.uptime_days > 0 ? `${host.uptime_days} 日` : `${host.uptime_hours || 0} 時間`;
    } else {
      els.kpiUptime.textContent = "--";
    }

    els.hostLoad.textContent =
      typeof host.load_1m === "number" ? `Load ${host.load_1m.toFixed(2)}` : "Load --";

    renderResources(host);
    renderJobs(data.jobs, zabbix);
    renderNoticeBar();
  }

  async function pollStatus() {
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const timeoutId = controller
      ? window.setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS)
      : null;

    try {
      const response = await fetch(`data/status.json?t=${Date.now()}`, {
        cache: "no-store",
        signal: controller ? controller.signal : undefined,
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const payload = await response.json();
      if (!payload || typeof payload !== "object") {
        throw new Error("Invalid JSON payload");
      }
      lastData = payload;
      lastFetchOkAt = Date.now();
      consecutiveFailures = 0;
      renderStatus(payload);
    } catch (_err) {
      consecutiveFailures += 1;
      if (lastData) {
        renderStatus(lastData);
      } else {
        setStatusPill(els.overallBadge, "warn");
        els.syncMeta.textContent = "接続待機中";
        els.syncMeta.classList.add("is-warn");
        renderNoticeBar();
      }
    } finally {
      if (timeoutId !== null) {
        window.clearTimeout(timeoutId);
      }
    }
  }

  function init() {
    initTheme();
    initFullscreen();
    initKeepAlive();

    updateClock();
    window.setInterval(updateClock, 1_000);

    pollStatus();
    window.setInterval(pollStatus, POLL_INTERVAL_MS);
    window.addEventListener("online", pollStatus);
    window.setInterval(() => {
      if (lastData && lastFetchOkAt) {
        renderStatus(lastData);
      }
    }, 60_000);
  }

  init();
})();
