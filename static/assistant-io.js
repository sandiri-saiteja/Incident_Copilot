"use strict";

window.jarvisIO = {
  async ask(path, payload, { signal, timeout = 10000 } = {}) {
    const deadline = AbortSignal.timeout(timeout);
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: signal ? AbortSignal.any([signal, deadline]) : deadline,
    });
    const result = await response.json().catch(() => null);
    if (!response.ok || typeof result?.reply !== "string" || !result.reply.trim()) {
      throw new Error(result?.error || "Jarvis could not answer. Try again.");
    }
    return result;
  },

  recognition() {
    try {
      const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!Recognition) return null;
      const recognition = new Recognition();
      recognition.lang = "en-US";
      return recognition;
    } catch {
      return null;
    }
  },

  utterance(text) {
    const utterance = new SpeechSynthesisUtterance(text);
    const voice = speechSynthesis.getVoices().find((item) => /^en/i.test(item.lang) && /david|guy|mark/i.test(item.name));
    if (voice) utterance.voice = voice;
    utterance.lang = voice?.lang || "en-US";
    utterance.pitch = 0.86;
    utterance.rate = 0.98;
    return utterance;
  },
};
