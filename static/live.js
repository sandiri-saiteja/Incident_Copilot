"use strict";

(() => {
  const element = (id) => document.getElementById(id);
  async function refreshRecovery() {
    const panel = element("notes-recovery");
    if (!panel) return;
    try {
      const response = await fetch("/api/recovery/status", {
        cache: "no-store", signal: AbortSignal.timeout(4000),
      });
      if (!response.ok) throw new Error();
      const job = await response.json();
      panel.hidden = job.state === "disabled";
      element("notes-phase").textContent = job.state.replaceAll("_", " ");
      element("notes-source").textContent = [
        job.pattern, job.route === "reuse" ? "Reused verified repair" : job.route,
        job.recall, job.attempts ? "Attempts " + job.attempts : "",
      ].filter(Boolean).join(" · ");
      element("notes-detail").textContent = job.detail || "";
    } catch {
      element("notes-phase").textContent = "Status unavailable";
    }
    setTimeout(refreshRecovery, panel.hidden ? 15000 : 2500);
  }
  refreshRecovery();
  const consolePanel = document.querySelector(".live-console");
  const status = element("live-status");
  const audio = element("live-audio");
  const copy = element("live-copy");
  const test = element("live-test");
  const voiceStatus = element("live-voice-status");
  const notice = element("live-notice");
  const history = element("live-history");
  const historyList = element("live-history-list");
  const historyCount = element("live-history-count");
  const speech = window.speechSynthesis;
  const Speech = window.SpeechSynthesisUtterance;
  const supportsVoice = Boolean(speech && Speech);
  const clock = new Intl.DateTimeFormat(undefined, {
    hour: "numeric", minute: "2-digit", second: "2-digit", timeZoneName: "short",
  });
  const dateAndTime = new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium", timeStyle: "medium",
  });
  let armed = false;
  let connected = false;
  let triggering = false;
  let lastAlertId = "";
  let latestAlert;

  function setNotice(message) {
    notice.textContent = message;
    notice.hidden = !message;
  }

  function speak(text) {
    const utterance = new Speech(text);
    const voices = speech.getVoices();
    const preferred = voices.find((voice) => /^en/i.test(voice.lang) && /david|guy|mark/i.test(voice.name));
    if (preferred) utterance.voice = preferred;
    utterance.lang = preferred?.lang || "en-US";
    utterance.pitch = 0.86;
    utterance.rate = 0.98;
    utterance.onerror = (event) => {
      if (event.error === "canceled" || event.error === "interrupted") return;
      voiceStatus.textContent = "Voice playback is unavailable. Alerts are visible below.";
    };
    speech.cancel();
    speech.speak(utterance);
  }

  function readData(event) {
    let alert;
    try {
      alert = JSON.parse(event.data);
    } catch {
      setNotice("The monitor received an unreadable alert.");
      return null;
    }
    return alert;
  }

  function classifySource(alert) {
    const service = typeof alert.service === "string" ? alert.service.trim() : "";
    const guardianDrill = alert.origin === "guardian-drill";
    if (guardianDrill && service === "Guardian sync drill" && (alert.kind === "error" || alert.kind === "recovery")) {
      const recovered = alert.kind === "recovery";
      return {
        key: recovered ? "guardian-drill-recovered" : "guardian-drill-failed",
        label: recovered ? "Guardian drill recovered" : "Guardian drill failure",
        provenance: "Controlled drill",
        detailFallback: recovered ? "Recovery" : "Drill failure",
      };
    }
    const connectedApp = alert.origin === "connected-app";
    if (connectedApp && service === "Guardian Android") {
      return {
        key: "guardian-sync",
        label: alert.location.startsWith("Flutter ") ? "Guardian app error" : "Guardian sync",
        provenance: "Real app",
        detailFallback: alert.location === "Incident sync setup" ? "Setup check" : "Sync failure",
      };
    }
    if (connectedApp && service === "Guardian Android test build") {
      return { key: "guardian-lab", label: "Guardian lab check", provenance: "Test build", detailFallback: "Security" };
    }
    if (!connectedApp && service === "Checkout simulator") {
      return { key: "checkout-sim", label: "Checkout simulation", provenance: "Demo", detailFallback: "Simulated error" };
    }
    if (connectedApp) {
      return {
        key: "connected-app",
        label: "Connected app",
        provenance: "External app",
        detailFallback: alert.kind === "security" ? "Security" : "App error",
      };
    }
    if (service === "Incident Copilot") {
      return { key: "portal-error", label: "Portal server", provenance: "Server error", detailFallback: "App error" };
    }
    return {
      key: "unknown",
      label: "Application",
      provenance: "Live event",
      detailFallback: alert.kind === "security" ? "Security" : "App error",
    };
  }

  function normalize(alert) {
    if (!alert || typeof alert.title !== "string" || typeof alert.occurred_at !== "string") return null;
    const occurred = new Date(alert.occurred_at);
    if (!Number.isFinite(occurred.getTime())) return null;
    const originInfo = classifySource(alert);
    const detail = Number.isInteger(alert.code) ? `HTTP ${alert.code}` : originInfo.detailFallback;
    const service = typeof alert.service === "string" && alert.service.trim() ? alert.service.trim() : "Unknown source";
    const location = typeof alert.location === "string" && alert.location.trim() ? alert.location.trim() : "Unknown location";
    return { ...alert, occurred, detail, originInfo, source: `${service} · ${location}` };
  }

  function showLatest(alert) {
    latestAlert = alert;
    copy.disabled = !alert || !navigator.clipboard?.writeText;
    const origin = element("live-origin");
    if (!alert) {
      const time = element("live-time");
      time.removeAttribute("datetime");
      time.textContent = "—";
      element("live-error").textContent = "Waiting for an error";
      origin.textContent = "";
      origin.hidden = true;
      delete origin.dataset.source;
      element("live-code").hidden = true;
      for (const field of ["source", "cause", "evidence"]) element(`live-${field}`).textContent = "—";
      delete consolePanel.dataset.alert;
      delete consolePanel.dataset.source;
      return;
    }
    const { occurred, detail, originInfo, source } = alert;
    element("live-time").dateTime = occurred.toISOString();
    element("live-time").textContent = dateAndTime.format(occurred);
    element("live-error").textContent = alert.title;
    origin.textContent = `${originInfo.label} · ${originInfo.provenance}`;
    origin.dataset.source = originInfo.key;
    origin.hidden = false;
    element("live-code").textContent = detail;
    element("live-code").hidden = false;
    element("live-source").textContent = source;
    element("live-cause").textContent = alert.cause;
    element("live-evidence").textContent = alert.evidence;
    consolePanel.dataset.alert = "active";
    consolePanel.dataset.source = originInfo.key;
  }

  function historyItem(alert) {
    const row = document.createElement("li");
    row.dataset.source = alert.originInfo.key;
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    const badge = document.createElement("span");
    badge.className = "live-origin";
    badge.dataset.source = alert.originInfo.key;
    badge.textContent = alert.originInfo.label;
    const label = document.createElement("span");
    label.textContent = `${alert.detail} · ${alert.title}`;
    summary.append(badge, " ", label);
    const time = document.createElement("time");
    time.dateTime = alert.occurred.toISOString();
    time.textContent = `${dateAndTime.format(alert.occurred)} · ${alert.originInfo.provenance} · ${alert.source}`;
    details.append(summary, time);
    for (const value of [alert.cause, alert.evidence]) {
      const paragraph = document.createElement("p");
      paragraph.textContent = value;
      details.append(paragraph);
    }
    row.append(details);
    return row;
  }

  function updateHistoryCount() {
    const count = historyList.children.length;
    historyCount.textContent = String(count);
    history.hidden = count === 0;
  }

  function restoreHistory(event) {
    const data = readData(event);
    if (!Array.isArray(data)) return;
    lastAlertId = event.lastEventId;
    const records = data.map(normalize).filter(Boolean).reverse();
    historyList.replaceChildren(...records.map(historyItem));
    updateHistoryCount();
    showLatest(records[0]);
  }

  function render(event) {
    if (event.lastEventId && event.lastEventId === lastAlertId) return;
    const alert = normalize(readData(event));
    if (!alert) {
      setNotice("The monitor received an incomplete alert.");
      return;
    }
    lastAlertId = event.lastEventId;
    showLatest(alert);
    historyList.prepend(historyItem(alert));
    if (historyList.children.length > 50) historyList.lastElementChild.remove();
    updateHistoryCount();
    setNotice("");
    document.dispatchEvent(new CustomEvent("incidentcopilot:fault"));
    if (armed) {
      speak(`Jarvis alert. ${alert.originInfo.label}. ${alert.title}. ${alert.detail}, at ${clock.format(alert.occurred)}. Source, ${alert.service}, ${alert.location}. ${alert.cause}`);
    }
  }

  copy.addEventListener("click", async () => {
    if (!latestAlert) return;
    const { title, occurred, detail, originInfo, source, cause, evidence } = latestAlert;
    const summary = [
      title,
      `Origin: ${originInfo.label} (${originInfo.provenance})`,
      `Type: ${detail}`,
      `Time: ${occurred.toISOString()}`,
      `Source: ${source}`,
      `Cause: ${cause}`,
      `Evidence: ${evidence}`,
    ].join("\n");
    try {
      await navigator.clipboard.writeText(summary);
      setNotice("Latest alert copied.");
    } catch {
      setNotice("Clipboard unavailable. You can select the alert details to copy them.");
    }
  });

  if (!supportsVoice) {
    audio.disabled = true;
    voiceStatus.textContent = "This browser cannot speak alerts. Live alerts still appear below.";
  } else {
    audio.addEventListener("click", () => {
      armed = !armed;
      audio.setAttribute("aria-pressed", String(armed));
      audio.textContent = armed ? "Mute voice alerts" : "Enable voice alerts";
      voiceStatus.textContent = armed ? "Voice alerts are on." : "Voice alerts are muted.";
      if (armed) speak("Jarvis monitoring is online.");
      else speech.cancel();
    });
  }

  const guardianPanel = element("guardian-status-panel");
  const guardianState = element("guardian-state");
  const guardianMeta = element("guardian-meta");
  const guardianPollNote = element("guardian-poll-note");
  const guardianReport = element("guardian-report");
  const guardianReportBadge = element("guardian-report-badge");
  const guardianReportId = element("guardian-report-id");
  const guardianReportEmpty = element("guardian-report-empty");
  const guardianReportDetails = element("guardian-report-details");
  const guardianReportOccurred = element("guardian-report-occurred");
  const guardianReportRecovered = element("guardian-report-recovered");
  const guardianReportReason = element("guardian-report-reason");
  const guardianReportFix = element("guardian-report-fix");
  const guardianReportMemory = element("guardian-report-memory");
  const guardianMemoryLabels = new Map([
    ["pending", "Saving the verified lesson…"],
    ["hindsight", "Saved in Hindsight"],
    ["local", "Saved in local agent memory"],
    ["unavailable", "Agent memory unavailable"],
  ]);
  let guardianInFlight = false;
  let lastGuardianStatus = null;

  function parseIsoDate(value) {
    if (typeof value !== "string" || !value.trim()) return null;
    const parsed = new Date(value);
    return Number.isFinite(parsed.getTime()) ? parsed : null;
  }

  function parseGuardianStatus(payload) {
    if (!payload || typeof payload !== "object" || typeof payload.online !== "boolean") return null;
    const updatedAt = parseIsoDate(payload.updated_at);
    if (!updatedAt) return null;
    const lastSeen = payload.last_seen === null ? null : parseIsoDate(payload.last_seen);
    if (payload.last_seen !== null && !lastSeen) return null;
    let latestReport = null;
    if (payload.latest_report !== null && payload.latest_report !== undefined) {
      const report = payload.latest_report;
      if (!report || typeof report !== "object") return null;
      if (typeof report.report_id !== "string" || !report.report_id.trim()) return null;
      if (report.status !== "failed" && report.status !== "recovered") return null;
      const occurredAt = parseIsoDate(report.occurred_at);
      if (!occurredAt) return null;
      const recoveredAt = report.recovered_at === null ? null : parseIsoDate(report.recovered_at);
      if (report.recovered_at !== null && !recoveredAt) return null;
      if (typeof report.reason !== "string") return null;
      if (report.fix !== null && typeof report.fix !== "string") return null;
      latestReport = {
        reportId: report.report_id.trim(),
        status: report.status,
        occurredAt,
        recoveredAt,
        reason: report.reason,
        fix: report.fix,
        memory: report.memory,
      };
    }
    return { online: payload.online, lastSeen, updatedAt, latestReport, error: payload.latest_error };
  }

  function setTimeElement(node, date, fallback) {
    if (date) {
      node.dateTime = date.toISOString();
      node.textContent = dateAndTime.format(date);
    } else {
      node.removeAttribute("datetime");
      node.textContent = fallback;
    }
  }

  function renderGuardianReport(report) {
    if (!report) {
      guardianReport.dataset.reportState = "empty";
      guardianReportBadge.hidden = true;
      guardianReportBadge.textContent = "";
      delete guardianReportBadge.dataset.status;
      guardianReportId.hidden = true;
      guardianReportId.textContent = "";
      guardianReportEmpty.hidden = false;
      guardianReportDetails.hidden = true;
      return;
    }
    const recovered = report.status === "recovered";
    guardianReport.dataset.reportState = report.status;
    guardianReportBadge.textContent = recovered ? "Recovered · Controlled drill" : "Failed · Controlled drill";
    guardianReportBadge.dataset.status = report.status;
    guardianReportBadge.hidden = false;
    guardianReportId.textContent = `Report #${report.reportId}`;
    guardianReportId.hidden = false;
    guardianReportEmpty.hidden = true;
    guardianReportDetails.hidden = false;
    setTimeElement(guardianReportOccurred, report.occurredAt, "—");
    setTimeElement(guardianReportRecovered, report.recoveredAt, recovered ? "—" : "Pending retry");
    guardianReportReason.textContent = report.reason || "—";
    guardianReportFix.textContent = report.fix || (recovered ? "—" : "Waiting for recovery retry and read-back.");
    guardianReportMemory.textContent = guardianMemoryLabels.get(report.memory) ||
      (recovered ? "—" : "Waiting for verified recovery");
  }

  function renderGuardianStatus(data) {
    lastGuardianStatus = data;
    guardianPanel.dataset.guardianState = data.online ? "online" : "offline";
    guardianState.textContent = data.online ? "Online" : "Offline";
    const lastSeenLabel = data.lastSeen ? clock.format(data.lastSeen) : "never";
    guardianMeta.textContent = `Last seen: ${lastSeenLabel} · Checked: ${clock.format(data.updatedAt)}`;
    guardianPollNote.textContent = "";
    guardianPollNote.hidden = true;
    const diagnostic = element("guardian-error-memory");
    diagnostic.hidden = !data.error;
    if (data.error) {
      const e = data.error;
      const state = { pending: "Checking memory", hindsight: "Saved in Hindsight",
        local: "Saved locally", retry: "Memory save pending retry" }[e.state];
      const prior = e.previous ? " Previous observation (" + e.source + "): " + e.previous : "";
      diagnostic.textContent = e.operation + " · " + e.reason.replaceAll("_", " ") +
        " · " + state + ". " + e.check + prior;
    }
    renderGuardianReport(data.latestReport);
  }

  function renderGuardianError() {
    if (lastGuardianStatus) {
      guardianPanel.dataset.guardianState = "stale";
      guardianState.textContent = "Stale";
      guardianPollNote.textContent = `Status refresh failed; showing last update from ${clock.format(lastGuardianStatus.updatedAt)}. Retrying every second.`;
    } else {
      guardianPanel.dataset.guardianState = "error";
      guardianState.textContent = "Status unavailable";
      guardianMeta.textContent = "Last seen: — · Checked: —";
      guardianPollNote.textContent = "Could not refresh Guardian status. Retrying every second.";
      renderGuardianReport(null);
    }
    guardianPollNote.hidden = false;
  }

  async function pollGuardian() {
    if (!guardianPanel || guardianInFlight) return;
    guardianInFlight = true;
    const options = { cache: "no-store" };
    let timer = null;
    if (typeof AbortSignal?.timeout === "function") {
      options.signal = AbortSignal.timeout(3500);
    } else if (typeof AbortController === "function") {
      const controller = new AbortController();
      options.signal = controller.signal;
      timer = window.setTimeout(() => controller.abort(), 3500);
    }
    try {
      const response = await fetch("/api/live/guardian", options);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const parsed = parseGuardianStatus(await response.json());
      if (!parsed) throw new Error("Invalid Guardian status payload");
      renderGuardianStatus(parsed);
    } catch {
      renderGuardianError();
    } finally {
      if (timer !== null) window.clearTimeout(timer);
      guardianInFlight = false;
    }
  }

  if (guardianPanel) {
    pollGuardian();
    window.setInterval(pollGuardian, 1000);
  }

  const shieldPanel = element("shield-status-panel");
  const shieldState = element("shield-state");
  const shieldMeta = element("shield-meta");
  const shieldPollNote = element("shield-poll-note");
  const shieldLatest = element("shield-latest");
  const shieldLatestBadge = element("shield-latest-badge");
  const shieldLatestSuppressed = element("shield-latest-suppressed");
  const shieldLatestEmpty = element("shield-latest-empty");
  const shieldLatestDetails = element("shield-latest-details");
  const shieldLatestOccurred = element("shield-latest-occurred");
  const shieldLatestEndpoint = element("shield-latest-endpoint");
  const shieldLatestReason = element("shield-latest-reason");
  const shieldLatestMemory = element("shield-latest-memory");
  const shieldCountNodes = new Map([
    ["unauthorized", element("shield-count-unauthorized")],
    ["malformed_payload", element("shield-count-malformed_payload")],
    ["out_of_order_recovery", element("shield-count-out_of_order_recovery")],
  ]);
  const shieldMemoryLabels = new Map([
    ["pending", "Saving the shield lesson…"],
    ["hindsight", "Saved in Hindsight"],
    ["local", "Saved in local agent memory"],
    ["unavailable", "Agent memory unavailable"],
  ]);
  let shieldInFlight = false;
  let lastShieldStatus = null;

  function parseShieldStatus(payload) {
    if (!payload || typeof payload !== "object") return null;
    if (typeof payload.total_blocked !== "number" || !Number.isFinite(payload.total_blocked)) return null;
    if (typeof payload.active_alert !== "boolean") return null;
    const updatedAt = parseIsoDate(payload.updated_at);
    if (!updatedAt) return null;
    if (!payload.by_reason || typeof payload.by_reason !== "object") return null;
    let latestEvent = null;
    if (payload.latest_event !== null && payload.latest_event !== undefined) {
      const event = payload.latest_event;
      if (!event || typeof event !== "object") return null;
      const occurredAt = parseIsoDate(event.occurred_at);
      if (!occurredAt || typeof event.label !== "string" || typeof event.endpoint !== "string") return null;
      if (typeof event.status !== "number" || !Number.isFinite(event.status)) return null;
      const suppressed = typeof event.suppressed_count === "number" && Number.isFinite(event.suppressed_count)
        ? event.suppressed_count : 0;
      latestEvent = {
        label: event.label,
        endpoint: event.endpoint,
        status: event.status,
        occurredAt,
        suppressedCount: suppressed,
        memory: event.memory,
      };
    }
    return {
      totalBlocked: payload.total_blocked,
      activeAlert: payload.active_alert,
      updatedAt,
      byReason: payload.by_reason,
      latestEvent,
    };
  }

  function renderShieldLatest(event) {
    if (!event) {
      shieldLatest.dataset.reportState = "empty";
      shieldLatestBadge.hidden = true;
      shieldLatestBadge.textContent = "";
      shieldLatestSuppressed.hidden = true;
      shieldLatestSuppressed.textContent = "";
      shieldLatestEmpty.hidden = false;
      shieldLatestDetails.hidden = true;
      return;
    }
    shieldLatest.dataset.reportState = "blocked";
    shieldLatestBadge.textContent = `Blocked · HTTP ${event.status}`;
    shieldLatestBadge.hidden = false;
    if (event.suppressedCount > 0) {
      shieldLatestSuppressed.textContent = `+${event.suppressedCount} grouped in window`;
      shieldLatestSuppressed.hidden = false;
    } else {
      shieldLatestSuppressed.hidden = true;
      shieldLatestSuppressed.textContent = "";
    }
    shieldLatestEmpty.hidden = true;
    shieldLatestDetails.hidden = false;
    setTimeElement(shieldLatestOccurred, event.occurredAt, "—");
    shieldLatestEndpoint.textContent = event.endpoint;
    shieldLatestReason.textContent = event.label;
    shieldLatestMemory.textContent = shieldMemoryLabels.get(event.memory) || "Waiting for memory cooldown";
  }

  function renderShieldStatus(data) {
    lastShieldStatus = data;
    shieldPanel.dataset.shieldState = data.activeAlert ? "alert" : "monitoring";
    shieldState.textContent = data.activeAlert ? "Alert active" : "Monitoring";
    shieldMeta.textContent = `Total blocked: ${data.totalBlocked} · Checked: ${clock.format(data.updatedAt)}`;
    shieldPollNote.textContent = "";
    shieldPollNote.hidden = true;
    for (const [reason, node] of shieldCountNodes.entries()) {
      if (!node) continue;
      const entry = Object.prototype.hasOwnProperty.call(data.byReason, reason) ? data.byReason[reason] : null;
      const count = entry && typeof entry.count === "number" && Number.isFinite(entry.count) ? entry.count : 0;
      node.textContent = String(count);
    }
    renderShieldLatest(data.latestEvent);
  }

  function renderShieldError() {
    if (lastShieldStatus) {
      shieldPanel.dataset.shieldState = "stale";
      shieldState.textContent = "Stale";
      shieldPollNote.textContent = `Shield refresh failed; showing last update from ${clock.format(lastShieldStatus.updatedAt)}. Retrying every second.`;
    } else {
      shieldPanel.dataset.shieldState = "error";
      shieldState.textContent = "Status unavailable";
      shieldMeta.textContent = "Total blocked: — · Checked: —";
      shieldPollNote.textContent = "Could not refresh Shield status. Retrying every second.";
      renderShieldLatest(null);
    }
    shieldPollNote.hidden = false;
  }

  async function pollShield() {
    if (!shieldPanel || shieldInFlight) return;
    shieldInFlight = true;
    const options = { cache: "no-store" };
    let timer = null;
    if (typeof AbortSignal?.timeout === "function") {
      options.signal = AbortSignal.timeout(3500);
    } else if (typeof AbortController === "function") {
      const controller = new AbortController();
      options.signal = controller.signal;
      timer = window.setTimeout(() => controller.abort(), 3500);
    }
    try {
      const response = await fetch("/api/live/shield", options);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const parsed = parseShieldStatus(await response.json());
      if (!parsed) throw new Error("Invalid Shield status payload");
      renderShieldStatus(parsed);
    } catch {
      renderShieldError();
    } finally {
      if (timer !== null) window.clearTimeout(timer);
      shieldInFlight = false;
    }
  }

  if (shieldPanel) {
    pollShield();
    window.setInterval(pollShield, 1000);
  }

  if (!window.EventSource) {
    status.textContent = "Live monitoring is unavailable in this browser.";
    return;
  }
  const stream = new EventSource("/api/live/events?history=1");
  stream.addEventListener("open", () => {
    connected = true;
    consolePanel.dataset.connection = "online";
    status.textContent = "Listening for Guardian sync failures, controlled drills, lab checks, and checkout demos";
    test.disabled = triggering;
  });
  stream.addEventListener("history", restoreHistory);
  stream.addEventListener("fault", render);
  stream.addEventListener("error", () => {
    connected = false;
    consolePanel.dataset.connection = "offline";
    status.textContent = "Connection dropped. Reconnecting…";
    test.disabled = true;
  });

  test.addEventListener("click", async () => {
    triggering = true;
    test.disabled = true;
    setNotice("");
    try {
      const response = await fetch("/api/demo/checkout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
        signal: AbortSignal.timeout(5000),
      });
      if (response.status !== 503) setNotice("The checkout test did not return the expected error.");
    } catch {
      setNotice("Could not reach the checkout simulator.");
    } finally {
      triggering = false;
      test.disabled = !connected;
    }
  });
})();
