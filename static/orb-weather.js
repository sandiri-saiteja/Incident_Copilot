"use strict";

window.orbWeather = (() => {
  const cityName = /^[\p{L}\p{M}.'-]+(?: [\p{L}\p{M}.'-]+){0,3}$/u;
  function parse(text, previous) {
    const q = text.trim().toLowerCase().replace(/[.!?]+$/, "").replace(/[, ]+please$/, "");
    const follow = previous?.waiting && cityName.test(q) && !/^(what|why|how|who|when|where|open|tell|show|can|hello|hi|cancel)\b/.test(q);
    const weather = /\b(weather|temperature|forecast|will it rain|is it raining|how hot is it|how cold is it)\b/.test(q);
    const next = previous?.city && /^(?:what about |how about |and )?(?:tomorrow|today|in .+)$/.test(q);
    if (!weather && !follow && !next) return null;
    const tomorrow = /\btomorrow\b/.test(q) || (follow && previous.tomorrow);
    const clean = q.replace(/\b(?:today|tomorrow|right now|now|currently)\b/g, "").replace(/\s+/g, " ").trim();
    let city = clean.match(/\b(?:in|at|for|of) (.+)$/)?.[1];
    if (!city && follow && !weather) city = clean;
    if (!city) city = clean.match(/^([\p{L} -]+?) (?:weather|temperature|forecast)$/u)?.[1];
    if (city && /^(?:the|what|how|give|check|tell|show|current|my|local|your|today|please)\b/.test(city)) city = "";
    if (!city && !/\b(in|for|at|of|here)\b/.test(clean)) city = previous?.city;
    if (!city || !cityName.test(city) || city.length > 60 || /^(here|me|outside|near me)$/.test(city))
      return {waiting:true, tomorrow, reply:"Which city should I check on Open-Meteo? Say a city like Hyderabad."};
    return {city, tomorrow};
  }

  async function lookup({city, tomorrow}, signal) {
    const options = { signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
                      credentials: "omit", referrerPolicy: "no-referrer" };
    async function get(url, params) {
      const r = await fetch(url + "?" + new URLSearchParams(params), options);
      if (!r.ok) throw new Error();
      return r.json();
    }
    const places = await get("https://geocoding-api.open-meteo.com/v1/search", {name:city, count:1});
    const place = places.results?.[0];
    if (!place) return "I couldn't find that city. Try asking for the weather in a nearby city.";
    const data = await get("https://api.open-meteo.com/v1/forecast", {
      latitude:place.latitude, longitude:place.longitude, timezone:"auto", forecast_days:2,
      current:"temperature_2m,weather_code", daily:"temperature_2m_min,temperature_2m_max,precipitation_probability_max"
    });
    const day = tomorrow ? 1 : 0;
    const low = data.daily.temperature_2m_min[day], high = data.daily.temperature_2m_max[day];
    const rain = data.daily.precipitation_probability_max[day];
    const {temperature_2m:temp, weather_code:code} = data.current;
    if (![low, high, temp, code].every(Number.isFinite)) throw new Error();
    const sky = code === 0 ? "clear" : code <= 2 ? "partly cloudy" : code === 3 ? "overcast"
      : code <= 48 ? "foggy" : code <= 57 ? "drizzly" : code <= 67 ? "rainy"
      : code <= 77 ? "snowy" : code <= 82 ? "showery" : code <= 86 ? "snowy" : "stormy";
    const location = [place.name,place.admin1,place.country].filter(Boolean).join(", ");
    const lead = tomorrow ? "Tomorrow in " + location : "It's " + temp + "°C and " + sky + " in " + location;
    return lead + ". " + (tomorrow ? "Expect " : "Today, expect ") + low + " to " + high + "°C" +
      (Number.isFinite(rain) ? ", with a peak precipitation chance of " + rain + "%." : ".");
  }
  return {parse,lookup};
})();
