"use strict";

(() => {
  const opening = document.querySelector(".orb-opening");
  const control = opening?.querySelector(".jarvis-orb");
  const canvas = control?.querySelector("canvas");
  const pen = canvas?.getContext("2d");
  if (!pen) return;

  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const turn = Math.PI * 2;
  const conversationLight = { listening: .22, thinking: .38 };
  let seed = 18277;
  const noise = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };

  function hoop(radius, pitch, roll, start, sweep, count, offset = 0) {
    return Array.from({ length: count }, (_, i) => {
      const t = start + sweep * i / (count - 1);
      const x = radius * Math.cos(t);
      const y = radius * Math.sin(t) * Math.cos(pitch) + offset;
      return [x * Math.cos(roll) - y * Math.sin(roll),
        x * Math.sin(roll) + y * Math.cos(roll), radius * Math.sin(t) * Math.sin(pitch)];
    });
  }

  const arcs = [
    hoop(1.05, .72, -.58, -.4, 5.74, 126),
    hoop(1.03, .75, -.51, .17, 4.98, 118),
    hoop(.98, 1.15, .61, .4, 5.36, 120),
    hoop(.97, 1.2, .69, -1.7, 4.94, 102),
    hoop(1.02, .93, 1.94, -.2, 5.98, 118),
    hoop(.96, .9, 1.92, -2.3, 4.79, 87),
    hoop(.83, 1.07, .25, 0, 5.88, 102, -.27),
    hoop(.78, 1.04, .33, .28, 5.65, 108, .31),
    hoop(.66, .84, -.67, .7, 5.36, 100),
    hoop(.53, .59, .51, -.7, 5.1, 88),
    hoop(.36, .54, -.4, 0, 5.92, 78),
    hoop(.29, .66, .37, .74, 5.4, 70),
    hoop(.19, .67, .49, 0, turn, 70),
    hoop(.13, .53, -.17, 0, turn, 64),
  ];

  const dots = Array.from({ length: 1050 }, (_, i) => {
    const path = arcs[i % arcs.length];
    const point = path[Math.floor(noise() * path.length)];
    const spread = i % 4 === 0 ? .17 : .052;
    return {
      point: point.map((axis) => axis + (noise() - .5) * spread),
      size: .64 + noise() ** 3 * 2.05,
      light: noise(),
    };
  });
  const lattice = Array.from({ length: 128 }, (_, i) => {
    const pole = 1 - 2 * (i + .5) / 128;
    const a = i * 2.39996323;
    const r = .91 + noise() * .11;
    return [r * Math.sqrt(1 - pole * pole) * Math.cos(a), pole * r,
      r * Math.sqrt(1 - pole * pole) * Math.sin(a)];
  });
  const links = lattice.flatMap((a, i) => lattice.slice(i + 1).filter((b) => {
    const span = Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
    return span < .31 && span > .16;
  }).map((b) => [a, b]));

  let width = 0;
  let center = 0;
  let size = 0;
  let frame = 0;
  let last = 0;
  let angle = .34;
  let tiltX = 0;
  let tiltY = 0;
  let targetX = 0;
  let targetY = 0;
  let speechStart = null;
  let wordBeat = null;

  function speechPulse(now) {
    if (opening.dataset.coreState !== "speaking") {
      if (speechStart !== null) opening.style.removeProperty("--nms-speech-pulse");
      speechStart = wordBeat = null;
      return 0;
    }

    const elapsed = Math.max(0, now - (speechStart ?? now));
    // Some system voices report speech start and end but omit word boundaries.
    const age = wordBeat ? Math.max(0, now - wordBeat.time) : elapsed % 360;
    const accent = wordBeat?.accent ?? (.55 + .18 * Math.cos(elapsed / 260));
    const attack = Math.min(age / 55, 1);
    const release = Math.exp(-Math.max(age - 55, 0) / 110);
    const pulse = accent * attack * release;
    opening.style.setProperty("--nms-speech-pulse", pulse.toFixed(3));
    return pulse;
  }

  function draw(voice, pulse = 0, now = 0) {
    const yaw = angle + tiltX * .54;
    const pitch = -.21 + tiltY * .41;
    const cy = Math.cos(yaw), sy = Math.sin(yaw);
    const cp = Math.cos(pitch), sp = Math.sin(pitch);

    function project([x, y, z]) {
      const side = x * cy + z * sy;
      const depth = z * cy - x * sy;
      const front = y * sp + depth * cp;
      const expansion = pulse ? 1 + pulse * (.13 + .035 * Math.sin(y * 5 - now / 88)) : 1;
      const perspective = size * expansion / (1 - front * .16);
      return [center + side * perspective, center + (y * cp - depth * sp) * perspective, front];
    }

    function line(from, to) {
      pen.moveTo(from[0], from[1]);
      pen.lineTo(to[0], to[1]);
    }

    pen.clearRect(0, 0, width, width);
    pen.globalCompositeOperation = "lighter";
    pen.beginPath();
    for (const [from, to] of links) line(project(from), project(to));
    pen.lineWidth = .55;
    pen.strokeStyle = "rgba(240,112,24,.28)";
    pen.stroke();

    arcs.forEach((arc, index) => {
      const track = arc.map(project);
      for (const foreground of [false, true]) {
        pen.beginPath();
        for (let i = 1; i < track.length; i++) {
          if ((track[i][2] + track[i - 1][2] > .04) !== foreground) continue;
          if ((i + index * 7) % 23 > 19) continue;
          line(track[i - 1], track[i]);
        }
        pen.lineWidth = foreground ? (index <= 2 || index >= 12 ? 2 : 1.2) : .7;
        pen.strokeStyle = foreground
          ? `rgba(255,181,55,${.7 + .25 * voice})`
          : "rgba(234,125,32,.27)";
        pen.stroke();
      }
      const tracer = (Math.floor((angle * 90 + 17 * index) % track.length) + track.length) % track.length;
      const spot = track[tracer];
      if (spot[2] > -.45) {
        pen.beginPath();
        for (let i = Math.max(1, tracer - 4); i <= tracer; i++) line(track[i - 1], track[i]);
        pen.lineWidth = index >= 12 ? 3.8 : 2.6;
        pen.strokeStyle = "rgba(255,206,100,.87)";
        pen.stroke();
        pen.fillStyle = "rgba(255,230,156,.94)";
        pen.fillRect(spot[0] - 1.5, spot[1] - 1.5, 3, 3);
      }
    });

    for (const dot of dots) {
      const [x, y, depth] = project(dot.point);
      const alpha = (.34 + Math.max(0, depth) * .57) * (.5 + dot.light * .5);
      pen.fillStyle = `rgba(255,${dot.light > .75 ? 215 : 153},61,${alpha + voice * .1})`;
      const s = dot.size * (depth < 0 ? .66 : 1.15);
      pen.fillRect(x - s / 2, y - s / 2, s, s);
    }

    const core = pen.createRadialGradient(center, center, 0, center, center, size * .23);
    core.addColorStop(0, `rgba(255,208,105,${.58 + voice * .25})`);
    core.addColorStop(.25, "rgba(255,151,31,.23)");
    core.addColorStop(1, "rgba(255,99,18,0)");
    pen.fillStyle = core;
    pen.fillRect(center - size * .24, center - size * .24, size * .48, size * .48);
    pen.globalCompositeOperation = "source-over";
  }

  function animate(now) {
    frame = 0;
    if (opening.hidden || document.hidden || motion.matches) return;
    if (now - last >= 32) {
      angle = (angle + Math.min(now - (last || now), 62) * .00028) % turn;
      last = now;
      tiltX += (targetX - tiltX) * .14;
      tiltY += (targetY - tiltY) * .14;
      const voice = Number(opening.style.getPropertyValue("--jarvis-voice")) || 0;
      const activity = conversationLight[opening.dataset.coreState] || 0;
      const pulse = speechPulse(now);
      draw(Math.max(voice, pulse, activity * (.82 + .18 * Math.sin(now / 96))), pulse, now);
    }
    frame = requestAnimationFrame(animate);
  }

  function sync() {
    cancelAnimationFrame(frame);
    if (opening.hidden || document.hidden) return;
    if (motion.matches) {
      tiltX = tiltY = 0;
      opening.style.removeProperty("--nms-speech-pulse");
      draw(0);
    } else {
      last = 0;
      frame = requestAnimationFrame(animate);
    }
  }

  function steer(event) {
    if (motion.matches) return;
    const bounds = control.getBoundingClientRect();
    targetX = Math.max(-1, Math.min(1, 2 * (event.clientX - bounds.left) / bounds.width - 1));
    targetY = Math.max(-1, Math.min(1, 2 * (event.clientY - bounds.top) / bounds.height - 1));
    opening.style.setProperty("--orb-x", targetX);
    opening.style.setProperty("--orb-y", targetY);
  }

  function centerPointer() {
    targetX = targetY = 0;
    opening.style.setProperty("--orb-x", "0");
    opening.style.setProperty("--orb-y", "0");
  }

  control.addEventListener("pointermove", steer);
  control.addEventListener("pointerdown", steer);
  control.addEventListener("pointerleave", centerPointer);
  control.addEventListener("pointercancel", centerPointer);
  opening.addEventListener("nms:speech-beat", (event) => {
    const time = performance.now();
    if (event.detail === undefined) {
      speechStart = time;
      wordBeat = null;
    } else {
      wordBeat = { time, accent: event.detail };
    }
  });
  opening.addEventListener("nms:leaving", () => {
    opening.style.removeProperty("--nms-speech-pulse");
  }, { once: true });
  document.addEventListener("visibilitychange", sync);
  motion.addEventListener("change", sync);

  const resize = new ResizeObserver(([entry]) => {
    if (opening.hidden) return;
    width = entry.contentRect.width;
    center = width / 2;
    size = width * .374;
    const scale = Math.min(devicePixelRatio || 1, 1.75);
    canvas.width = canvas.height = Math.round(width * scale);
    pen.setTransform(scale, 0, 0, scale, 0, 0);
    sync();
  });
  resize.observe(canvas);

  const close = new MutationObserver(() => {
    if (!opening.hidden) return;
    sync();
    resize.disconnect();
    close.disconnect();
    document.removeEventListener("visibilitychange", sync);
    motion.removeEventListener("change", sync);
  });
  close.observe(opening, { attributeFilter: ["hidden"] });
})();
