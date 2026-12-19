"use strict";

(() => {
  const intro = document.getElementById("ultron-intro");
  const form = document.getElementById("nms-chat");
  const question = document.getElementById("nms-question");
  const askButton = document.getElementById("nms-ask");
  const talk = document.getElementById("nms-talk");
  const speak = document.getElementById("nms-speak");
  const status = document.getElementById("nms-chat-state");
  const reply = document.getElementById("nms-reply");
  const recognition = window.ultronIO.recognition();
  const readyLabel = recognition ? "Ready" : "Microphone unavailable. Type your question.";
  let phase = "ready";
  let topic = null;
  let previous = null;
  let weather = null;
  let transcript = "";
  let currentRequest;
  let currentSpeech;
  let closed = false;

  function setState(next, label = readyLabel) {
    phase = next;
    intro.dataset.coreState = next;
    status.textContent = label;
    const listening = next === "listening";
    const busy = listening || next === "starting" || next === "thinking";
    talk.textContent = listening ? "Stop listening" : "Talk to Ultron";
    talk.setAttribute("aria-pressed", String(listening));
    talk.disabled = closed || next === "starting" || next === "thinking";
    question.readOnly = busy;
    question.disabled = closed;
    askButton.disabled = closed;
    askButton.setAttribute("aria-disabled", String(busy || closed));
  }

  function showReply(text) {
    reply.hidden = !text;
    reply.textContent = text;
  }

  function stopSpeech() {
    if (!currentSpeech) return;
    currentSpeech = undefined;
    speechSynthesis.cancel();
  }

  function answer(text) {
    showReply(text);
    setState("ready");
    if (!speak.checked || !window.speechSynthesis || !window.SpeechSynthesisUtterance) return;
    const utterance = window.ultronIO.utterance(text);
    currentSpeech = utterance;
    utterance.onstart = () => {
      if (currentSpeech !== utterance || closed) return;
      setState("speaking", "Speaking");
      intro.dispatchEvent(new Event("nms:speech-beat"));
    };
    utterance.onboundary = (event) => {
      if (currentSpeech !== utterance || closed || phase !== "speaking") return;
      if (event.name && event.name !== "word") return;
      const accent = .62 + .04 * Math.min(event.charLength || 4, 9);
      intro.dispatchEvent(new CustomEvent("nms:speech-beat", { detail: accent }));
    };
    utterance.onend = utterance.onerror = () => {
      if (currentSpeech !== utterance || closed) return;
      currentSpeech = undefined;
      setState("ready");
    };
    speechSynthesis.speak(utterance);
  }

  async function ask(text) {
    const message = text.trim();
    if (closed || (phase !== "ready" && phase !== "speaking") || !message) return;
    if (message.length > 500) {
      showReply("Keep your question to 500 characters.");
      return;
    }
    intro.dispatchEvent(new Event("nms:conversation"));
    stopSpeech();
    question.value = "";
    const basic = window.orbIntent(message, previous);
    weather = basic.mode === "general" && !basic.reply ? window.orbWeather.parse(message, weather) : null;
    document.getElementById("weather-credit").hidden = !weather;
    const intent = weather ? { mode: "weather", ...weather } : basic;
    previous = intent.mode;
    if (intent.mode === "open") {
      document.getElementById("ultron-ball").click();
      return;
    }
    if (intent.reply) {
      answer(intent.reply);
      return;
    }

    currentRequest = new AbortController();
    showReply("");
    setState("thinking", "Asking local OpenJarvis…");
    try {
      if (weather) {
        setState("thinking", "Checking Open-Meteo…");
        const report = await window.orbWeather.lookup(weather, currentRequest.signal);
        if (!closed) answer(report);
        return;
      }
      const incident = intent.mode === "incident";
      const payload = incident ? { message, topic, engine: "openjarvis" }
        : { message, surface: "orb", localTime: new Date().toString() };
      const result = await window.ultronIO.ask(incident ? "/api/assistant/chat" : "/api/assistant/local", payload,
        { signal: currentRequest.signal, timeout: 110000 });
      if (closed) return;
      topic = result.topic || null;
      answer(result.notice ? result.notice + " " + result.reply : result.reply);
    } catch (error) {
      if (closed) return;
      if (weather) {
        answer("I couldn't reach the weather service. Please try again shortly.");
        return;
      }
      showReply(error.name === "TimeoutError" ? "The reply took too long. Try again." : error.message);
      setState("ready");
    } finally {
      currentRequest = undefined;
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    ask(question.value);
  });

  if (recognition) {
    talk.hidden = false;
    recognition.onstart = () => {
      if (!closed) setState("listening", "Listening…");
    };
    recognition.onresult = (event) => {
      if (closed) return;
      transcript = event.results[event.resultIndex][0].transcript.trim();
    };
    recognition.onerror = () => {
      if (closed) return;
      transcript = "";
      showReply("The microphone is unavailable. You can type your question.");
      setState("ready");
    };
    recognition.onend = () => {
      if (closed) return;
      const captured = transcript;
      transcript = "";
      setState("ready");
      if (captured) ask(captured);
    };
    talk.addEventListener("click", () => {
      if (closed) return;
      if (phase === "listening") {
        recognition.stop();
        return;
      }
      intro.dispatchEvent(new Event("nms:conversation"));
      stopSpeech();
      showReply("");
      transcript = "";
      setState("starting", "Starting microphone…");
      try {
        recognition.start();
      } catch {
        showReply("The microphone could not start. You can type your question.");
        setState("ready");
      }
    });
  }

  document.getElementById("nms-speak-option").hidden = !(window.speechSynthesis && window.SpeechSynthesisUtterance);
  speak.addEventListener("change", () => {
    if (speak.checked || !currentSpeech) return;
    stopSpeech();
    setState("ready");
  });
  document.addEventListener("incidentcopilot:fault", () => { topic = null; });
  intro.addEventListener("nms:leaving", () => {
    closed = true;
    currentRequest?.abort();
    if (phase === "starting" || phase === "listening") recognition?.abort();
    stopSpeech();
    setState("ready");
  }, { once: true });
  setState("ready");
})();
