"use strict";

// Shared by the microphone and text form. Clock queries work even offline.
window.orbIntent = (() => {
  const zones = {
    india: "Asia/Kolkata", hyderabad: "Asia/Kolkata", delhi: "Asia/Kolkata",
    mumbai: "Asia/Kolkata", bengaluru: "Asia/Kolkata", bangalore: "Asia/Kolkata",
    london: "Europe/London", paris: "Europe/Paris", dubai: "Asia/Dubai",
    "new york": "America/New_York", "los angeles": "America/Los_Angeles",
    tokyo: "Asia/Tokyo", singapore: "Asia/Singapore", sydney: "Australia/Sydney",
    utc: "UTC", gmt: "UTC",
  };
  for (const zone of Intl.supportedValuesOf?.("timeZone") || []) {
    zones[zone.split("/").pop().replaceAll("_", " ").toLowerCase()] = zone;
  }

  function intent(text, previous, now = new Date()) {
    const q = text.toLowerCase().replaceAll("’", "'").replace(/[.!?]+$/, "")
      .replace(/^(?:hey |hi |hello )?(?:jarvis|ultron)[, ]+/, "")
      .replace(/^(?:please |(?:can|could|would) you )?(?:please )?/, "")
      .replace(/[, ]+(?:please|jarvis|ultron)$/, "").trim();
    if (/^(?:open|show(?: me)?) (?:the )?(?:dashboard|console)$/.test(q))
      return { mode: "open" };
    if (/^(?:hello|hey|hi|good morning|good afternoon|good evening)(?:,? (?:jarvis|ultron))?$|^who are you$|^what can you do$/.test(q))
      return { mode: "general", reply: "Hi, I'm Ultron. Ask me a question, plan your day, check the time or ask about an incident. Say open the dashboard to see the console." };

    const clock = q.match(/^(?:(?:what(?:'s| is)?|tell me(?: what)?|give me|show me|do you know(?: what)?) )?(?:the )?(?:current |local |today's )?(time and date|date and time|time|date|day)(?: it is| is it| is today| is it today| right now| now| today| at the moment)?(?: (?:in|at|for) (.+?))?(?: right now| now)?$/);
    const follow = previous === "clock" && q.match(/^(?:and|what about|how about) (?:in )?(.+)$/);
    if (clock || follow) {
      const place = clock ? clock[2] : follow[1];
      const kind = clock ? clock[1] : "time";
      const timeZone = place && place !== "here" ? Object.hasOwn(zones, place) && zones[place] : undefined;
      if (timeZone === false) return { mode: "clock", reply: "Which city? Try a city like Hyderabad or London." };
      const options = { timeZone };
      if (kind.includes("time")) Object.assign(options, { hour: "numeric", minute: "2-digit", hour12: true, timeZoneName: "short" });
      if (kind !== "time") Object.assign(options, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
      const value = new Intl.DateTimeFormat("en-US", options).format(now);
      return { mode: "clock", reply: "It's " + value + "." };
    }
    if (/\b(?:incidents?|alerts?|guardian|hindsight|checkout|replay|outages?|recovery|server status|service status|last error)\b|^(?:what happened|what time did it happen|when did it happen|where did it (?:start|happen)|what went wrong|what should i check first)$/.test(q)
        || (previous === "incident" && /^(?:why|when|where|what next|what time was it|what caused it|what should i check|how do i fix it)\b/.test(q)))
      return { mode: "incident" };
    return { mode: "general" };
  }
  return intent;
})();
