"use strict";

(() => {
  const intro = document.getElementById("jarvis-intro");
  const ball = document.getElementById("jarvis-ball");
  const dashboard = document.getElementById("incident-dashboard");
  const voice = document.getElementById("jarvis-opening-voice");
  const boot = document.getElementById("nms-boot");
  const arrival = document.getElementById("nms-arrival");
  if (!intro || !ball || !dashboard || !boot || !arrival) return;

  const AudioContext = window.AudioContext || window.webkitAudioContext;
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let context;
  let analyser;
  let samples;
  let frame = 0;
  let lastSample = 0;
  let greetingStopped = false;

  function prepareAnalyser() {
    if (!AudioContext || context || !voice || voice.ended || voice.error) return;
    try {
      context = new AudioContext();
      const source = context.createMediaElementSource(voice);
      analyser = context.createAnalyser();
      analyser.fftSize = 256;
      samples = new Uint8Array(analyser.fftSize);
      source.connect(analyser);
      analyser.connect(context.destination);
    } catch {
      closeAnalyser();
    }
  }

  function sampleVoice(now) {
    if (now - lastSample >= 33) {
      lastSample = now;
      analyser.getByteTimeDomainData(samples);
      let energy = 0;
      for (const sample of samples) {
        const centered = (sample - 128) / 128;
        energy += centered * centered;
      }
      const level = Math.min(1, Math.sqrt(energy / samples.length) * 4);
      intro.style.setProperty("--jarvis-voice", level.toFixed(3));
    }
    frame = requestAnimationFrame(sampleVoice);
  }

  function stopSampling() {
    cancelAnimationFrame(frame);
    frame = 0;
    intro.style.setProperty("--jarvis-voice", "0");
  }

  function closeAnalyser() {
    stopSampling();
    context?.close().catch(() => {});
    context = undefined;
    analyser = undefined;
  }

  function startVoice(fromGesture) {
    if (greetingStopped || !voice || voice.ended || voice.error) return;
    if (fromGesture) prepareAnalyser();
    context?.resume().catch(() => {});
    // Retry blocked autoplay from the orb's activation gesture.
    voice.play().catch(() => {});
  }

  if (voice) {
    voice.addEventListener("playing", () => {
      if (greetingStopped || voice.paused) return;
      prepareAnalyser();
      context?.resume().catch(() => {});
      if (analyser && !frame && !intro.hasAttribute("hidden")) frame = requestAnimationFrame(sampleVoice);
    });
    voice.addEventListener("pause", stopSampling);
    voice.addEventListener("ended", closeAnalyser);
    voice.addEventListener("error", closeAnalyser);
  }

  function activateIntro() {
    intro.dispatchEvent(new Event("nms:leaving"));
    startVoice(true);
    const { left, top, width, height } = ball.getBoundingClientRect();
    const overlay = intro.getBoundingClientRect();
    intro.style.setProperty("--nms-entry-point", `${left - overlay.left + width / 2}px ${top - overlay.top + height / 2}px`);
    dashboard.hidden = false;
    intro.dataset.phase = "revealing";

    function finishReveal() {
      clearTimeout(fallback);
      intro.removeEventListener("animationend", onAnimationEnd);
      intro.hidden = true;
      dashboard.inert = false;
      stopSampling();
      const heading = document.getElementById("page-title");
      if (heading) {
        heading.tabIndex = -1;
        heading.focus();
      }
    }

    function onAnimationEnd(event) {
      if (event.target === intro && event.animationName === "jarvis-overlay-reveal") finishReveal();
    }

    const fallback = setTimeout(finishReveal, 1200);
    if (reducedMotion.matches) {
      finishReveal();
    } else {
      intro.addEventListener("animationend", onAnimationEnd);
    }
  }

  ball.addEventListener("click", activateIntro, { once: true });
  intro.addEventListener("nms:conversation", () => {
    greetingStopped = true;
    voice?.pause();
    closeAnalyser();
  }, { once: true });

  function finishBoot() {
    clearTimeout(bootFallback);
    boot.removeEventListener("animationend", onBootEnd);
    boot.hidden = true;
    intro.dataset.boot = "ready";
    arrival.inert = false;
    if (voice?.readyState >= 2) {
      startVoice(false);
    } else {
      voice?.addEventListener("canplay", () => startVoice(false), { once: true });
    }
  }

  function onBootEnd(event) {
    if (event.target === boot && event.animationName === "nms-boot-exit") finishBoot();
  }

  const bootFallback = setTimeout(finishBoot, 1750);
  if (reducedMotion.matches) {
    finishBoot();
  } else {
    boot.addEventListener("animationend", onBootEnd);
  }
})();
