"use strict";

const byId = (id) => document.getElementById(id);
const scenarioSelect = byId("scenarios");
const briefButtons = [...document.querySelectorAll("[data-brief]")];
const question = byId("question");
const memoryToggle = byId("use-memory");
const replayButton = byId("replay");
const restoreButton = byId("restore");
const confirmButton = byId("confirm");
const listenButton = byId("listen");
const voiceButton = byId("voice");
const askButton = byId("ask");
const labels = { next_check: "Next check", challenge: "Challenge", handoff: "Handoff" };
const memoryLabels = { local: "Local demo memory", hindsight: "Hindsight" };
const memoryStatusLabels = {
  disabled: "Disabled",
  empty: "Empty",
  unavailable: "Unavailable",
  recalled: "Recalled",
  ready: "Ready",
  error: "Save error",
  failed: "Save failed",
};
const displayTime = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit", minute: "2-digit", timeZone: "UTC",
});

let catalogue = [];
let incident = null;
let busy = false;
let activeBriefKind = "next_check";
let currentBrief = "";
let microphone = null;
let recording = false;
let retryCatalogue = false;

function label(value) {
  if (typeof value !== "string" || !value) return "—";
  return value[0].toUpperCase() + value.slice(1).replaceAll("_", " ");
}

async function api(path, payload) {
  const request = { signal: AbortSignal.timeout(payload?.explain ? 105000 : 10000) };
  if (payload !== undefined) {
    request.method = "POST";
    request.headers = { "Content-Type": "application/json" };
    request.body = JSON.stringify(payload);
  }
  let response;
  try {
    response = await fetch(path, request);
  } catch (error) {
    if (error.name === "TimeoutError") throw new Error("The demo request timed out. Try again.");
    throw new Error("Could not connect to the demo server.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.error || `Request failed (${response.status}).`);
  if (!body || typeof body !== "object") throw new Error("The demo server returned an unexpected response.");
  return body;
}

function note(message, tone = "") {
  const notice = byId("notice");
  notice.textContent = message;
  notice.dataset.tone = tone;
  notice.hidden = !message;
}

function controls() {
  const ready = Boolean(incident);
  const state = incident?.state || {};
  scenarioSelect.disabled = busy || !catalogue.length;
  memoryToggle.disabled = busy || !catalogue.length;
  replayButton.disabled = busy || (!catalogue.length && !retryCatalogue);
  restoreButton.disabled = busy || !state.can_restore;
  confirmButton.disabled = busy || !ready || state.confirmed || state.can_restore;
  listenButton.disabled = !currentBrief || !("speechSynthesis" in window);
  voiceButton.disabled = busy || !ready;
  askButton.disabled = busy || !ready;
  question.disabled = busy || !ready;
  briefButtons.forEach((button) => { button.disabled = busy || !ready; });
}

async function perform(action, pendingMessage) {
  if (busy) return;
  busy = true;
  note(pendingMessage);
  controls();
  try {
    const result = await action();
    note(result || "");
  } catch (error) {
    note(error.message, "error");
  } finally {
    busy = false;
    controls();
  }
}

function metric(id, value, plain = false) {
  const element = byId(id);
  element.textContent = plain ? (value || "—") : label(value);
  element.dataset.tone = value || "";
}

function renderTimeline(events) {
  const list = byId("timeline");
  const fragment = document.createDocumentFragment();
  for (const event of events) {
    const node = byId("timeline-event").content.cloneNode(true);
    node.querySelector("li").dataset.kind = event.kind || "";
    const time = node.querySelector("time");
    const date = new Date(event.time);
    time.textContent = Number.isNaN(date.getTime()) ? (event.time || "—") : displayTime.format(date);
    if (!Number.isNaN(date.getTime())) time.dateTime = date.toISOString();
    node.querySelector(".event-category").textContent = label(event.kind);
    node.querySelector("h3").textContent = event.title || "Event";
    node.querySelector("p").textContent = event.detail || "";
    node.querySelector(".event-source").textContent = event.source || "";
    fragment.append(node);
  }
  list.replaceChildren(fragment);
  byId("timeline-count").textContent = `${events.length} ${events.length === 1 ? "event" : "events"}`;
}

function renderMemory(memory = {}) {
  const results = Array.isArray(memory.results) ? memory.results : [];
  let tone = typeof memory.status === "string" && memory.status ? memory.status : "ready";
  if (tone === "ready") {
    tone = results.length ? "recalled" : "empty";
  }
  const status = byId("memory-status");
  status.textContent = memoryStatusLabels[tone] || label(tone);
  status.dataset.tone = tone;
  const backend = memoryLabels[memory.backend] || "Memory";
  const description = memory.message || "";
  byId("memory-message").textContent = description ? `${backend} · ${description}` : backend;
  const items = [];
  for (const result of results) {
    if (typeof result === "string") {
      if (!result.trim()) continue;
      const item = document.createElement("li");
      const lesson = document.createElement("p");
      lesson.className = "memory-lesson";
      lesson.textContent = result;
      item.append(lesson);
      items.push(item);
      continue;
    }
    if (!result || typeof result !== "object") continue;
    const lessonText = result.lesson || result.text || result.content || result.summary || "";
    const summaryText = result.summary && result.summary !== lessonText ? result.summary : "";
    const evidenceList = Array.isArray(result.evidence)
      ? result.evidence.filter((entry) => typeof entry === "string" && entry.trim())
      : [];
    if (!String(lessonText).trim() && !summaryText && !evidenceList.length) continue;

    const item = document.createElement("li");
    if (String(lessonText).trim()) {
      const lesson = document.createElement("p");
      lesson.className = "memory-lesson";
      lesson.textContent = String(lessonText);
      item.append(lesson);
    }
    if (summaryText) {
      const summary = document.createElement("p");
      summary.className = "memory-summary";
      summary.textContent = summaryText;
      item.append(summary);
    }
    const metaParts = [];
    if (result.incident_id) metaParts.push(`Incident ${result.incident_id}`);
    if (result.outcome) metaParts.push(label(result.outcome));
    if (result.created_at) {
      const created = new Date(result.created_at);
      if (!Number.isNaN(created.getTime())) metaParts.push(`${displayTime.format(created)} UTC`);
    }
    if (metaParts.length) {
      const meta = document.createElement("p");
      meta.className = "memory-meta";
      meta.textContent = metaParts.join(" · ");
      item.append(meta);
    }
    if (evidenceList.length) {
      const evidenceRow = document.createElement("div");
      evidenceRow.className = "memory-evidence";
      for (const code of evidenceList) {
        const tag = document.createElement("span");
        tag.className = "evidence-tag";
        tag.textContent = code;
        evidenceRow.append(tag);
      }
      item.append(evidenceRow);
    }
    items.push(item);
  }
  byId("memories").replaceChildren(...items);
}

function renderBrief(kind, text, source) {
  activeBriefKind = labels[kind] ? kind : "next_check";
  currentBrief = text || "";
  byId("brief-label").textContent = labels[activeBriefKind];
  byId("brief-text").textContent = currentBrief;
  byId("brief-source").textContent = source
    ? (source === "openjarvis" ? "Rules + OpenJarvis" : source === "groq" ? "Groq" : "Rules-based brief")
    : "";
  briefButtons.forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.brief === activeBriefKind));
  });
  controls();
}

function renderIncident(data, preserveBrief = false) {
  incident = data;
  document.dispatchEvent(new CustomEvent("incidentcopilot:incident", { detail: { id: data.id } }));
  const state = data.state || {};
  byId("incident-title").textContent = data.title || "Incident";
  metric("risk", data.risk);
  metric("session", state.session);
  metric("config", state.config, true);
  renderTimeline(Array.isArray(data.timeline) ? data.timeline : []);
  renderMemory(data.memory);
  byId("recovery-context").textContent = state.can_restore
    ? `Known-good configuration: ${state.known_good_config || "available"}`
    : state.confirmed
      ? "Outcome confirmed. See Incident memory for the save status."
      : "No configuration change is available to restore.";
  if (preserveBrief && currentBrief) {
    controls();
  } else {
    renderBrief("next_check", data.next_check || "Choose a brief to review the incident.");
  }
}

function scenarioSummary() {
  const choice = catalogue.find((entry) => entry.id === scenarioSelect.value);
  byId("scenario-summary").textContent = choice?.summary || "";
}

async function loadScenarios() {
  retryCatalogue = true;
  replayButton.firstChild.textContent = "Retry connection ";
  try {
    const data = await api("/api/scenarios");
    if (!Array.isArray(data.scenarios) || !data.scenarios.length) {
      throw new Error("The server has no replay scenarios.");
    }
    catalogue = data.scenarios;
    const options = catalogue.map((scenario) => new Option(scenario.title, scenario.id));
    scenarioSelect.replaceChildren(...options);
    byId("provider").textContent = memoryLabels[data.memory_backend] || "Demo server connected";
    replayButton.firstChild.textContent = "Run replay ";
    retryCatalogue = false;
    scenarioSummary();
  } catch (error) {
    byId("provider").textContent = "Demo server unavailable";
    throw error;
  }
}

function replay() {
  if (!catalogue.length) return perform(loadScenarios, "Connecting to the demo server…");
  return perform(async () => {
    const useMemory = memoryToggle.checked;
    const data = await api("/api/run", {
      scenario_id: scenarioSelect.value, use_memory: useMemory,
    });
    activeBriefKind = "next_check";
    if (!useMemory && data.memory && !data.memory.results?.length && data.memory.status !== "unavailable") {
      data.memory = {
        ...data.memory,
        status: "disabled",
        message: data.memory.status === "disabled" && data.memory.message
          ? data.memory.message
          : "Recall disabled for this replay",
      };
    }
    renderIncident(data);
    try {
      const brief = await api(incidentPath("brief"), { kind: "next_check" });
      if (typeof brief.text === "string" && brief.text.trim()) {
        renderBrief("next_check", brief.text, brief.source);
      }
    } catch {
      // Keep the scenario fallback brief if /brief fails on initial replay.
    }
    return "Replay ready.";
  }, "Running scenario…");
}

function incidentPath(action) {
  return `/api/incidents/${encodeURIComponent(incident.id)}/${action}`;
}

function applyAction(action) {
  if (!incident) return;
  const copy = {
    restore: { pending: "Restoring the simulated configuration…", complete: "Configuration restored." },
    confirm: { pending: "Saving the verified outcome…", complete: "Outcome confirmed." },
  }[action];
  const selectedKind = activeBriefKind;
  return perform(async () => {
    const updated = await api(incidentPath(action), {});
    renderIncident(updated, true);
    try {
      const brief = await api(incidentPath("brief"), { kind: selectedKind });
      if (typeof brief.text === "string" && brief.text.trim()) {
        renderBrief(selectedKind, brief.text, brief.source);
      }
    } catch {
      // Retain the currently displayed brief if refreshing it fails.
    }
    return copy.complete;
  }, copy.pending);
}

let briefVersion = 0;
async function requestBrief(kind) {
  if (!incident || busy) return;
  const current = incident;
  const version = ++briefVersion;
  const label = byId("brief-source");
  label.textContent = "OpenJarvis is preparing a brief...";
  try {
    const brief = await api(incidentPath("brief"), { kind, explain: true });
    if (current !== incident || version !== briefVersion) return;
    renderBrief(kind, brief.text, brief.source);
    if (brief.notice) label.textContent = "Rules / " + brief.notice;
  } catch (error) {
    if (current === incident && version === briefVersion) label.textContent = error.message;
  }
}

function submitCommand(text) {
  if (!text.trim() || !incident) return;
  if (/challenge|alternative|wrong|rule out/i.test(text)) return requestBrief("challenge");
  if (/handoff|hand off|brief|next engineer/i.test(text)) return requestBrief("handoff");
  if (/check|changed|next|first|why/i.test(text)) return requestBrief("next_check");
  note("Ask for a next check, a challenge, or a handoff.", "error");
}

function configureVoice() {
  microphone = window.jarvisIO.recognition();
  if (!microphone) return;
  microphone.onstart = () => {
    recording = true;
    voiceButton.textContent = "Stop";
    voiceButton.setAttribute("aria-label", "Stop recording");
    note("Listening for a brief command…");
  };
  microphone.onend = () => {
    recording = false;
    voiceButton.textContent = "Mic";
    voiceButton.setAttribute("aria-label", "Use microphone");
    if (byId("notice").textContent === "Listening for a brief command…") note("");
  };
  microphone.onerror = () => note("Voice input is unavailable. Use text or a brief button.", "error");
  microphone.onresult = (event) => {
    question.value = event.results[0][0].transcript;
    submitCommand(question.value);
  };
  voiceButton.hidden = false;
}

scenarioSelect.addEventListener("change", scenarioSummary);
replayButton.addEventListener("click", replay);
restoreButton.addEventListener("click", () => applyAction("restore"));
confirmButton.addEventListener("click", () => applyAction("confirm"));
briefButtons.forEach((button) => button.addEventListener("click", () => requestBrief(button.dataset.brief)));
byId("prompt").addEventListener("submit", (event) => {
  event.preventDefault();
  submitCommand(question.value);
});
voiceButton.addEventListener("click", () => {
  try {
    if (recording) microphone.stop();
    else microphone.start();
  } catch {
    note("Voice input is unavailable. Use text or a brief button.", "error");
  }
});
listenButton.addEventListener("click", () => {
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(new SpeechSynthesisUtterance(currentBrief));
});
configureVoice();
perform(loadScenarios, "Connecting to the demo server…");
