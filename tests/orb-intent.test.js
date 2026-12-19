"use strict";
const assert = require("node:assert/strict");
global.window = {};
require("../static/orb-intent.js");
const now = new Date("2026-07-10T18:45:00Z");
const ask = (q, previous) => window.orbIntent(q, previous, now);
for (const q of ["what is the time", "what time is it now?", "What day is it today?",
                 "What's today's date?", "Can you tell me what time it is?"]) {
  assert.equal(ask(q).mode, "clock", q);
}
assert.match(ask("Jarvis, what time is it in London?").reply, /7:45/);
assert.match(ask("And in Hyderabad?", "clock").reply, /12:15/);
assert.match(ask("What is the date in India?").reply, /July 11/);
assert.equal(ask("What time did it happen?").mode, "incident");
assert.equal(ask("What happened?").mode, "incident");
assert.equal(ask("Why?", "incident").mode, "incident");
assert.equal(ask("How are you?", "incident").mode, "general");
assert.equal(ask("What is the capital of Japan?").mode, "general");
assert.equal(ask("Open the dashboard").mode, "open");
