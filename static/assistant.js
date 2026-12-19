"use strict";

(() => {
  const byId = (id) => document.getElementById(id);
  const panel = document.querySelector(".assistant-console");
  const log = byId("assistant-log");
  const input = byId("assistant-question");
  const sendButton = byId("assistant-send");
  const mic = byId("assistant-mic");
  const speakReplies = byId("assistant-speak");
  const mode = byId("assistant-mode");
  const modeStatus = byId("assistant-mode-status");
  const portrait = byId("jarvis-portrait");
  const suggestions = [...document.querySelectorAll("[data-assistant-question]")];
  const labels = {
    ready: "Ready", listening: "Listening", thinking: "Checking evidence",
    speaking: "Speaking", alert: "Live alert received", local: "Thinking locally",
  };
  let activeIncident = null;
  let preferLive = false;
  let topic = null;
  let pending = false;
  let listening = false;
  let speechRun = 0;
  const reset = byId("assistant-reset");

  function state(name) {
    panel.dataset.state = name;
    byId("assistant-state-label").textContent = labels[name];
  }

  function note(message) {
    byId("assistant-notice").textContent = message;
  }

  function controls() {
    sendButton.disabled = pending || listening;
    mic.disabled = pending;
    mode.disabled = pending || listening;
    reset.disabled = pending || listening;
    suggestions.forEach((button) => { button.disabled = pending || listening; });
  }

  function message(who, text, mine = false) {
    const item = document.createElement("div");
    item.className = "assistant-message";
    item.dataset.mine = String(mine);
    const speaker = document.createElement("span");
    speaker.className = "assistant-message-who";
    speaker.textContent = who;
    const body = document.createElement("p");
    body.textContent = text;
    item.append(speaker, body);
    log.append(item);
    if (log.childElementCount > 30) log.firstElementChild.remove();
    log.scrollTop = log.scrollHeight;
  }

  function speak(text) {
    if (!speakReplies.checked || !window.speechSynthesis || !window.SpeechSynthesisUtterance) return;
    const run = ++speechRun;
    const systemVoice = window.speechSynthesis;
    const utterance = window.jarvisIO.utterance(text);
    utterance.onstart = () => {
      if (run === speechRun && !pending && !listening) state("speaking");
    };
    utterance.onend = () => {
      if (run === speechRun && panel.dataset.state === "speaking") state("ready");
    };
    utterance.onerror = (event) => {
      if (run !== speechRun || event.error === "canceled" || event.error === "interrupted") return;
      note("Speech playback is unavailable. You can read the reply above.");
      if (panel.dataset.state === "speaking") state("ready");
    };
    systemVoice.cancel();
    systemVoice.speak(utterance);
  }

  async function ask(text) {
    const question = text.trim();
    if (!question || pending || listening) return;
    if (question.length > 500) {
      note("Keep your question under 501 characters.");
      return;
    }
    pending = true;
    const local = mode.value === "local";
    controls();
    state(mode.value !== "incident" ? "local" : "thinking");
    note("");
    message("You", question, true);
    input.value = "";
    let reply = "";
    try {
      const asksAboutReplay = /\b(replay|memory|hindsight|lesson|handoff)\b/i.test(question);
      const incidentId = preferLive && !asksAboutReplay ? null : activeIncident;
      const payload = local ? { message: question }
        : { message: question, incident_id: incidentId, topic,
            engine: mode.value === "jarvis" ? "openjarvis" : "rules" };
      const result = await window.jarvisIO.ask(local ? "/api/assistant/local" : "/api/assistant/chat",
        payload, { timeout: mode.value === "incident" ? 15000 : 110000 });
      reply = result.reply;
      if (!local) topic = result.topic || null;
      message(result.source === "openjarvis" ? "OpenJarvis" : "Jarvis / Evidence", reply);
      if (result.notice) note(result.notice + " Showing incident evidence.");
    } catch (error) {
      note(error.name === "TimeoutError" ? "The reply took too long. Try again." : error.message);
    } finally {
      pending = false;
      controls();
      state("ready");
    }
    if (reply) speak(reply);
  }

  function configureMicrophone() {
    const recognition = window.jarvisIO.recognition();
    if (!recognition) {
      note("Microphone input is unavailable in this browser. Type your question.");
      return;
    }
    mic.hidden = false;
    recognition.onstart = () => {
      listening = true;
      controls();
      state("listening");
      mic.textContent = "Stop";
      mic.setAttribute("aria-pressed", "true");
    };
    let transcript = "";
    recognition.onresult = (event) => {
      transcript = event.results[event.resultIndex][0].transcript.trim();
      input.value = transcript;
    };
    recognition.onerror = () => {
      transcript = "";
      note("Microphone input is unavailable. Type your question.");
    };
    recognition.onend = () => {
      listening = false;
      controls();
      state("ready");
      mic.textContent = "Talk";
      mic.setAttribute("aria-pressed", "false");
      if (transcript) ask(transcript);
    };
    mic.addEventListener("click", () => {
      try {
        if (listening) recognition.stop();
        else {
          transcript = "";
          note("");
          window.speechSynthesis?.cancel();
          recognition.start();
        }
      } catch {
        note("Could not start the microphone. Type your question.");
      }
    });
  }

  portrait.addEventListener("error", () => { portrait.hidden = true; });
  if (portrait.complete && !portrait.naturalWidth) portrait.hidden = true;
  if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) {
    speakReplies.checked = false;
    speakReplies.disabled = true;
  }
  speakReplies.addEventListener("change", () => {
    if (!speakReplies.checked) {
      speechRun++;
      window.speechSynthesis?.cancel();
      if (panel.dataset.state === "speaking") state("ready");
    }
  });
  byId("assistant-form").addEventListener("submit", (event) => {
    event.preventDefault();
    ask(input.value);
  });
  async function connection() {
    try {
      const response = await fetch("/api/assistant/status", {
        signal: AbortSignal.timeout(14000), cache: "no-store",
      });
      const result = await response.json();
      modeStatus.textContent = result.online
        ? "Local / " + result.model + " / Read only"
        : result.error + " Incident evidence remains available.";
    } catch {
      modeStatus.textContent = "Connection unavailable. Retrying...";
    }
    setTimeout(connection, 15000);
  }
  connection();
  reset.addEventListener("click", async () => {
    pending = true;
    controls();
    try {
      const response = await fetch("/api/assistant/reset", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: "{}", signal: AbortSignal.timeout(5000),
      });
      if (!response.ok) throw new Error();
      log.replaceChildren();
      topic = null;
      note("New chat started.");
    } catch {
      note("Could not reset history. Try again.");
    } finally {
      pending = false;
      controls();
    }
  });
  mode.addEventListener("change", () => {
    const local = mode.value === "local";
    modeStatus.hidden = mode.value === "incident";
    document.querySelector(".assistant-suggestions").hidden = local;
    input.placeholder = local ? "Ask without incident context..." : "Ask Jarvis something...";
    note("");
  });
  suggestions.forEach((button) => button.addEventListener("click", () => ask(button.dataset.assistantQuestion)));
  document.addEventListener("incidentcopilot:incident", (event) => {
    if (event.detail.id !== activeIncident) {
      topic = null;
      preferLive = false;
    }
    activeIncident = event.detail.id;
  });
  document.addEventListener("incidentcopilot:fault", () => {
    topic = null;
    preferLive = true;
    if (!pending && !listening) state("alert");
  });
  configureMicrophone();
})();
