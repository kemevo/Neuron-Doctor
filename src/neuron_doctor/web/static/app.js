"use strict";
// Neuron Doctor web front end. Plain JavaScript and inline SVG, no external code:
// every number shown comes from the read-only API, which answers from recorded
// chain data. Nothing here is hardcoded about a particular miner or result.

const app = document.getElementById("app");
const SS58 = /^[1-9A-HJ-NP-Za-km-z]{46,48}$/;
const SVG = "http://www.w3.org/2000/svg";

// ---------------------------------------------------------------- helpers
function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  append(e, ...children);
  return e;
}
function append(parent, ...children) {
  for (const c of [children].flat(Infinity)) {
    if (c === null || c === undefined || c === false || c === "") continue;
    parent.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return parent;
}
function put(parent, ...children) { parent.replaceChildren(); return append(parent, ...children); }
function svg(tag, attrs = {}, text) {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  return e;
}

// While the guided tour runs, answers it fetched ahead are served from here.
const tourCache = new Map();
function api(path) {
  if (T && tourCache.has(path)) return tourCache.get(path);
  return apiFetch(path);
}
async function apiFetch(path) {
  const r = await fetch("/api/" + path, { headers: { Accept: "application/json" } });
  let body = null;
  try { body = await r.json(); } catch (_) { /* not JSON */ }
  if (!r.ok) throw new Error((body && body.detail) || ("request failed (" + r.status + ")"));
  return body;
}

const has = (v) => v !== null && v !== undefined;
const fmt = {
  n: (v, d = 1) => (has(v) ? Number(v).toFixed(d) : "-"),
  int: (v) => (has(v) ? Number(v).toLocaleString("en") : "-"),
  pct: (v, d = 0) => (has(v) ? (v * 100).toFixed(d) + "%" : "-"),
  sign: (v) => { if (!has(v)) return "-"; const r = Math.round(v); return (r > 0 ? "+" : "") + (r === 0 ? 0 : r) + "%"; },
  short: (h) => (h ? h.slice(0, 6) + "…" + h.slice(-4) : "-"),
  ago: (m) => (!has(m) ? "-" : m < 1 ? "just now" : m < 60 ? Math.round(m) + " min ago" : (m / 60).toFixed(1) + " h ago"),
  time: (t) => new Date(t * 1000).toISOString().replace("T", " ").slice(0, 16) + " UTC",
  hm: (t) => new Date(t * 1000).toISOString().slice(5, 16).replace("T", " "),
  hours: (h) => {
    if (!has(h)) return "-";
    const m = Math.round(h * 60);
    return m < 60 ? m + " min" : Math.floor(m / 60) + "h " + String(m % 60).padStart(2, "0") + "m";
  },
  range: (a, b) => (has(a) && has(b) ? (a === b ? fmt.n(a) : fmt.n(a) + "–" + fmt.n(b)) + " h" : "-"),
  code: (c) => (c || "").replace(/_/g, " ").toLowerCase(),
};
const sevOf = (worst) => (worst === "critical" ? "critical" : worst === "warn" ? "warn" : "ok");
const scoreSev = (s) => (s >= 80 ? "ok" : s >= 50 ? "warn" : "critical");

// Recorded data that is late: say so wherever a place in line or a time left is shown.
function staleNote(data) {
  if (!data || !data.status || data.status === "fresh") return null;
  return el("div", { class: "notice " + (data.stale ? "bad" : "warn") },
    el("b", {}, "Recorded data is " + fmt.ago(data.age_minutes).replace(" ago", "") + " old. "),
    data.stale ? "The place in line and the time left may have changed since; treat them as a snapshot from then, not now."
      : "The collector is behind its usual " + Math.round(data.interval_minutes) + "-minute interval for this subnet.");
}

function busy(text) { put(app, el("p", { class: "muted skeleton" }, text)); }
function fail(e) {
  put(app, el("div", { class: "card" }, el("h3", {}, "Something went wrong"),
    el("p", { class: "err" }, e.message || String(e)), el("a", { href: "#/" }, "Back to the start")));
}
function kpi(big, small, sev) { return el("div", { class: "kpi" + (sev ? " " + sev : "") }, el("b", {}, big), el("span", {}, small)); }
function tag(text, sev) { return el("span", { class: "tag " + (sev || "") }, text); }
function copyBlock(text, { disabled = false } = {}) {
  const b = el("button", { class: "ghost small", type: "button", "aria-label": "Copy" }, "Copy");
  if (disabled) b.disabled = true;
  b.addEventListener("click", async () => {
    if (b.disabled) return;
    try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; } catch (_) { b.textContent = "Select and copy"; }
    setTimeout(() => (b.textContent = "Copy"), 1600);
  });
  return el("div", { class: "code" }, el("pre", {}, text), b);
}
function icon(name) {
  const paths = {
    rca: "M4 12h4l2-5 4 10 2-5h4",
    xray: "M12 4v16M4 12h16M7 7l10 10M17 7 7 17",
    sim: "M4 19V5M4 19h16M8 15l3-4 3 2 5-6",
    replay: "M5 5v14l13-7z",
    gauge: "M4 16a8 8 0 1 1 16 0M12 16l4-5",
  };
  const s = svg("svg", { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "2",
    "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" });
  append(s, svg("path", { d: paths[name] }));
  return s;
}

// Semicircle health gauge, coloured by score band.
function gauge(score, label) {
  const sev = scoreSev(score);
  const s = svg("svg", { viewBox: "0 0 180 100", role: "img", "aria-label": label + " " + score + " of 100" });
  const arc = (frac) => {
    const a = Math.PI * (1 - frac), r = 78, cx = 90, cy = 92;
    return "M12 92 A78 78 0 0 1 " + (cx + r * Math.cos(a)).toFixed(2) + " " + (cy - r * Math.sin(a)).toFixed(2);
  };
  append(s, svg("path", { d: arc(0.9999), fill: "none", stroke: "var(--line)", "stroke-width": 12, "stroke-linecap": "round" }));
  if (score > 0) append(s, svg("path", { d: arc(Math.max(0.01, score / 100)), fill: "none",
    stroke: "var(--" + (sev === "critical" ? "bad" : sev) + ")", "stroke-width": 12, "stroke-linecap": "round" }));
  return el("div", { class: "gauge" }, s, el("div", { class: "val " + sev }, score), el("div", { class: "lbl" }, label));
}

// ---------------------------------------------------------------- theme
(function theme() {
  const root = document.documentElement, btn = document.getElementById("theme");
  const saved = localStorage.getItem("nd-theme");
  if (saved) root.dataset.theme = saved;
  const current = () => root.dataset.theme ||
    (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  const label = () => { btn.textContent = current() === "dark" ? "Light" : "Dark"; };
  btn.addEventListener("click", () => {
    root.dataset.theme = current() === "dark" ? "light" : "dark";
    localStorage.setItem("nd-theme", root.dataset.theme);
    label();
  });
  label();
})();

// ---------------------------------------------------------------- home
async function home() {
  const input = el("input", { placeholder: "Public coldkey or hotkey (SS58 address)", "aria-label": "Public coldkey or hotkey",
    autocomplete: "off", spellcheck: "false", enterkeyhint: "go" });
  const msg = el("p", { class: "err small", role: "alert" });
  const go = (e) => {
    if (e) e.preventDefault();
    const v = input.value.trim();
    if (!SS58.test(v)) { msg.textContent = "That does not look like a public SS58 address."; return; }
    location.hash = "#/address/" + v;
  };
  const status = el("div", { class: "pill" }, el("span", { class: "dot" }), "Loading mainnet data…");
  const examples = el("div", { class: "examples" }, el("span", { class: "muted small" }, "Finding example miners…"));
  const kpis = el("div", { class: "grid g4 mt" });
  const subnets = el("div", { class: "row" });
  const teaser = el("div", {});

  put(app,
    el("section", { class: "hero" },
      status,
      el("h1", {}, "Will your miner survive the next registration?"),
      el("p", { class: "lead" }, "Where your miner stands in the eviction line, how long it has, why its earnings dropped " +
        "and what would change that, each answer with the on-chain evidence behind it."),
      el("form", { class: "search", onsubmit: go }, input, el("button", { type: "submit" }, "Run diagnosis →")),
      msg,
      el("div", { class: "row" }, el("a", { class: "btn", href: "#/tour" }, "▶ Take a 75-second tour"),
        el("span", { class: "small muted" }, "Seven steps on recorded mainnet data. No hotkey needed.")),
      examples),
    kpis,
    el("h2", {}, "Monitored subnets"),
    subnets,
    el("section", { class: "mt" }, teaser),
    el("h2", {}, "Four questions it answers"),
    el("div", { class: "grid g4" },
      feature("rca", "Root cause analysis", "Why did my earnings drop?",
        "Ranked causes with confidence and the block-level evidence for each, plus the next step to take."),
      feature("xray", "Validator X-Ray", "Who stopped scoring me?",
        "See which validators stopped scoring your miner, how their weights changed, and how much support you lost."),
      feature("sim", "Survival simulator", "How much do I need to improve?",
        "Place in line and time left if emission or the registration rate changed, and the emission needed to move outside the current warning zone."),
      feature("replay", "Incident replay", "Could I have seen it coming?",
        "A real eviction from mainnet, snapshot by snapshot, with the alerts the engine sent along the way.")));

  const [subs, acc, rep, ex, hl] = await Promise.all([api("subnets").catch(() => []), api("accuracy").catch(() => null),
    api("replay").catch(() => null), api("examples").catch(() => null), api("health").catch(() => null)]);

  // freshness strip: judged per subnet, so one late subnet is not hidden by a fresh one
  if (subs.length && hl) {
    const state = hl.data;
    const late = hl.subnets_delayed + hl.subnets_stale;
    const text = { operational: "Mainnet data online", delayed: "Data delayed on " + late + " of " + hl.subnets + " subnets",
      degraded: "Data stale on " + hl.subnets_stale + " of " + hl.subnets + " subnets", offline: "Recorded data is stale", unknown: "No recorded data yet" }[state];
    const dot = { operational: "ok", delayed: "warn", degraded: "warn", offline: "critical", unknown: "warn" }[state];
    put(status, el("span", { class: "dot " + dot }), el("a", { href: "#/status", class: "plain" }, text), el("span", { class: "sep" }, "·"),
      subs.length + " subnets monitored", el("span", { class: "sep" }, "·"),
      state === "operational" ? "updated " + fmt.ago(hl.newest_minutes) : "oldest " + fmt.ago(hl.oldest_minutes),
      el("span", { class: "sep" }, "·"), "read-only");
  } else put(status, el("span", { class: "dot warn" }), "No recorded data yet");

  // examples
  const exChip = (pick, label, sev) => pick ? el("a", { class: "chip", href: "#/check/" + pick.hotkey + "/" + pick.netuid,
    title: "Live miner on subnet " + pick.netuid + ", uid " + pick.uid },
    el("span", { class: "dot " + sev }), label, el("span", { class: "num" }, "SN" + pick.netuid +
      (pick.rank ? " · place " + pick.rank + "/" + pick.candidates : " · score " + pick.score))) : null;
  const recorded = (label, sev) => el("a", { class: "chip", href: "#/replay", title: "No live miner in this state right now; opens the recorded incident" },
    el("span", { class: "dot " + sev }), label, el("span", { class: "num" }, "recorded SN" + (rep ? rep.netuid : "102")));
  const chips = [ex && ex.healthy ? exChip(ex.healthy, "Healthy", "ok") : null,
    ex && ex.at_risk ? exChip(ex.at_risk, "At risk", "warn") : recorded("At risk", "warn"),
    ex && ex.critical ? exChip(ex.critical, "Critical", "critical") : recorded("Critical", "critical")];
  put(examples, el("span", { class: "muted small" }, "No hotkey? Try a live miner:"), chips.filter(Boolean),
    el("a", { class: "chip", href: "#/explore" }, "Explore every feature →"),
    el("span", { class: "faint small" }, "Live examples are picked from the latest snapshot and change as the chain moves."));

  // KPIs
  if (acc && acc.totals) {
    append(kpis,
      kpi(fmt.pct(acc.totals.recall), "of " + fmt.int(acc.totals.scored) + " eligible evictions warned in advance", "ok"),
      kpi(fmt.int(acc.totals.observed), "real deregistrations replayed"));
  }
  if (subs.length) {
    const measured = acc && acc.subnets ? acc.subnets.map((s) => "SN" + s.netuid) : [];
    append(kpis, kpi(subs.length, "subnets monitored" + (measured.length ? "; accuracy is measured on " + measured.length + " of them (" + measured.join(", ") + ")" : "")),
      kpi(fmt.ago(Math.max(...subs.map((s) => s.age_minutes))).replace(" ago", ""), "since the latest snapshot on the slowest subnet"));
    put(subnets, subs.map((s) => el("a", { class: "chip", href: "#/subnet/" + s.netuid },
      el("span", { class: "num" }, "SN" + s.netuid), s.name || "subnet " + s.netuid)));
  }

  // replay teaser
  if (rep && rep.summary && rep.summary.warning_lead_hours) {
    const [lo, hi] = rep.summary.warning_lead_hours;
    put(teaser, el("div", { class: "card teaser" },
      el("div", {},
        el("div", { class: "eyebrow" }, "See it happen before it is too late"),
        el("div", { class: "big mt" }, fmt.hours(lo) + " – " + fmt.hours(hi)),
        el("p", { class: "muted" }, "of warning before a real miner on subnet " + rep.netuid + " was deregistered. Its first " +
          "problem (" + fmt.code(rep.summary.first_problem) + ") was flagged " + fmt.hours(rep.summary.first_problem_lead_hours) +
          " before the end."),
        el("div", { class: "row" }, el("a", { class: "btn", href: "#/replay" }, "▶ Replay the real incident"),
          el("a", { class: "btn ghost", href: "#/accuracy" }, "How accurate is it?"))),
      el("div", {}, miniRank(rep))));
  }
}

function feature(ic, title, q, text) {
  return el("div", { class: "card feature" }, el("div", { class: "ic" }, icon(ic)), el("b", {}, title),
    el("i", {}, q), el("span", { class: "muted small" }, text));
}

// ---------------------------------------------------------------- subnet
// Subnets added after the accuracy report: say so wherever their warnings show.
function unmeasuredNote(meta) {
  if (!meta || meta.accuracy_measured !== false) return null;
  const days = has(meta.recorded_since) ? (Date.now() / 1000 - meta.recorded_since) / 86400 : null;
  return el("p", { class: "notice" }, "Recorded since " + (has(meta.recorded_since) ? fmt.time(meta.recorded_since) : "recently") +
    ". Eviction warnings on this subnet are not yet measured against real evictions: the accuracy figures cover subnets 13, 32, 61, 101 and 102." +
    (days !== null && days < 3 ? " Time-left estimates use the registrations seen so far and settle after three days of recording." : ""));
}

async function subnetPage(netuid) {
  busy("Loading subnet " + netuid + "…");
  let line, subs;
  try { [line, subs] = await Promise.all([api("line/" + netuid + "?top=15"), api("subnets")]); } catch (e) { fail(e); return; }
  const meta = subs.find((s) => String(s.netuid) === String(netuid)) || {};
  put(app,
    el("div", { class: "eyebrow" }, "Subnet " + netuid),
    el("h1", { class: "page" }, meta.name || "Subnet " + netuid),
    el("p", { class: "muted small" }, "Block " + line.data.block + " · " + fmt.ago(line.data.age_minutes)),
    unmeasuredNote(meta),
    el("div", { class: "grid g4" },
      kpi(fmt.int(meta.neurons), "neurons registered"),
      kpi(line.full ? "full" : "not full", "a new registration " + (line.full ? "evicts someone" : "takes a free slot"), line.full ? "warn" : "ok"),
      kpi(fmt.n(line.registrations_per_day), "registrations per day, last 3 days"),
      kpi(fmt.int(line.candidates), "neurons that can be evicted now")),
    el("h2", {}, "Next in line to be evicted"),
    el("p", { class: "muted small" }, "The lowest-emission neuron outside immunity goes first. Time left assumes registrations keep their recent pace."),
    el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, "Place"), el("th", {}, "UID"), el("th", {}, "Hotkey"),
        el("th", { class: "num" }, "Emission (alpha/epoch)"), el("th", { class: "num" }, "Registered"), el("th", { class: "num" }, "Time left"), el("th", {}, ""))),
      el("tbody", {}, line.line.map((n) => el("tr", {},
        el("td", {}, tag("#" + n.place, n.place <= 1 ? "critical" : n.place <= 3 ? "warn" : "")),
        el("td", { class: "num" }, n.uid), el("td", { class: "mono small" }, fmt.short(n.hotkey)),
        el("td", { class: "num" }, n.emission_alpha.toFixed(4)), el("td", { class: "num" }, fmt.n(n.registered_days_ago) + " d ago"),
        el("td", { class: "num" }, has(n.eta_hours) ? "≈ " + fmt.hours(n.eta_hours) : "-"),
        el("td", {}, el("a", { href: "#/check/" + n.hotkey + "/" + netuid }, "Diagnose →"))))))),
    line.immunity_ending.length ? [el("h2", {}, "Immunity ending soon"),
      el("div", { class: "scroll" }, el("table", {},
        el("thead", {}, el("tr", {}, el("th", {}, "UID"), el("th", {}, "Hotkey"), el("th", { class: "num" }, "Immunity left"), el("th", {}, ""))),
        el("tbody", {}, line.immunity_ending.map((n) => el("tr", {}, el("td", { class: "num" }, n.uid),
          el("td", { class: "mono small" }, fmt.short(n.hotkey)), el("td", { class: "num" }, fmt.hours(n.hours_left)),
          el("td", {}, el("a", { href: "#/check/" + n.hotkey + "/" + netuid }, "Diagnose →")))))))] : null,
    staleNote(line.data));
  const explorer = el("div", {}, el("p", { class: "muted skeleton" }, "Loading every neuron…"));
  const rules = el("div", {});
  const heat = el("div", {}, el("p", { class: "muted skeleton" }, "Loading registrations…"));
  append(app, el("h2", {}, "Every neuron"), explorer, el("h2", {}, "When registrations happen"), heat, el("h2", {}, "Rule changes"), rules);
  api("subnet/" + netuid + "/registrations").then((r) => put(heat, registrationHeatmap(r))).catch((e) => put(heat, el("p", { class: "err" }, e.message)));
  api("subnet/" + netuid + "/neurons").then((t) => put(explorer, neuronExplorer(t))).catch((e) => put(explorer, el("p", { class: "err" }, e.message)));
  api("subnet/" + netuid + "/changes").then((c) => put(rules, ruleChanges(c))).catch((e) => put(rules, el("p", { class: "err" }, e.message)));
}

// The subnet's neurons as one filterable table: light checks only; the full
// diagnosis opens from each row.
function neuronExplorer(t) {
  const riskSev = { critical: "critical", warn: "warn", watch: "warn", low: "ok", immune: "ok", none: "" };
  const riskText = { critical: "critical", warn: "at risk", watch: "watch", low: "low", immune: "immune", none: "-" };
  const lost = (r) => has(r.validators_weighting_24h_ago) && r.validators_weighting_24h_ago > 0 &&
    has(r.validators_weighting) && r.validators_weighting < r.validators_weighting_24h_ago / 2;
  const filters = {
    all: ["All", () => true],
    critical: ["Critical", (r) => r.eviction_risk === "critical"],
    risk: ["At risk", (r) => r.eviction_risk === "warn" || r.eviction_risk === "watch"],
    early: ["Early warning", (r) => r.warning_stage === "preliminary"],
    healthy: ["Healthy", (r) => r.eviction_risk === "low" && r.operational_score >= 85],
    immune: ["Immune", (r) => r.immunity_hours > 0],
    ending: ["Immunity ends < 24 h", (r) => r.immunity_hours > 0 && r.immunity_hours <= 24],
    zero: ["Zero emission", (r) => r.role === "miner" && r.emission_alpha === 0],
    lost: ["Lost validator support", lost],
    down: ["Emission down > 50%", (r) => has(r.emission_change_pct_24h) && r.emission_change_pct_24h <= -50],
    noaxon: ["No axon", (r) => r.role === "miner" && !r.axon_served],
    newreg: ["Registered < 24 h ago", (r) => r.registered_hours_ago < 24],
    validators: ["Validators", (r) => r.role === "validator"],
  };
  const PAGE = 50;
  let key = "all", shown = PAGE, query = "";
  const search = el("input", { placeholder: "Filter by UID or hotkey", "aria-label": "Filter by UID or hotkey", class: "small-input" });
  const chips = el("div", { class: "row wrap" });
  const body = el("tbody", {});
  const more = el("div", { class: "row mt" });
  const draw = () => {
    const match = (r) => filters[key][1](r) && (!query || String(r.uid) === query || r.hotkey.toLowerCase().includes(query.toLowerCase()));
    put(chips, Object.entries(filters).map(([k, [label, test]]) => el("button", { type: "button", class: "chip" + (k === key ? " on" : ""),
      "aria-pressed": String(k === key), onclick: () => { key = k; shown = PAGE; draw(); } }, label + " " + t.neurons.filter(test).length)));
    const rows = t.neurons.filter(match);
    put(body, rows.slice(0, shown).map((r) => el("tr", {},
      el("td", { class: "num" }, r.uid), el("td", {}, el("span", { class: "mono small" }, fmt.short(r.hotkey))), el("td", {}, r.role),
      el("td", { class: "num" }, r.operational_score), el("td", {}, riskTag(r, riskText, riskSev)),
      el("td", { class: "num" }, r.rank ? r.rank + "/" + r.candidates : "-"), el("td", { class: "num" }, has(r.eta_hours) ? fmt.hours(r.eta_hours) : "-"),
      el("td", { class: "num" }, r.emission_alpha.toFixed(4)), el("td", { class: "num" }, fmt.sign(r.emission_change_pct_24h)),
      el("td", { class: "num" }, has(r.validators_weighting) ? r.validators_weighting : "-"),
      el("td", {}, el("a", { href: "#/check/" + r.hotkey + "/" + r.netuid }, "Diagnose →")))));
    put(more, rows.length > shown ? el("button", { type: "button", class: "ghost small", onclick: () => { shown += PAGE; draw(); } },
      "Show " + Math.min(PAGE, rows.length - shown) + " more of " + (rows.length - shown)) : null,
      el("span", { class: "small faint" }, rows.length + " shown by this filter"));
  };
  search.addEventListener("input", () => { query = search.value.trim(); shown = PAGE; draw(); });
  draw();
  const gone = t.deregistered_last_day || [];
  return el("div", {},
    el("p", { class: "muted small" }, "Most at risk first. Health is operational health; the eviction risk is the place in line, judged apart. " +
      "The 24-hour columns compare with the snapshot from about a day ago" + (t.history_from_block ? " (block " + t.history_from_block + ")" : "") + "."),
    el("div", { class: "row" }, search), chips,
    el("div", { class: "scroll mt" }, el("table", {},
      el("thead", {}, el("tr", {}, ["UID", "Hotkey", "Role", "Health", "Eviction risk", "Place", "Time left", "Emission", "24 h", "Validators", ""].map((h, k) =>
        el("th", { class: [0, 3, 5, 6, 7, 8, 9].includes(k) ? "num" : "" }, h)))), body)), more,
    gone.length ? el("details", { class: "mt" }, el("summary", {}, gone.length + " registrations ended in the last day"),
      el("ul", { class: "small mono" }, gone.map((g) => el("li", {}, "UID " + g.uid + " · " + fmt.short(g.hotkey))))) : null);
}

function ruleChanges(c) {
  const ck = c.checked || {};
  if (!c.changes.length) {
    return el("p", { class: "muted" }, "No change to the registration, eviction or scoring settings in the " + fmt.int(ck.snapshots) +
      " snapshots since " + (ck.from_at ? fmt.time(ck.from_at) : "the start of the recording") + " (" + Object.keys(c.watched).length + " settings watched).");
  }
  return el("div", { class: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, ["When", "Setting", "Before", "After", "What it means"].map((h) => el("th", {}, h)))),
    el("tbody", {}, c.changes.map((x) => el("tr", {}, el("td", { class: "small" }, fmt.time(x.at) + " · block " + x.block),
      el("td", {}, x.name), el("td", { class: "num" }, String(x.before)), el("td", { class: "num" }, String(x.after)),
      el("td", { class: "small" }, x.impact || "-"))))));
}

// ---------------------------------------------------------------- check
async function check(hotkey, netuidWanted, tabWanted, blockWanted) {
  if (!SS58.test(hotkey)) { fail(new Error("That does not look like a public SS58 hotkey address.")); return; }
  busy("Looking for this hotkey on the recorded subnets…");
  let found;
  try { found = await api("find/" + hotkey); } catch (e) { fail(e); return; }
  if (!found.length && /^\d+$/.test(netuidWanted || "")) {
    // A link to one subnet (or to a past moment there): the hotkey may have been
    // evicted since, and the diagnosis and timeline still say what happened.
    found = [{ netuid: +netuidWanted, uid: "?", role: "neuron" }];
  }
  if (!found.length) {
    put(app, el("h1", { class: "page" }, "Not registered on a monitored subnet"),
      el("p", { class: "lead" }, "This hotkey is not registered right now on any subnet Neuron Doctor records. If it was " +
        "evicted recently, the subnet pages show who is next in line, and the replay shows what an eviction looks like."),
      el("div", { class: "row" }, el("a", { class: "btn ghost", href: "#/" }, "Back"), el("a", { class: "btn ghost", href: "#/replay" }, "Watch a real eviction")));
    return;
  }
  const pick = found.find((f) => String(f.netuid) === String(netuidWanted)) || found[0];
  const subMeta = await api("subnets").then((s) => s.find((x) => x.netuid === +pick.netuid)).catch(() => null);
  const body = el("div", {});
  const tabs = el("div", { class: "tabs", role: "tablist", "aria-label": "Views" });
  const views = { diagnosis: ["Diagnosis", diagView], xray: ["Validator X-Ray", xrayView],
    simulator: ["Survival simulator", simView], compare: ["Compare", compareView], timeline: ["Timeline", timelineView] };
  const atBlock = /^\d+$/.test(blockWanted || "") ? +blockWanted : null;
  const show = (key, block) => {
    for (const b of tabs.children) b.setAttribute("aria-selected", String(b.dataset.key === key));
    history.replaceState(null, "", "#/check/" + hotkey + "/" + pick.netuid + "/" + key + (block ? "/" + block : ""));
    put(body, el("p", { class: "muted skeleton" }, "Loading…"));
    views[key][1](pick.netuid, hotkey, block).then((v) => put(body, v)).catch((e) => put(body, el("p", { class: "err" }, e.message)));
  };
  for (const [key, [label]] of Object.entries(views)) {
    append(tabs, el("button", { role: "tab", type: "button", "data-key": key, onclick: () => show(key) }, label));
  }
  put(app,
    el("div", { class: "eyebrow" }, atBlock ? "subnet " + pick.netuid + " · as recorded at block " + fmt.int(atBlock) :
      pick.uid === "?" ? "subnet " + pick.netuid + " · not registered now" : pick.role + " · subnet " + pick.netuid + " · uid " + pick.uid),
    el("h1", { class: "page" }, "Subnet " + pick.netuid + (atBlock ? " · block " + fmt.int(atBlock) :
      pick.uid === "?" ? " · earlier registration" : " · UID " + pick.uid)),
    el("div", { class: "row" }, el("span", { class: "hk" }, hotkey),
      el("a", { class: "chip", href: "#/subnet/" + pick.netuid }, "Subnet overview →")),
    unmeasuredNote(subMeta),
    found.length > 1 ? el("p", { class: "small mt" }, "Also registered on: ", found.filter((f) => f !== pick).map((f) =>
      el("a", { class: "chip", href: "#/check/" + hotkey + "/" + f.netuid }, "SN" + f.netuid))) : null,
    tabs, body);
  const first = views[tabWanted] ? tabWanted : "diagnosis";
  show(first, ["diagnosis", "xray", "simulator"].includes(first) ? atBlock : null);
}

// A warn row says whether its warning is still preliminary (one reading) or confirmed.
function riskTag(r, riskText, riskSev) {
  if (r.eviction_risk === "warn" && r.warning_stage === "preliminary")
    return tag("early warning", "warn");
  if (r.eviction_risk === "warn" && r.warning_stage === "confirmed")
    return tag("at risk, confirmed", "warn");
  return tag(riskText[r.eviction_risk] || r.eviction_risk, riskSev[r.eviction_risk]);
}

// An evidence value as people read it: an empty value from the chain is "none", not "null".
function evValue(v) {
  if (v === null || v === undefined || v === "") return "none";
  if (typeof v === "number" && !Number.isFinite(v)) return "n/a";
  return typeof v === "object" ? JSON.stringify(v) : String(v);
}
const etypeHelp = { "on-chain": "Read from the chain as stored at that block", calculated: "Worked out exactly from on-chain values",
  estimated: "A projection from recent history; it can turn out differently" };

async function diagView(netuid, hotkey, block) {
  const d = await api("diagnosis/" + netuid + "/" + hotkey + (block ? "?block=" + block : ""));
  const m = d.metrics || {};
  const r = d.eviction_risk || { level: "none" };
  const opScore = has(d.operational_score) ? d.operational_score : d.score;
  const riskText = { critical: "critical", warn: "at risk", watch: "watch", low: "low", immune: "immune", evicted: "evicted", not_registered: "not registered" };
  const riskSev = { critical: "critical", warn: "warn", watch: "warn", low: "ok", immune: "ok", evicted: "critical", not_registered: "" };
  const eta = has(m.eviction_eta_hours) ? "≈ " + fmt.hours(m.eviction_eta_hours) : null;
  if (!d.registered) {
    // Gone: no health score to show, only what happened and when.
    return el("div", { class: "stack" }, el("div", { class: "verdict critical" }, el("b", {}, d.headline)),
      el("p", { class: "muted" }, (d.findings[0] && d.findings[0].suggestion) || ""),
      el("div", { class: "row" }, el("a", { class: "btn ghost", href: "#/check/" + hotkey + "/" + netuid + "/timeline" }, "Timeline up to the eviction"),
        el("a", { class: "btn ghost", href: "#/subnet/" + netuid }, "Subnet overview")));
  }
  const wrap = el("div", { class: "stack" }, d.historical ? el("div", { class: "notice" },
    el("b", {}, "Historical diagnosis · UID " + d.uid + " · block " + fmt.int(d.historical.block)),
    " · recorded " + fmt.time(d.historical.collected_at) + (d.historical.requested_block !== d.historical.block ?
      " (the last snapshot at or before block " + fmt.int(d.historical.requested_block) + ")" : "") + ". ",
    el("a", { href: "#/check/" + hotkey + "/" + netuid + "/diagnosis" }, "View current status →")) : staleNote(d.data));
  if (r.level === "critical" || r.level === "warn") {
    const early = r.stage === "preliminary";
    append(wrap, el("div", { class: "verdict " + r.level, "data-tour": "verdict" },
      el("b", {}, r.level === "critical" ? "Close to eviction: " : early ? "Early warning, not confirmed yet: " :
        "Eviction warning (confirmed): ", r.reason || ""),
      el("div", { class: "small" }, "Place " + r.rank + " of " + r.candidates + " in the eviction line" +
        (eta ? ", " + eta + " left at the recent registration rate." : ".")),
      early ? el("div", { class: "small" }, "This is the first snapshot in the warning zone. If the next one, about 20 minutes later, " +
        "agrees, the warning is confirmed and Telegram alerts go out. Over 15 days of recorded data, early warnings came about " +
        "40 minutes sooner than confirmed ones, and a few more of them turned out unnecessary.") : null));
  }
  append(wrap, 
    el("div", { class: "grid g2" },
      el("div", { class: "card row" }, gauge(opScore, "operational health"),
        el("p", { class: "small muted grow" }, "How the neuron itself is doing: published axon, validators scoring it, " +
          "incentive and weights. Leaves the eviction line out.")),
      el("div", { class: "card" },
        el("div", { class: "eyebrow" }, "Eviction risk"),
        el("div", { class: "risk " + riskSev[r.level] }, r.stage === "preliminary" ? "early warning" : riskText[r.level] || r.level),
        el("p", { class: "small muted" }, r.rank ? "Place " + r.rank + " of " + r.candidates + (eta ? " · " + eta + " left" : "") :
          r.level === "immune" ? "Protected for " + fmt.hours((m.immunity_blocks_left || 0) * 12 / 3600) + " more." : ""),
        el("p", { class: "small faint" }, "The line is ordered by emission compared with everyone else, so a miner can run " +
          "fine and still be next in line."))),
    el("div", { class: "grid g4" },
      kpi(m.immunity_blocks_left ? fmt.hours(m.immunity_blocks_left * 12 / 3600) : "ended", "immunity left"),
      kpi(fmt.sign(d.own_change_pct), "its emission, last day", d.own_change_pct < -20 ? "warn" : ""),
      kpi(fmt.sign(d.subnet_change_pct), "subnet's miner emission pool (derived), last day"),
      kpi(has(m.validators_weighting) ? m.validators_weighting : "-", "validators setting weight on it",
        m.validators_weighting === 0 ? "critical" : "")),
    el("p", { class: "small faint" }, "Data from block " + d.data.block + ", " + fmt.ago(d.data.age_minutes) +
      ". Time left is an estimate from the last three days' registration rate; registrations come in bursts, so read it as a rough guide."));
  if (d.actions && d.actions.length) {
    append(wrap, el("h2", {}, "Recommended actions"),
      el("ol", { class: "actions" }, d.actions.map((a) => el("li", { class: "action " + (a.severity || "") },
        el("div", { class: "row" }, tag(a.kind === "context" ? "context" : "priority " + a.priority,
          a.kind === "context" ? "info" : a.severity), el("b", {}, a.title)),
        el("p", { class: "mt0" }, a.text)))));
  }
  const causes = el("div", { class: "stack", "data-tour": "causes" }, el("h2", {}, "Likely causes, with evidence"));
  append(wrap, causes);
  if (!d.causes.length) append(causes, el("p", { class: "muted" }, "No cause stands out in the recorded data, so the exact cause is not known."));
  for (const c of d.causes) {
    append(causes, el("div", { class: "cause " + c.confidence },
      el("div", { class: "row spread" }, el("span", { class: "t" }, c.title),
        tag(c.confidence + " confidence", c.confidence === "high" ? "critical" : c.confidence === "medium" ? "warn" : "info")),
      el("p", { class: "muted mt0" }, c.explanation),
      el("div", { class: "ev" }, c.evidence.map((e) => el("span", {}, e.what + ": ", el("b", {}, evValue(e.value)),
        has(e.reference) ? " (" + (e.reference_kind || "compared with") + ": " + e.reference + ")" : "", " · block " + e.block,
        e.evidence_type ? el("i", { class: "etype " + e.evidence_type, title: etypeHelp[e.evidence_type] || "" }, " " + e.evidence_type) : null))),
      el("div", { class: "fix" }, el("b", {}, "Next step: "), c.fix)));
  }
  if ((d.context || []).length) {
    append(wrap, el("div", { class: "stack" }, el("h3", {}, "Around this drop (context, not a cause)"),
      d.context.map((c) => el("div", { class: "cause low" },
        el("div", { class: "row spread" }, el("span", { class: "t" }, c.title), tag("context", "info")),
        el("p", { class: "muted mt0" }, c.explanation),
        el("div", { class: "ev" }, c.evidence.map((e) => el("span", {}, e.what + ": ", el("b", {}, evValue(e.value)),
          has(e.reference) ? " (" + (e.reference_kind || "compared with") + ": " + e.reference + ")" : "", " · block " + e.block))),
        el("div", { class: "fix" }, el("b", {}, "Next step: "), c.fix)))));
  }
  const det = el("details", {}, el("summary", {}, "All findings (" + d.findings.length + ")"));
  for (const f of d.findings) {
    append(det, el("div", { class: "finding" },
      el("div", { class: "row" }, tag(f.severity, f.severity), el("b", {}, f.title)),
      el("div", { class: "ev" }, Object.entries(f.evidence).map(([k, v]) => el("span", {}, k + " ", el("b", {}, evValue(v))))),
      f.suggestion ? el("div", { class: "small muted" }, f.suggestion) : null));
  }
  if (!d.findings.length) append(det, el("p", { class: "ok" }, "No problems found."));
  append(wrap, el("h2", {}, "Evidence"), det, d.historical ? null : baselineBox(netuid, hotkey, d), shareBox(netuid, hotkey, d));
  return wrap;
}

// Links and reports of a diagnosis; the block link keeps showing the same moment.
function shareBox(netuid, hotkey, d) {
  const base = location.origin + location.pathname + "#/check/" + hotkey + "/" + netuid + "/diagnosis";
  const r = d.eviction_risk || {};
  const md = ["## Neuron Doctor diagnosis", "",
    "- Subnet " + netuid + ", UID " + d.uid + " (" + d.role + "), hotkey `" + hotkey + "`",
    "- Block " + d.block + ", data recorded " + fmt.time(d.historical ? d.historical.collected_at : d.data.collected_at || null),
    "- Operational health: " + d.operational_score + "/100",
    "- Eviction risk: " + r.level + (r.rank ? " (place " + r.rank + " of " + r.candidates + ")" : ""),
    "- " + d.headline, "",
    ...(d.causes.length ? ["### Likely causes", ...d.causes.map((c) => "- **" + c.title + "** (" + c.confidence + "): " + c.explanation)] : []),
    "", "Report at this block: " + base + "/" + d.block,
    "Engine: " + (d.engine_commit ? "commit " + d.engine_commit.slice(0, 7) : "version not recorded")].join("\n");
  const btn = (label, fn) => {
    const b = el("button", { class: "ghost small", type: "button" }, label);
    b.addEventListener("click", async () => {
      try { await fn(); b.textContent = "Done"; } catch (_) { b.textContent = "Could not copy"; }
      setTimeout(() => (b.textContent = label), 1600);
    });
    return b;
  };
  const copy = (t) => navigator.clipboard.writeText(t);
  const json = () => {
    const a = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: "application/json" })),
      download: "neuron-doctor-sn" + netuid + "-" + hotkey.slice(0, 8) + "-" + d.block + ".json" });
    a.click(); URL.revokeObjectURL(a.href);
  };
  return el("details", {}, el("summary", {}, "Share this diagnosis"),
    el("p", { class: "small muted" }, "The block link keeps showing this moment; the live link always shows the latest data."),
    el("div", { class: "row" }, btn("Copy live link", () => copy(base)), btn("Copy link at block " + d.block, () => copy(base + "/" + d.block)),
      btn("Copy Markdown report", () => copy(md)), btn("Download JSON", json)));
}

// Personal baseline: kept in this browser only, compared with the next check.
function baselineBox(netuid, hotkey, d) {
  // v2: operational health (eviction line left out). An older baseline saved the
  // overall score, which is not comparable, so it is set aside rather than compared.
  const key = "nd-baseline-v2:" + netuid + ":" + hotkey;
  const oldKey = "nd-baseline:" + netuid + ":" + hotkey;
  const box = el("details", { open: true });
  const now = { v: 2, at: Date.now(), op: has(d.operational_score) ? d.operational_score : null,
    risk: d.eviction_risk ? d.eviction_risk.level : null, rank: d.metrics.eviction_rank,
    emission: d.metrics.emission_rao, incentive: d.metrics.incentive, block: d.data.block };
  const cell = (v) => el("td", { class: "num" }, !has(v) ? "-" : typeof v === "string" ? v : +Number(v).toFixed(4));
  const render = () => {
    const saved = JSON.parse(localStorage.getItem(key) || "null");
    put(box, el("summary", {}, "Personal baseline"));
    if (!saved) {
      append(box, el("p", { class: "small muted" }, "Save this check before you change the miner, then come back to see what moved. It stays in this browser only."));
      if (localStorage.getItem(oldKey)) append(box, el("p", { class: "small muted" }, "A baseline saved before 24 December used the old overall score, which is not comparable with operational health, so it is not shown. Save a new one."));
    } else {
      append(box, el("p", { class: "small muted" }, "Saved " + new Date(saved.at).toLocaleString() + " at block " + saved.block + "."),
        el("div", { class: "scroll" }, el("table", {},
          el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", { class: "num" }, "Then"), el("th", { class: "num" }, "Now"))),
          el("tbody", {}, [["Operational health", saved.op, now.op], ["Eviction risk", saved.risk, now.risk], ["Place in line", saved.rank, now.rank],
            ["Emission (α per epoch)", has(saved.emission) ? saved.emission / 1e9 : null, has(now.emission) ? now.emission / 1e9 : null],
            ["Incentive", saved.incentive, now.incentive]].map(([n, a, b]) => el("tr", {}, el("td", {}, n), cell(a), cell(b)))))),
        el("p", { class: "small muted" }, "A change here includes whatever moved on the whole subnet; compare it with the subnet's miner emission pool above."));
    }
    append(box, el("div", { class: "row", style: null },
      el("button", { class: "ghost small", type: "button", onclick: () => { localStorage.setItem(key, JSON.stringify(now)); render(); } },
        saved ? "Replace baseline" : "Save baseline"),
      saved ? el("button", { class: "ghost small", type: "button", onclick: () => { localStorage.removeItem(key); render(); } }, "Forget it") : null),
      el("p", {}));
  };
  render();
  return box;
}

async function xrayView(netuid, hotkey, block) {
  const x = await api("xray/" + netuid + "/" + hotkey + (block ? "?block=" + block : ""));
  const pinned = block ? el("div", { class: "notice" }, el("b", {}, "Pinned to block " + x.block + (x.collected_at ? " (" + fmt.time(x.collected_at) + ")" : "") + ". "),
    "This is the case as recorded then, so the link keeps showing it. ",
    el("a", { href: "#/check/" + hotkey + "/" + netuid + "/xray" }, "Open the live X-Ray →")) : null;
  const wrap = el("div", { class: "stack" }, pinned || staleNote(x.data), el("div", { "data-tour": "xray", class: "verdict " + (x.validators.some((v) => v.status === "stopped") ? "critical" :
    x.validators.some((v) => v.status === "reduced") ? "warn" : "ok") }, el("b", {}, x.headline)));
  if (x.baseline_blocks) {
    const ago = (b) => (x.block - b) * 12 / 3600;
    const from = ago(x.baseline_blocks[1]), to = ago(x.baseline_blocks[0]);
    append(wrap, el("p", { class: "small muted" }, "Compared with " + fmt.hours(from) + " to " + fmt.hours(to) + (block ? " before it" : " ago") + " (blocks " +
      x.baseline_blocks[0] + "–" + x.baseline_blocks[1] + "), " + (block ? "pinned" : "now") + " = block " + x.block +
      ". Weight is the share of each validator's weights that goes to this miner."),
      to < 23 && !block ? el("p", { class: "notice" }, "Validator weights have been recorded only since 23 December 2026, so this compares with " +
        fmt.hours(to) + " ago at most, not a full day yet. It moves to a 24-hour comparison by itself once the history is there.") : null);
  }
  if (x.validators.length) {
    const max = Math.max(1e-9, ...x.validators.map((v) => Math.max(v.weight_before, v.weight_now)));
    const sevs = { stopped: "critical", reduced: "warn", new: "info", improved: "ok", normal: "" };
    append(wrap, el("div", { class: "scroll", "data-tour": "xray" }, el("table", { class: "xray-table" },
      el("thead", {}, el("tr", {}, el("th", {}, "Validator"), el("th", {}, "Weight earlier → now"), el("th", { class: "num" }, "Earlier"),
        el("th", { class: "num" }, "Now"), el("th", {}, "Status"), el("th", { class: "num" }, "Support earlier"), el("th", { class: "num" }, "Support now"), el("th", {}, "What the weights show"))),
      el("tbody", {}, x.validators.map((v) => el("tr", {},
        // On a phone each row becomes a small card; data-label names the figure there.
        el("td", { class: "x-who" }, "UID " + v.uid, el("div", { class: "mono faint small" }, fmt.short(v.hotkey))),
        el("td", { class: "x-bars", "data-label": "Weight, earlier (grey) and now (blue)" }, el("div", { class: "bars", title: "grey = earlier, blue = now" },
          el("div", { class: "bar then" }, el("i", { "data-w": v.weight_before / max })),
          el("div", { class: "bar" }, el("i", { "data-w": v.weight_now / max })))),
        el("td", { class: "num x-fig", "data-label": "Weight earlier" }, v.weight_before.toFixed(4)),
        el("td", { class: "num x-fig", "data-label": "Weight now" }, v.weight_now.toFixed(4)),
        el("td", { class: "x-status" }, tag(v.status, sevs[v.status])),
        el("td", { class: "num x-fig", "data-label": "Support earlier" }, fmt.pct(v.share_of_previous_weight)),
        el("td", { class: "num x-fig", "data-label": "Support now" }, fmt.pct(v.share_now, 1)),
        v.reason ? el("td", { class: "small muted x-why" }, v.reason) : el("td", { class: "x-why x-empty" })))))));
    append(wrap, concentrationBlock(x), lossSimulator(x));
  } else append(wrap, el("p", { class: "muted" }, "No validator weights recorded for this miner in the window."));
  if (x.commit_reveal) append(wrap, el("p", { class: "notice" }, "This subnet uses commit-reveal, so weights on chain lag the validators' current scores."));
  sizeBars(wrap);
  return wrap;
}
const concLevel = { high: "critical", moderate: "warn", low: "ok", none: "" };

function concentrationBlock(x) {
  const b = x.concentration_before || {}, n = x.concentration_now || {};
  const row = (label, f, fmtv) => el("tr", {}, el("td", {}, label), el("td", { class: "num" }, has(b[f]) ? fmtv(b[f]) : "-"),
    el("td", { class: "num" }, has(n[f]) ? fmtv(n[f]) : "-"));
  const num = (v) => String(v), pct = (v) => fmt.pct(v);
  return el("div", { class: "card" },
    el("div", { class: "row spread" }, el("h3", { class: "mt0" }, "How concentrated is the support?"),
      n.level && n.level !== "none" ? tag(n.level + " concentration", concLevel[n.level]) : null),
    el("p", { class: "small muted" }, n.top1 >= 0.5 ? "More than half of this miner's stake-weighted support comes from one validator, so a change in that validator's scoring would move it a lot." :
      "Support is each validator's weight on this miner times its stake. The effective count is 1 / HHI: eight validators giving equal support count as 8."),
    el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", { class: "num" }, "Earlier"), el("th", { class: "num" }, "Now"))),
      el("tbody", {}, row("Validators supporting it", "validators", num), row("Effective validators", "effective", num),
        row("Largest validator's share", "top1", pct), row("Top 3 share", "top3", pct), row("Top 5 share", "top5", pct),
        row("HHI", "hhi", num)))),
    x.subnet_concentration ? el("p", { class: "small" }, "On this subnet the median miner has " + x.subnet_concentration.median_effective +
      " effective validators and " + fmt.pct(x.subnet_concentration.median_top1) + " of its support from the largest one (" +
      x.subnet_concentration.miners + " miners)." + (has(n.effective) && n.effective < 0.7 * x.subnet_concentration.median_effective ?
      " This miner depends on fewer validators than most." : has(n.effective) && n.effective > 1.3 * x.subnet_concentration.median_effective ?
      " This miner's support is spread wider than most." : has(n.effective) ? " This miner is close to the usual level here." : "")) : null,
    el("p", { class: "small faint" }, "A statistical dependency, not a sign of anything wrong: many miners are scored mostly by the largest validators. " +
      "How validator weight turns into emission depends on the subnet's consensus, so this does not predict emission by itself."));
}

// What-if: some validators stop or cut their weight; how much of today's support is left.
function lossSimulator(x) {
  const vs = x.validators.filter((v) => v.share_now > 0).sort((a, b) => b.share_now - a.share_now);
  if (!vs.length) return null;
  const cut = el("select", { "aria-label": "Weight cut" }, [25, 50, 75, 100].map((c) => el("option", { value: c, selected: c === 100 ? "" : null }, c === 100 ? "stop scoring it" : "cut weight by " + c + "%")));
  const boxes = vs.map((v) => el("input", { type: "checkbox", "data-share": v.share_now, "aria-label": "Validator UID " + v.uid }));
  const out = el("div", { class: "kpi" });
  const update = () => {
    const f = +cut.value / 100;
    const lost = boxes.reduce((t, b) => t + (b.checked ? +b.dataset.share * f : 0), 0);
    put(out, el("b", {}, fmt.pct(Math.max(0, 1 - lost), 1)), el("span", {}, "of today's stake-weighted support left (" +
      boxes.filter((b) => b.checked).length + " validator" + (boxes.filter((b) => b.checked).length === 1 ? "" : "s") + " changed)"));
  };
  const preset = (k) => () => { boxes.forEach((b, i) => (b.checked = i < k)); cut.value = "100"; update(); };
  for (const b of boxes) b.addEventListener("change", update);
  cut.addEventListener("change", update);
  update();
  return el("div", { class: "card" }, el("h3", { class: "mt0" }, "What if validators stop scoring it?"),
    el("div", { class: "row" }, el("button", { class: "ghost small", type: "button", onclick: preset(1) }, "Largest stops"),
      el("button", { class: "ghost small", type: "button", onclick: preset(2) }, "Top 2 stop"),
      el("button", { class: "ghost small", type: "button", onclick: preset(3) }, "Top 3 stop"),
      el("button", { class: "ghost small", type: "button", onclick: preset(0) }, "Reset"),
      el("span", { class: "small" }, "Chosen validators:"), cut),
    el("div", { class: "grid g2" }, out,
      el("div", { class: "scroll" }, el("table", {}, el("tbody", {}, vs.slice(0, 12).map((v, i) => el("tr", {},
        el("td", {}, el("label", {}, boxes[i], " UID " + v.uid)), el("td", { class: "num" }, fmt.pct(v.share_now, 1)))))))),
    el("p", { class: "small faint" }, "Only the support that is directly measured. Losing a third of the weighted support does not mean losing a third of the emission: " +
      "the subnet's consensus decides that, so no emission, place in line or time left is predicted here."));
}

async function compareView(netuid, hotkey) {
  const input = el("input", { type: "text", placeholder: "Second hotkey on subnet " + netuid + " (optional)", class: "grow hk-input", spellcheck: "false", "aria-label": "Second hotkey" });
  const out = el("div", {});
  const run = async () => {
    const other = input.value.trim();
    if (other && !SS58.test(other)) { put(out, el("p", { class: "err" }, "That does not look like a public SS58 hotkey address.")); return; }
    put(out, el("p", { class: "muted skeleton" }, "Comparing…"));
    try { put(out, compareTable(await api("compare/" + netuid + "?a=" + hotkey + (other ? "&b=" + other : "")))); }
    catch (e) { put(out, el("p", { class: "err" }, e.message)); }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") run(); });
  run();
  return el("div", { class: "stack" },
    el("p", { class: "muted" }, "This neuron next to another one and next to groups of the same role on this subnet, all from the same snapshot."),
    el("div", { class: "row" }, input, el("button", { type: "button", onclick: run }, "Compare")), out);
}

function compareTable(c) {
  const g = c.groups;
  const cols = [["This neuron", c.a], ...(c.b ? [["UID " + c.b.uid, c.b]] : []), ["Subnet median", g.subnet_median],
    ["Top 10% by emission", g.top_10pct], ["Just outside the warning zone", g.just_outside_warning_zone]];
  const f4 = (v) => +Number(v).toPrecision(4);
  const rows = [["Operational health", "operational_score", String], ["Place in eviction line", "rank", String],
    ["Time left", "eta_hours", (v) => "≈ " + fmt.hours(v)], ["Emission (α/epoch)", "emission_alpha", f4], ["Incentive", "incentive", f4],
    ["Validators weighting it", "validators_weighting", String], ["Emission change, 24 h", "emission_change_pct_24h", (v) => fmt.sign(v)],
    ["Immunity left", "immunity_hours", (v) => (v > 0 ? fmt.hours(v) : "ended")], ["Registered", "registered_hours_ago", (v) => (v >= 48 ? fmt.n(v / 24) + " d" : fmt.hours(v)) + " ago"]];
  const cell = (o, k, fn) => el("td", { class: "num" }, o && has(o[k]) ? fn(o[k]) : "-");
  const eff = (o) => el("td", { class: "num" }, o && o.concentration && has(o.concentration.effective) ? String(o.concentration.effective) : o && o.concentration ? "-" : "");
  return el("div", { class: "stack" }, staleNote(c.data),
    c.different_roles ? el("p", { class: "notice" }, "The two neurons have different roles, so the groups follow the first one's role (" + c.role + ").") : null,
    el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, ""), cols.map(([n, o]) => el("th", { class: "num" }, n, o && has(o.count) ? el("div", { class: "faint small" }, o.count + " " + c.role + "s") : null)))),
      el("tbody", {}, [el("tr", {}, el("td", {}, "Eviction risk"), cols.map(([, o]) => el("td", { class: "num" }, o && o.eviction_risk ? o.eviction_risk : "")))],
        rows.map(([label, k, fn]) => el("tr", {}, el("td", {}, label), cols.map(([, o]) => cell(o, k, fn)))),
        el("tr", {}, el("td", {}, "Effective validators"), cols.map(([, o]) => eff(o)))))),
    el("p", { class: "small faint" }, "Groups are medians over neurons of the same role on subnet " + c.netuid + " at block " + c.block +
      ". The warning-zone group is the ten next in line after the last warned neuron. Values from different subnets are never mixed."));
}

// Registrations by weekday and hour, from the recorded snapshots.
function registrationHeatmap(r) {
  if (!r.hours || !r.hours.length) return el("p", { class: "muted" }, r.note || "No registrations recorded yet.");
  const range = el("select", { "aria-label": "Range" }, [["7", "last 7 days"], ["14", "last 14 days"], ["0", "all recorded"]].map(([v, t]) => el("option", { value: v }, t)));
  const zone = el("select", { "aria-label": "Time zone" }, [["utc", "UTC"], ["local", "your time"]].map(([v, t]) => el("option", { value: v }, t)));
  const stat = el("select", { "aria-label": "Measure" }, [["mean", "mean per observed hour"], ["sum", "total"]].map(([v, t]) => el("option", { value: v }, t)));
  const grid = el("div", {});
  const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const draw = () => {
    const keep = +range.value ? r.to - +range.value * 86400 : r.from;
    const sum = Array.from({ length: 7 }, () => Array(24).fill(0)), obs = Array.from({ length: 7 }, () => Array(24).fill(0));
    const bursts = Array.from({ length: 7 }, () => Array(24).fill(0));
    for (const h of r.hours) {
      if (h.t < keep) continue;
      const d = new Date(h.t * 1000);
      const wd = ((zone.value === "utc" ? d.getUTCDay() : d.getDay()) + 6) % 7, hr = zone.value === "utc" ? d.getUTCHours() : d.getHours();
      if (!h.observed) continue;
      obs[wd][hr] += 1; sum[wd][hr] += h.registrations; bursts[wd][hr] += h.burst ? 1 : 0;
    }
    const val = (d, h) => (stat.value === "sum" ? sum[d][h] : obs[d][h] ? sum[d][h] / obs[d][h] : null);
    let max = 0;
    for (let d = 0; d < 7; d++) for (let h = 0; h < 24; h++) max = Math.max(max, val(d, h) || 0);
    const t = el("table", { class: "heat" }, el("thead", {}, el("tr", {}, el("th", {}, ""), Array.from({ length: 24 }, (_, h) => el("th", {}, h % 3 ? "" : String(h).padStart(2, "0"))))),
      el("tbody", {}, days.map((name, d) => el("tr", {}, el("th", {}, name), Array.from({ length: 24 }, (_, h) => {
        const v = val(d, h);
        const tip = name + " " + String(h).padStart(2, "0") + ":00" + (zone.value === "utc" ? " UTC" : "") + " · " +
          (obs[d][h] ? sum[d][h] + " registrations in " + obs[d][h] + " observed hour" + (obs[d][h] === 1 ? "" : "s") +
            (bursts[d][h] ? " · " + bursts[d][h] + " burst" + (bursts[d][h] === 1 ? "" : "s") : "") : "not observed");
        return el("td", { class: v === null ? "none" : "", "data-heat": v === null ? "" : max ? v / max : 0, title: tip, "aria-label": tip },
          bursts[d][h] ? "•" : "");
      })))));
    put(grid, el("div", { class: "scroll" }, t));
    for (const c of t.querySelectorAll("[data-heat]")) if (c.dataset.heat !== "") c.style.setProperty("--heat", c.dataset.heat);
  };
  for (const s of [range, zone, stat]) s.addEventListener("change", draw);
  draw();
  return el("div", { class: "stack" },
    el("div", { class: "row" }, range, zone, stat),
    el("div", { class: "grid g4" }, kpi(fmt.int(r.registrations), "registrations seen in all " + fmt.n(r.total_hours / 24) + " recorded days"),
      kpi(fmt.n(r.mean_per_observed_hour), "per observed hour on average"),
      kpi(fmt.int(r.bursts), "burst hours (" + r.burst_threshold + "+ registrations, marked •)"),
      kpi(fmt.int(r.observed_hours) + " / " + fmt.int(r.total_hours), "hours observed", r.observed_hours < r.total_hours ? "warn" : "ok")),
    grid,
    el("p", { class: "small faint" }, r.method + " Striped cells were never observed. The time-left estimate still uses the last three days' average rate; this view does not change it."));
}

// Width set from JS (CSSOM), because the CSP does not allow inline style attributes.
function sizeBars(root) { for (const i of root.querySelectorAll("[data-w]")) i.style.width = Math.max(0, Math.min(1, +i.dataset.w)) * 100 + "%"; }

async function simView(netuid, hotkey, block) {
  const input = el("input", { type: "number", value: "15", min: "-99", max: "1000", step: "1", class: "num-input", id: "simchg" });
  const out = el("div", {});
  const run = async () => {
    put(out, el("p", { class: "muted skeleton" }, "Simulating…"));
    try {
      const s = await api("survival/" + netuid + "/" + hotkey + "?change=" + encodeURIComponent(input.value || 0) + (block ? "&block=" + block : ""));
      put(out, block ? el("div", { class: "notice" }, el("b", {}, "Pinned to block " + fmt.int(s.pinned_block) +
        (s.collected_at ? " (" + fmt.time(s.collected_at) + ")" : "") + ". "), "Every row is computed on that recorded snapshot. ",
        el("a", { href: "#/check/" + hotkey + "/" + netuid + "/simulator" }, "Simulate on the latest data →")) : staleNote(s.data),
        simTable(s));
    } catch (e) { put(out, el("p", { class: "err" }, e.message)); }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") run(); });
  const wrap = el("div", { class: "stack" },
    el("p", { class: "muted" }, "Where would this miner stand if its emission changed, or if registrations sped up? " +
      (block ? "Every row is computed on one recorded snapshot." : "Every row is computed on the latest snapshot.")),
    el("div", { class: "row" }, el("label", { for: "simchg" }, "Try an emission change of"), input, el("span", {}, "%"),
      el("button", { type: "button", onclick: run }, "Simulate")), out);
  run();
  return wrap;
}

function simTable(s) {
  const label = (x) => x.rate_change_pct ? "Registrations +" + x.rate_change_pct + "%" :
    x.emission_change_pct ? "Emission " + (x.emission_change_pct > 0 ? "+" : "") + x.emission_change_pct + "%" : "As it is now";
  const risk = (x) => !x.rank ? "" : has(x.eta_hours) && x.eta_hours <= 1 ? "critical" : x.rank <= 3 || (has(x.eta_hours) && x.eta_hours <= 2) ? "warn" : "ok";
  // Labels for estimates: the time left is an estimate at the current registration rate, not a certainty.
  const riskText = { critical: "high risk · est. < 1 h", warn: "inside the warning zone", ok: "outside the warning zone", "": "" };
  const target = (t) => t.emission_rao === null ? ["not possible", "fewer candidates than that"] :
    t.already ? ["already there", ""] :
    t.change_pct === null ? ["needs " + (t.emission_rao <= 1 ? "any emission above zero" : (t.emission_rao / 1e9).toFixed(4) + " α per epoch"), "it earns nothing now"] :
    [(t.change_pct < 0.1 ? "+<0.1%" : "+" + t.change_pct.toFixed(1) + "%") + " emission", (t.emission_rao / 1e9).toFixed(4) + " α per epoch"];
  return el("div", { class: "stack" },
    el("div", { class: "row", "data-tour": "sim" }, tag("hypothetical", "info"), el("span", { class: "small muted" },
      "What-if scenarios on the same snapshot: the other miners stay as they were. Not a forecast.")),
    rankLines(s),
    el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, "Scenario"), el("th", { class: "num" }, "Place in line"), el("th", { class: "num" }, "Time left"), el("th", {}, "Outlook"))),
      el("tbody", {}, s.scenarios.map((x) => el("tr", {}, el("td", {}, label(x)),
        el("td", { class: "num" }, x.rank ? x.rank + " / " + x.candidates : "-"),
        el("td", { class: "num" }, has(x.eta_hours) ? "≈ " + fmt.hours(x.eta_hours) : "-"),
        el("td", {}, risk(x) ? tag(riskText[risk(x)], risk(x)) : "")))))),
    el("h3", { class: "mt" }, "What it takes to leave the front of the line"),
    el("div", { class: "grid g3" }, s.targets.map((t) => {
      const [a, b] = target(t);
      return el("div", { class: "kpi" + (t.already ? " ok" : "") }, el("span", {}, "outside the first " + t.places),
        el("b", { class: "sm" }, a), b ? el("span", {}, b) : null);
    })),
    el("p", { class: "small faint" }, s.assumptions.join(" ") + " A simulation is a conditional estimate, not a promise."));
}

// Place in line for each emission scenario, on a log scale: left = next to go.
function rankLines(s) {
  const rows = s.scenarios.filter((x) => !x.rate_change_pct && x.rank);
  if (!rows.length) return null;
  const n = Math.max(...rows.map((x) => x.candidates || 1), 2);
  // A narrower drawing on phones keeps the labels at a readable size when it is scaled down.
  const narrow = window.innerWidth < 600;
  const W = narrow ? 390 : 560, L = narrow ? 116 : 118, R = narrow ? 36 : 54, rowH = 30, T = 22, H = T + rows.length * rowH + 8;
  const x = (r) => L + (Math.log(r) / Math.log(n)) * (W - L - R);
  const g = svg("svg", { viewBox: "0 0 " + W + " " + H, class: "chart", role: "img",
    "aria-label": "Place in the eviction line for each emission scenario" });
  append(g, svg("rect", { x: L, y: T - 6, width: x(3.5) - L, height: rows.length * rowH + 4, fill: "var(--warn)", "fill-opacity": 0.12 }));
  append(g, svg("text", { x: L + 4, y: T - 10, class: "tick" }, "warning zone"),
    svg("text", { x: W - R, y: T - 10, "text-anchor": "end", class: "tick" }, "place " + n + (narrow ? "" : " (back of the line)")));
  rows.forEach((r, k) => {
    const y = T + k * rowH + rowH / 2;
    const name = r.emission_change_pct ? "emission " + (r.emission_change_pct > 0 ? "+" : "") + r.emission_change_pct + "%" : "as recorded";
    append(g, svg("text", { x: L - 10, y: y + 4, "text-anchor": "end", class: "tick" }, name),
      svg("line", { x1: L, x2: W - R, y1: y, y2: y, stroke: "var(--line)" }),
      svg("circle", { cx: x(r.rank), cy: y, r: 6, fill: r.rank <= 3 ? "var(--bad)" : "var(--accent-2)" }),
      svg("text", { x: x(r.rank) + (x(r.rank) > W - R - 40 ? -10 : 10), y: y + 4, class: "tick",
        "text-anchor": x(r.rank) > W - R - 40 ? "end" : "start" }, String(r.rank)));
  });
  return el("div", { class: "card rank-lines", "data-tour": "sim" }, el("div", { class: "eyebrow" }, "Place in line by scenario"), g);
}

async function timelineView(netuid, hotkey) {
  const t = await api("timeline/" + netuid + "/" + hotkey);
  if (!t.events.length) return el("p", { class: "muted" }, "Nothing has changed for this hotkey in the last week of recording.");
  const sevOfKind = (k) => /left_eviction|recover|restor/.test(k) ? "ok" : /dereg|evict|lost|stopped|zero|drop/.test(k) ? "critical" : /immun|rank|warn|fell|down/.test(k) ? "warn" : /regist|gain|rose|up/.test(k) ? "ok" : "";
  const val = (v) => typeof v === "number" && !Number.isInteger(v) ? +v.toPrecision(4) : typeof v === "object" ? JSON.stringify(v) : v;
  const detail = (o) => Object.entries(o || {}).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => el("span", {}, k.replace(/_/g, " ") + " ", el("b", {}, String(val(v)))));
  return el("div", { class: "tl" }, [...t.events].reverse().map((e) => el("div", { class: "tl-item " + sevOfKind(e.kind) },
    el("div", { class: "row" }, el("b", {}, fmt.code(e.kind)), el("span", { class: "mono faint small" }, fmt.time(e.at) + " · block " + e.block)),
    el("div", { class: "ev" }, detail(e.detail)))));
}

// ---------------------------------------------------------------- replay
function replayMarks(r) {
  const frames = r.frames;
  const idx = (pred) => frames.findIndex(pred);
  const firstAt = (pred) => { const a = r.alerts.find(pred); return a ? { a, i: idx((f) => f.block >= a.block) } : null; };
  return {
    problem: firstAt((a) => a.kind === "open" && a.code !== "NOT_REGISTERED" && a.code !== "EVICTION_RISK"),
    warning: firstAt((a) => a.code === "EVICTION_RISK" && (a.kind === "open" || a.kind === "escalate")),
    critical: firstAt((a) => a.code === "EVICTION_RISK" && a.severity === "critical"),
    gone: (() => { const i = idx((f) => !f.registered); return i >= 0 ? { i, f: frames[i] } : null; })(),
  };
}

// Small static version of the rank chart for the home page.
function miniRank(r) {
  return rankChart(r, r.frames.length - 1, { mini: true });
}

function rankChart(r, at, opts = {}) {
  const frames = r.frames, marks = replayMarks(r);
  const W = 900, H = opts.mini ? 200 : 300, L = opts.mini ? 10 : 46, R = 12, T = 14, B = opts.mini ? 14 : 34;
  const ranks = frames.map((f) => f.rank || null);
  const maxR = Math.max(10, Math.min(80, Math.max(...ranks.filter(Boolean))));
  const x = (i) => L + (i / Math.max(1, frames.length - 1)) * (W - L - R);
  // Place 1 (next to go) at the top; log scale so the last places are readable.
  const ly = (v) => Math.log(Math.min(v, maxR));
  const y = (v) => T + (ly(v) / ly(maxR)) * (H - T - B);
  const s = svg("svg", { viewBox: "0 0 " + W + " " + H, class: "chart", role: "img",
    "aria-label": "Place in the eviction line over time. The top of the chart is place 1, next to be evicted." });
  // risk zones
  append(s, svg("rect", { x: L, width: W - L - R, y: T, height: y(1.5) - T, fill: "var(--bad)", "fill-opacity": .12 }));
  append(s, svg("rect", { x: L, width: W - L - R, y: y(1.5), height: y(3.5) - y(1.5), fill: "var(--warn)", "fill-opacity": .1 }));
  if (!opts.mini) {
    append(s, svg("text", { x: L + 8, y: T + 13 }, "critical zone (place 1)"));
    append(s, svg("text", { x: L + 8, y: y(1.5) + 14 }, "warning zone (places 2–3)"));
    for (const v of [1, 3, 10, 30, maxR].filter((v, k, a) => v <= maxR && a.indexOf(v) === k)) {
      append(s, svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "var(--line)" }));
      append(s, svg("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end", class: "tick" }, v === maxR && maxR >= 80 ? maxR + "+" : String(v)));
    }
    append(s, svg("text", { x: 4, y: T + 2, class: "tick", "dominant-baseline": "hanging" }, ""));
    const step = Math.max(1, Math.floor(frames.length / 6));
    for (let i = 0; i < frames.length; i += step) {
      const edge = i === 0 ? "start" : i + step >= frames.length ? "end" : "middle";
      append(s, svg("text", { x: x(i), y: H - 12, "text-anchor": edge, class: "tick" }, fmt.hm(frames[i].at)));
    }
  }
  // the line, coloured by zone
  let d = "";
  ranks.forEach((v, i) => { if (v) d += (d && ranks[i - 1] ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1); });
  append(s, svg("path", { d, fill: "none", stroke: "var(--accent-2)", "stroke-width": opts.mini ? 2.5 : 2.2, "stroke-linejoin": "round" }));
  // milestones
  const mark = (m, color, label, row) => {
    if (!m || m.i < 0) return;
    append(s, svg("line", { x1: x(m.i), x2: x(m.i), y1: T, y2: H - B, stroke: color, "stroke-width": 1.5, "stroke-dasharray": "3 3" }));
    if (opts.mini) return;
    const right = x(m.i) > W * 0.7;
    append(s, svg("text", { x: x(m.i) + (right ? -8 : 8), y: y(3.5) + 18 + row * 16, fill: color, class: "lbl",
      "text-anchor": right ? "end" : "start" }, label));
  };
  mark(marks.problem, "var(--accent-2)", "first problem", 3);
  mark(marks.warning, "var(--warn)", "eviction warning", 2);
  mark(marks.critical, "var(--bad)", "critical", 1);
  mark(marks.gone, "var(--fg)", "deregistered", 0);
  if (!opts.mini) {
    append(s, svg("line", { x1: x(at), x2: x(at), y1: T, y2: H - B, stroke: "var(--accent)", "stroke-width": 2 }));
    const f = frames[at];
    if (f.rank) append(s, svg("circle", { cx: x(at), cy: y(f.rank), r: 5, fill: "var(--accent)", stroke: "var(--bg)", "stroke-width": 2 }));
  }
  s.dataset.left = L; s.dataset.right = R; s.dataset.width = W;
  return s;
}

async function replay(opts = {}) {
  busy("Loading the recorded incident…");
  let r;
  try { r = await api("replay"); } catch (e) { fail(e); return; }
  const frames = r.frames, marks = replayMarks(r), sum = r.summary || {};
  const slider = el("input", { type: "range", min: 0, max: frames.length - 1, value: 0, "aria-label": "Snapshot" });
  const playBtn = el("button", { type: "button" }, "▶ Play");
  const speeds = [1, 2, 5, 10];
  let speed = 2;
  const seg = el("div", { class: "seg", role: "group", "aria-label": "Playback speed" });
  for (const sp of speeds) {
    append(seg, el("button", { type: "button", "aria-pressed": String(sp === speed), onclick: (e) => {
      speed = sp; for (const b of seg.children) b.setAttribute("aria-pressed", String(b === e.currentTarget));
      if (timer) { stop(); start(); }
    } }, sp + "×"));
  }
  const chartWrap = el("div", { class: "chart-wrap card" });
  const tip = el("div", { class: "tip", hidden: true });
  const panel = el("div", { class: "stack" });
  let timer = null;
  const goneAt = marks.gone ? marks.gone.f.at : null;
  const lastIn = marks.gone ? frames[marks.gone.i - 1] : null;

  const draw = () => {
    const i = +slider.value, f = frames[i];
    const sent = r.alerts.filter((a) => a.block <= f.block);
    put(chartWrap, rankChart(r, i), tip,
      el("div", { class: "legend" },
        el("span", {}, el("i", { class: "sw", "data-c": "accent-2" }), "place in line (log scale, top = next to go)"),
        el("span", {}, el("i", { class: "sw", "data-c": "warn" }), "eviction warning"),
        el("span", {}, el("i", { class: "sw", "data-c": "bad" }), "critical"),
        el("span", {}, "hover the chart for any snapshot, click to jump")));
    colorSwatches(chartWrap);
    hookChart(chartWrap.querySelector("svg"), tip, frames, (k) => { slider.value = k; draw(); });
    // honest ETA check: what the tool estimated vs when it actually went
    const actual = goneAt && f.registered && lastIn ? [Math.max(0, (lastIn.at - f.at) / 3600), (goneAt - f.at) / 3600] : null;
    put(panel,
      el("p", { class: "mono faint small" }, fmt.time(f.at) + " · block " + f.block + " · snapshot " + (i + 1) + " of " + frames.length),
      f.registered ? null : resultCard(r, marks, () => { slider.value = 0; draw(); }),
      !f.registered ? null : el("div", { class: "diag" },
        el("div", { class: "card" }, gauge(has(f.operational_score) ? f.operational_score : f.score, "operational health"),
          has(f.risk) ? el("div", { class: "risk-line " + f.risk }, "eviction risk ", el("b", {}, f.risk)) : null),
        el("div", { class: "grid g3" },
          kpi(f.rank ? f.rank + " / " + f.candidates : f.registered ? "immune" : "-", "place in line",
            f.rank === 1 ? "critical" : f.rank && f.rank <= 3 ? "warn" : ""),
          kpi(has(f.eta_hours) ? "≈ " + fmt.hours(f.eta_hours) : "-", "estimated time left"),
          kpi(actual ? fmt.range(actual[0], actual[1]) : "-", "time it actually had left"),
          kpi(has(f.validators_weighting) ? f.validators_weighting : "-", "validators weighting it", f.validators_weighting === 0 ? "critical" : ""),
          kpi(has(f.emission_alpha) ? f.emission_alpha.toFixed(4) : "-", "emission, α per epoch"),
          kpi(sent.length, "alerts sent so far"))),
      el("h3", { class: "mt" }, "Alert log"),
      sent.length ? el("ul", { class: "log card" }, sent.map((a) => el("li", {},
        el("span", { class: "when" }, fmt.time(a.at)), tag(a.kind === "escalate" ? "escalated" : a.kind, a.severity),
        el("span", {}, a.title)))) : el("p", { class: "muted small" }, "No alert yet at this point."));
  };
  const step = () => {
    if (+slider.value >= frames.length - 1) { stop(); return; }
    slider.value = +slider.value + 1; draw();
  };
  const start = () => { timer = setInterval(step, 400 / speed); playBtn.textContent = "❚❚ Pause"; };
  const stop = () => { clearInterval(timer); timer = null; playBtn.textContent = "▶ Play"; };
  slider.addEventListener("input", draw);
  playBtn.addEventListener("click", () => {
    if (timer) { stop(); return; }
    if (+slider.value >= frames.length - 1) slider.value = 0;
    start();
  });
  const jump = (m, label) => m && m.i >= 0 ? el("button", { class: "ghost small", type: "button",
    onclick: () => { stop(); slider.value = m.i; draw(); } }, label) : null;
  put(app,
    el("div", { class: "eyebrow" }, "Recorded on mainnet · subnet " + r.netuid),
    el("h1", { class: "page" }, "Watch a real eviction"),
    el("p", { class: "lead" }, "A real miner on subnet " + r.netuid + ", from two days before it was deregistered. Each of the " +
      frames.length + " frames is a snapshot of public chain data, about 20 minutes apart, up to the first one without it; " +
      "the alerts are what the live alert engine sends when the same snapshots are fed through it."),
    el("p", { class: "mono faint small" }, "hotkey " + r.hotkey),
    el("div", { class: "player" }, playBtn, seg, slider),
    el("div", { class: "row" }, el("span", { class: "muted small" }, "Jump to:"), jump(marks.problem, "First problem"),
      ...(marks.warning && marks.critical && marks.warning.i === marks.critical.i
        ? [jump(marks.warning, "First warning · critical")]
        : [jump(marks.warning, "First warning"), jump(marks.critical, "Critical warning")]),
      jump(marks.gone, "Deregistration")),
    el("div", { class: "mt" }, chartWrap), el("div", { class: "mt" }, panel),
    el("p", { class: "small faint mt" }, "This is the demo dataset from the demo-data release" +
      (r.notes.snapshots ? " (" + r.notes.snapshots + " snapshots, blocks " + r.notes.first_block + "–" + r.notes.last_block + ")" : "") +
      ". Download it or rebuild it from public chain data with the demo-dataset workflow, and run it locally with neuron-doctor demo."));
  if (opts.at === "end" && marks.gone) slider.value = marks.gone.i;
  draw();
}

function resultCard(r, marks, again) {
  const s = r.summary || {};
  const lead = s.warning_lead_hours;
  const reached = [
    marks.problem ? "Problem found: " + fmt.code(marks.problem.a.code) + ", " + fmt.hours(s.first_problem_lead_hours) + " before the end" : null,
    marks.warning ? "Eviction risk identified at " + fmt.time(marks.warning.a.at) : null,
    marks.critical ? "Critical warning sent at " + fmt.time(marks.critical.a.at) : null,
    marks.gone ? "Deregistration confirmed at " + fmt.time(marks.gone.f.at) : null,
  ].filter(Boolean);
  const est = marks.warning ? r.frames[marks.warning.i] : null;
  return el("div", { class: "result", "data-tour": "replay" },
    el("div", { class: "row" }, tag("miner deregistered", "critical")),
    lead ? el("div", { class: "big mt" }, fmt.hours(lead[0]) + " – " + fmt.hours(lead[1])) : null,
    lead ? el("p", { class: "muted" }, "of advance warning. The range is there because snapshots are 20 minutes apart: the miner was last seen " +
      fmt.hours(lead[0]) + " after the warning and was gone " + fmt.hours(lead[1]) + " after it.") : null,
    el("ul", { class: "checks" }, reached.map((t) => el("li", {}, t))),
    est && has(est.eta_hours) && lead ? el("p", { class: "small muted" }, "Honest note: at the first warning the estimated time left was ≈ " +
      fmt.hours(est.eta_hours) + "; the miner actually lasted " + fmt.hours(lead[0]) + "–" + fmt.hours(lead[1]) + ". The warning was right, the clock was early, " +
      "because registrations arrive in bursts.") : null,
    el("div", { class: "row" }, el("button", { type: "button", class: "ghost", onclick: again }, "↺ Replay again"),
      el("a", { class: "btn", href: "#/" }, "Try a live miner")));
}

function colorSwatches(root) { for (const i of root.querySelectorAll("[data-c]")) i.style.background = "var(--" + i.dataset.c + ")"; }

function hookChart(s, tip, frames, onPick) {
  if (!s) return;
  const L = +s.dataset.left, R = +s.dataset.right, W = +s.dataset.width;
  const indexAt = (ev) => {
    const box = s.getBoundingClientRect();
    const px = ((ev.clientX - box.left) / box.width) * W;
    return Math.round(Math.max(0, Math.min(1, (px - L) / (W - L - R))) * (frames.length - 1));
  };
  s.addEventListener("mousemove", (ev) => {
    const k = indexAt(ev), f = frames[k], box = s.getBoundingClientRect(), wrapBox = s.parentElement.getBoundingClientRect();
    put(tip, el("div", { class: "faint" }, fmt.time(f.at)),
      el("div", {}, "place ", el("b", {}, f.rank ? f.rank + "/" + f.candidates : f.registered ? "immune" : "gone")),
      el("div", {}, "risk ", el("b", {}, f.registered && has(f.risk) ? f.risk : "-"), " · ETA ", el("b", {}, has(f.eta_hours) ? fmt.hours(f.eta_hours) : "-")));
    tip.hidden = false;
    const left = ev.clientX - wrapBox.left + 14;
    tip.style.left = Math.min(left, wrapBox.width - 170) + "px";
    tip.style.top = (ev.clientY - wrapBox.top + 14) + "px";
    void box;
  });
  s.addEventListener("mouseleave", () => { tip.hidden = true; });
  s.addEventListener("click", (ev) => onPick(indexAt(ev)));
}

// ---------------------------------------------------------------- address and portfolio
// The address decides nothing by its format: the recorded snapshots say whether
// it is a hotkey, a coldkey, or both.
async function address(addr) {
  if (!SS58.test(addr)) { fail(new Error("That does not look like a public SS58 address.")); return; }
  busy("Looking this address up on the recorded subnets…");
  let l;
  try { l = await api("lookup/" + addr); } catch (e) { fail(e); return; }
  if (l.kind === "hotkey") { location.replace("#/check/" + addr); return; }
  if (l.kind === "coldkey") { location.replace("#/portfolio/" + addr); return; }
  if (l.kind === "both") {
    put(app, el("h1", { class: "page" }, "This address is both a hotkey and a coldkey"),
      el("p", { class: "lead" }, "It is registered as a hotkey on " + l.as_hotkey.map((h) => "SN" + h.netuid).join(", ") +
        ", and it owns " + l.as_coldkey.length + " neuron" + (l.as_coldkey.length === 1 ? "" : "s") + " as a coldkey."),
      el("div", { class: "row" }, el("a", { class: "btn", href: "#/check/" + addr }, "Diagnose the hotkey"),
        el("a", { class: "btn ghost", href: "#/portfolio/" + addr }, "Open the coldkey's portfolio")));
    return;
  }
  put(app, el("h1", { class: "page" }, "Not found on a monitored subnet"),
    el("p", { class: "lead" }, "No neuron on subnets " + l.subnets_searched.join(", ") + " has this address as its hotkey or its coldkey right now. " +
      "Only these subnets are recorded."),
    el("div", { class: "row" }, el("a", { class: "btn ghost", href: "#/" }, "Back"), el("a", { class: "btn ghost", href: "#/replay" }, "Watch a real eviction")));
}

async function portfolioPage(coldkey) {
  busy("Checking every neuron this coldkey owns…");
  let p;
  try { p = await api("portfolio/" + coldkey); } catch (e) { fail(e); return; }
  const s = p.summary;
  const riskSev = { critical: "critical", warn: "warn", watch: "warn", low: "ok", immune: "ok", none: "" };
  const riskText = { critical: "critical", warn: "at risk", watch: "watch", low: "low", immune: "immune", none: "-" };
  const filters = { all: () => true, critical: (r) => r.eviction_risk === "critical", risk: (r) => ["critical", "warn", "watch"].includes(r.eviction_risk),
    miners: (r) => r.role === "miner", validators: (r) => r.role === "validator" };
  const body = el("tbody", {});
  const draw = (key) => {
    for (const b of seg.children) b.setAttribute("aria-pressed", String(b.dataset.key === key));
    put(body, p.neurons.filter(filters[key]).map((r) => el("tr", {},
      el("td", {}, el("a", { href: "#/subnet/" + r.netuid }, "SN" + r.netuid)), el("td", { class: "num" }, r.uid),
      el("td", {}, el("span", { class: "mono small" }, fmt.short(r.hotkey))), el("td", {}, r.role),
      el("td", { class: "num" }, r.operational_score), el("td", {}, riskTag(r, riskText, riskSev)),
      el("td", { class: "num" }, r.rank ? r.rank + "/" + r.candidates : "-"), el("td", { class: "num" }, has(r.eta_hours) ? fmt.hours(r.eta_hours) : "-"),
      el("td", { class: "num" }, r.immunity_hours > 0 ? fmt.hours(r.immunity_hours) : "-"),
      el("td", { class: "num" }, fmt.sign(r.emission_change_pct_24h)), el("td", { class: "num" }, has(r.validators_weighting) ? r.validators_weighting : "-"),
      el("td", {}, r.data_status === "fresh" ? "" : tag(r.data_status, r.data_status === "stale" ? "critical" : "warn")),
      el("td", {}, el("a", { href: "#/check/" + r.hotkey + "/" + r.netuid }, "Diagnose →")))));
  };
  const seg = el("div", { class: "seg", role: "group", "aria-label": "Filter" },
    [["all", "All"], ["critical", "Critical"], ["risk", "At risk"], ["miners", "Miners"], ["validators", "Validators"]].map(([k, t]) =>
      el("button", { type: "button", "data-key": k, onclick: () => draw(k) }, t)));
  put(app,
    el("div", { class: "eyebrow" }, "Coldkey portfolio"),
    el("h1", { class: "page" }, s.neurons + " neuron" + (s.neurons === 1 ? "" : "s") + " on " + s.subnets + " subnet" + (s.subnets === 1 ? "" : "s")),
    el("div", { class: "row" }, el("span", { class: "hk" }, coldkey)),
    el("div", { class: "grid g4 mt" }, kpi(fmt.int(s.critical), "critical: next in line", s.critical ? "critical" : ""),
      kpi(fmt.int(s.at_risk), "at risk or watch", s.at_risk ? "warn" : ""), kpi(fmt.int(s.healthy), "low risk or immune", "ok"),
      kpi(fmt.int(s.miners) + " / " + fmt.int(s.validators), "miners / validators")),
    el("div", { class: "row mt" }, seg, el("a", { class: "btn ghost small", href: "/api/portfolio/" + coldkey + ".csv" }, "Download CSV")),
    el("div", { class: "scroll mt" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Subnet", "UID", "Hotkey", "Role", "Health", "Eviction risk", "Place", "Time left", "Immunity", "Emission 24 h", "Validators", "Data", ""].map((t, k) =>
        el("th", { class: [1, 4, 6, 7, 8, 9, 10].includes(k) ? "num" : "" }, t)))), body)),
    el("p", { class: "small faint mt" }, "Most at risk first. Health is operational health; the eviction risk is the place in line, judged apart. " +
      p.note + " Recorded subnets: " + p.subnets_searched.join(", ") + "."));
  draw("all");
}

// ---------------------------------------------------------------- status
async function statusPage() {
  busy("Checking the recorded data…");
  let h;
  try { h = await api("health"); } catch (e) { fail(e); return; }
  const label = { operational: "Operational", delayed: "Delayed", degraded: "Degraded", offline: "Offline", unknown: "Unknown" };
  const sev = { operational: "ok", delayed: "warn", degraded: "warn", offline: "critical", unknown: "" };
  const subSev = { fresh: "ok", delayed: "warn", stale: "critical" };
  put(app,
    el("div", { class: "eyebrow" }, "Data status"),
    el("h1", { class: "page" }, label[h.data] || h.data),
    el("p", { class: "lead" }, "The API is answering. Below is how fresh the recorded chain data is on each subnet. A subnet is delayed after 2.5 of its " +
      "usual snapshot intervals without a new snapshot, and stale after 6; diagnoses on stale data say so."),
    el("div", { class: "grid g4" }, kpi(fmt.int(h.subnets_fresh), "subnets fresh", "ok"), kpi(fmt.int(h.subnets_delayed), "delayed", h.subnets_delayed ? "warn" : ""),
      kpi(fmt.int(h.subnets_stale), "stale", h.subnets_stale ? "critical" : ""), kpi(label[h.data] || h.data, "overall", sev[h.data])),
    el("div", { class: "scroll mt" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Subnet", "Latest block", "Last snapshot", "Usual interval", "Snapshots, last 24 h", "Status"].map((t, k) =>
        el("th", { class: k ? "num" : "" }, t)))),
      el("tbody", {}, (h.per_subnet || []).map((s) => el("tr", {},
        el("td", {}, el("a", { href: "#/subnet/" + s.netuid }, "SN" + s.netuid), " ", el("span", { class: "muted" }, s.name || "")),
        el("td", { class: "num" }, fmt.int(s.block)), el("td", { class: "num" }, fmt.ago(s.age_minutes)),
        el("td", { class: "num" }, Math.round(s.interval_minutes) + " min"), el("td", { class: "num" }, fmt.pct(s.coverage_24h)),
        el("td", { class: "num" }, tag(s.status, subSev[s.status]))))))),
    el("p", { class: "small faint mt" }, "Machine-readable: ", el("a", { href: "/api/health" }, "/api/health"), "."));
}

// ---------------------------------------------------------------- on demand
// One live snapshot of a subnet the collector does not record. Shows only what
// one snapshot supports and says what it cannot; recorded subnets point to the
// regular pages (continuous monitoring).
async function onDemandPage(netuid, hotkey) {
  const nIn = el("input", { type: "number", min: "1", max: "1023", placeholder: "Subnet, e.g. 9", value: netuid || "", "aria-label": "Subnet number" });
  const hIn = el("input", { type: "text", placeholder: "Hotkey (optional)", value: hotkey || "", "aria-label": "Hotkey", autocomplete: "off", spellcheck: "false" });
  const msg = el("p", { class: "err small", role: "alert" });
  const go = (e) => {
    e.preventDefault();
    const n = parseInt(nIn.value, 10), h = hIn.value.trim();
    if (!(n > 0 && n < 1024)) { msg.textContent = "Enter a subnet number from 1 to 1023."; return; }
    if (h && !SS58.test(h)) { msg.textContent = "That does not look like a public SS58 address."; return; }
    location.hash = "#/ondemand/" + n + (h ? "/" + h : "");
  };
  const head = [
    el("div", { class: "eyebrow" }, "On-demand diagnosis"),
    el("h1", { class: "page" }, "Any other subnet, read live"),
    el("p", { class: "lead" }, "One snapshot read from the chain when you ask: the eviction line and your place in it. " +
      "Subnets the collector records (continuous monitoring) have history, alerts and accuracy figures; this view has none of those."),
    el("form", { class: "search", onsubmit: go }, nIn, hIn, el("button", { type: "submit" }, "Read now →")), msg];
  if (!netuid) {
    put(app, ...head, el("p", { class: "small faint" }, "Each subnet is read at most once every 20 minutes and at most 20 new reads an hour in all, " +
      "so the collector keeps the chain to itself when it runs. Nothing read here goes into the recorded history."));
    return;
  }
  put(app, ...head, el("p", { class: "muted skeleton" }, "Reading subnet " + netuid + " from the chain…"));
  let d;
  try { d = await api("ondemand/" + encodeURIComponent(netuid) + (hotkey ? "?hotkey=" + encodeURIComponent(hotkey) : "")); }
  catch (e) { put(app, ...head, el("div", { class: "card mt" }, el("b", {}, "No answer right now"), el("p", {}, String(e.message || e)))); return; }
  if (d.mode === "Continuous monitoring") {
    put(app, ...head, el("div", { class: "card mt" }, el("b", {}, "Continuous monitoring"), el("p", {}, d.message),
      el("a", { class: "btn", href: d.page }, hotkey ? "Open the full diagnosis →" : "Open the subnet page →")));
    return;
  }
  const s = d.subnet, h = d.hotkey;
  const parts = [...head,
    el("p", { class: "small" }, tag("On-demand diagnosis", "warn"), " Subnet " + d.netuid + (d.name ? " (" + d.name + ")" : "") + " at block " + fmt.int(d.block) +
      ", read " + fmt.ago(d.age_minutes) + (d.from_cache ? " (the same snapshot as an earlier question)" : "") + ". " + d.coverage.charAt(0).toUpperCase() + d.coverage.slice(1) + "."),
    el("div", { class: "grid g4" }, kpi(fmt.int(s.eviction_candidates), "in the eviction line"), kpi(fmt.int(s.immune), "immune now"),
      kpi(fmt.int(s.miners_with_zero_incentive), "miners with zero incentive", s.miners_with_zero_incentive ? "warn" : ""), kpi(s.full ? "full" : "not full", fmt.int(s.neurons) + " neurons"))];
  if (h && !h.registered) parts.push(el("div", { class: "card mt" }, el("b", {}, fmt.short(h.hotkey)), el("p", {}, h.note)));
  else if (h) {
    const where = h.place_in_line ? "Number " + h.place_in_line + " of " + h.eviction_candidates + " in the eviction line now."
      : h.immunity_blocks_left > 0 ? "Immune for about " + h.immunity_hours_left + " h" + (h.place_when_immunity_ends ? "; then it would be number " + h.place_when_immunity_ends +
        " of " + h.candidates_when_immunity_ends + " in line if emissions stayed as they are." : ".")
      : h.owner_protected ? "Protected as one of the subnet owner's UIDs." : "Not in the eviction line.";
    parts.push(el("div", { class: "card mt" }, el("h3", {}, "UID " + h.uid + " · " + fmt.short(h.hotkey)), el("p", {}, where),
      el("p", { class: "small muted" }, "Incentive " + fmt.n(h.incentive, 4) + " · emission " + fmt.n(h.emission_alpha, 4) + " alpha · " +
        (has(h.validators_weighting) ? h.validators_weighting + " validators weighting it" : "validator weights not read")),
      h.findings.length ? el("ul", { class: "small" }, h.findings.map((f) => el("li", {}, tag(f.severity, f.severity === "critical" ? "critical" : f.severity === "warn" ? "warn" : ""), " ", f.title))) : null));
  }
  parts.push(el("h2", {}, "Next in line"),
    el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Place", "UID", "Hotkey", "Emission (alpha)", "Registered"].map((t, k) => el("th", { class: k > 2 ? "num" : "" }, t)))),
      el("tbody", {}, d.line.map((r) => el("tr", {}, el("td", {}, r.place), el("td", {}, r.uid), el("td", {}, fmt.short(r.hotkey)),
        el("td", { class: "num" }, fmt.n(r.emission_alpha, 4)), el("td", { class: "num" }, r.registered_days_ago + " days ago")))))),
    el("p", { class: "small muted mt" }, "Not shown from one snapshot: " + d.not_shown.join("; ") + "."),
    el("p", { class: "small faint" }, "Machine-readable: ", el("a", { href: "/api/ondemand/" + d.netuid + (hotkey ? "?hotkey=" + encodeURIComponent(hotkey) : "") }, "/api/ondemand/" + d.netuid), "."));
  put(app, ...parts);
}

// ---------------------------------------------------------------- explore
// Every feature with a real example, opened in the existing views. Nothing here
// computes anything new: the examples come from /api/explore.
function wrapped(block) { block.classList.add("wrap"); return block; }

async function explorePage() {
  // Draw every card at once and fill in the live examples when they arrive, so
  // the page never sits blank on a slow connection.
  const hash = location.hash;
  renderExplore({}, [], null, true);
  let ex, subs, acc;
  try { [ex, subs, acc] = await Promise.all([api("explore"), api("subnets").catch(() => []), api("accuracy").catch(() => null)]); }
  catch (e) { if (location.hash === hash) fail(e); return; }
  if (location.hash === hash) renderExplore(ex, subs, acc, false);
}

function renderExplore(ex, subs, acc, loading) {
  const chk = (p, view, extra) => p ? "#/check/" + p.hotkey + "/" + p.netuid + (view ? "/" + view : "") + (extra ? "/" + extra : "") : null;
  const where = (p, more) => p ? "SN" + p.netuid + (p.name ? " " + p.name : "") + (has(p.uid) ? " · UID " + p.uid : "") + (more ? " · " + more : "") : null;
  const card = (title, q, text, href, example, fallback) => el("div", { class: "card feature" },
    el("b", {}, title), el("i", {}, q), el("span", { class: "muted small" }, text),
    example ? el("span", { class: "small mono" }, example)
      : el("span", { class: "small faint" + (loading ? " skeleton" : "") }, loading ? "Finding a live example…" : fallback || "No live example right now."),
    href ? el("a", { class: "btn small", href }, "Open →") : null);
  const crit = ex.critical || ex.at_risk;
  const measured = new Set(ex.measured_subnets || []);
  const group = (title, cards) => [el("h2", {}, title), el("div", { class: "grid g3" }, cards)];
  put(app,
    el("div", { class: "eyebrow" }, "Live mainnet data"),
    el("h1", { class: "page" }, "Explore Neuron Doctor"),
    el("p", { class: "lead" }, "Every feature, each with a real example picked from the latest snapshots. Each card opens the real view. " +
      "Examples change as the chain moves."),
    el("div", { class: "row" }, el("a", { class: "btn", href: "#/tour" }, "▶ Take a 75-second tour"),
      el("span", { class: "small muted" }, "Prefer a guided path? The tour uses fixed, recorded cases.")),
    group("Is my miner in trouble?", [
      card("Diagnosis", "Where does it stand, and what should I do?", "Health, place in the eviction line, time left, likely causes with on-chain evidence.",
        crit ? chk(crit) : loading ? null : "#/replay", crit ? where(crit, crit.rank ? "place " + crit.rank + " of " + crit.candidates : "") : null,
        "No miner is in the warning zone right now; open the recorded incident instead."),
      card("Early warning", "Is a warning coming?", "The first reading of an eviction warning, shown on the web before the second reading confirms it.",
        chk(ex.early_warning), ex.early_warning ? where(ex.early_warning) : null, "No unconfirmed warning on any subnet right now; see the at-risk diagnosis."),
      card("Survival simulator", "How much do I need to improve?", "Place in line and time left if emission or the registration rate changed.",
        chk(ex.at_risk || crit, "simulator"), where(ex.at_risk || crit)),
      card("A healthy miner", "What does fine look like?", "The same diagnosis for a miner far back in the line with nothing wrong.",
        chk(ex.healthy), where(ex.healthy))]),
    group("Why did it change?", [
      card("Validator X-Ray", "Who stopped scoring me?", "Which validators stopped scoring the miner, cut its weight or raised it, against the recorded weights of up to a day earlier.",
        chk(ex.validator_stopped, "xray"), ex.validator_stopped ? where(ex.validator_stopped, "validator " + fmt.short(ex.validator_stopped.validator) + " stopped") : null),
      card("Compare", "How do I compare with others?", "The miner next to the subnet median, the top 10% and the miners just outside the warning zone.",
        chk(ex.at_risk || ex.healthy, "compare"), where(ex.at_risk || ex.healthy)),
      card("Timeline", "What happened, in order?", "Registration, immunity, drops, warnings and the eviction, with gaps in the data marked.",
        chk(ex.evicted, "timeline"), ex.evicted ? where(ex.evicted, "evicted in the last day") : null)]),
    group("What happened before?", [
      card("Diagnosis at a past block", "What did it look like then?", "The diagnosis as it was at the last block the miner was registered; the link can be shared.",
        ex.evicted ? chk(ex.evicted, "diagnosis", ex.evicted.last_block) : null, ex.evicted ? where(ex.evicted, "block " + ex.evicted.last_block) : null),
      card("Real incident replay", "Could it have been seen coming?", "A real eviction, snapshot by snapshot, with the alerts the engine sent along the way.",
        "#/replay", "recorded mainnet incident"),
      card("Accuracy", "How far can I trust it?", "Every recorded eviction replayed, the frozen prospective test, and the root cause check.",
        "#/accuracy", acc && acc.totals ? fmt.pct(acc.totals.recall, 1) + " of " + fmt.int(acc.totals.scored) + " eligible evictions warned in advance (replay" +
          (acc.totals.observed ? "; " + fmt.int(acc.totals.observed) + " observed" : "") + ")" : null)]),
    group("Whole subnet and owner", [
      card("Coldkey portfolio", "How are all my miners doing?", "Every hotkey a coldkey owns on the recorded subnets, most at risk first.",
        ex.coldkey ? "#/portfolio/" + ex.coldkey.coldkey : null, ex.coldkey ? where(ex.coldkey, ex.coldkey.hotkeys_here + " hotkeys") : null),
      card("Data freshness", "Is the data up to date?", "When each subnet was last read, and any gaps.", "#/status", subs.length ? subs.length + " subnets recorded" : null),
      card("Any other subnet", "Is my miner on another subnet at risk?", "One live read of a subnet the collector does not record: the eviction line and your place in it. No history, alerts or accuracy figures.",
        "#/ondemand", "on-demand diagnosis"),
      el("div", { class: "card feature" }, el("b", {}, "Subnet pages"), el("i", {}, "Who is next in line on a subnet?"),
        el("span", { class: "muted small" }, "Eviction line, registrations by hour, early and confirmed warnings. Subnets without an accuracy report are marked."),
        el("div", { class: "row" }, subs.map((x) => el("a", { class: "chip", href: "#/subnet/" + x.netuid,
          title: measured.has(x.netuid) ? "accuracy measured" : "not yet measured" },
          el("span", { class: "num" }, "SN" + x.netuid), measured.has(x.netuid) ? "" : " · not yet measured"))))]),
    el("h2", {}, "Use it elsewhere"),
    el("p", { class: "muted" }, "The same answers outside the browser, from this site's public API. Read-only; nothing to set up but uv."),
    el("div", { class: "grid g2" },
      el("div", { class: "card" }, el("b", {}, "Command line"),
        wrapped(copyBlock("uvx --from git+https://github.com/kemevo/Neuron-Doctor neuron-doctor ask " + (crit ? crit.hotkey : "YOUR_HOTKEY"), { disabled: !crit })),
        crit ? null : el("p", { class: "small faint" }, loading ? "Copy turns on once a real hotkey has loaded."
          : "No live example to fill in right now. Put your own hotkey in place of YOUR_HOTKEY.")),
      el("div", { class: "card" }, el("b", {}, "AI agents (MCP)"),
        wrapped(copyBlock('{"mcpServers": {"neuron-doctor": {"command": "uvx", "args": [\n  "--from", "neuron-doctor[mcp] @ git+https://github.com/kemevo/Neuron-Doctor",\n  "neuron-doctor", "mcp"]}}}')))),
    el("div", { class: "row mt" }, el("a", { class: "btn ghost small", href: "#/api" }, "API reference"),
      el("a", { class: "btn ghost small", href: "#/integrations" }, "Telegram, Prometheus, Grafana")),
    el("p", { class: "small faint mt" }, pickedLine(ex)));
}

function pickedLine(ex) {
  if (!ex || !ex.picked_at) return "";
  const at = new Date(ex.picked_at * 1000), mins = Math.round((Date.now() - at) / 60000);
  let line = "Examples picked at " + at.toISOString().slice(11, 16) + " UTC (" + (mins < 1 ? "just now" : mins + " min ago") + "), refreshed every 10 minutes.";
  if (ex.refresh_failed_at) line += " The newest refresh failed, so these are the last good examples.";
  if ((ex.dropped || []).length) line += " Examples whose miner has left its subnet since were removed.";
  return line;
}

// ---------------------------------------------------------------- accuracy
function barChart(rows, { max = 1, fmtv = (v) => fmt.pct(v), color = "accent", label = "" } = {}) {
  const W = 520, rowH = 30, L = 64, R = 70, H = rows.length * rowH + 8;
  const s = svg("svg", { viewBox: "0 0 " + W + " " + H, class: "chart", role: "img", "aria-label": label });
  rows.forEach(([name, v], k) => {
    const y0 = 4 + k * rowH, w = has(v) ? Math.max(2, (v / max) * (W - L - R)) : 0;
    append(s, svg("text", { x: L - 10, y: y0 + 18, "text-anchor": "end", class: "tick" }, name));
    append(s, svg("rect", { x: L, y: y0 + 6, width: W - L - R, height: 16, rx: 4, fill: "var(--line)" }));
    append(s, svg("rect", { x: L, y: y0 + 6, width: w, height: 16, rx: 4, fill: "var(--" + color + ")" }));
    append(s, svg("text", { x: L + w + 8, y: y0 + 18, class: "tick" }, has(v) ? fmtv(v) : "-"));
  });
  return s;
}

// The prospective test, kept apart from the replay: warnings logged when they were made.
function prospectiveBlock(p) {
  if (!p) return null;
  const t = p.totals || {};
  const gaps = (p.subnets || []).reduce((n, s) => n + (s.gaps || []).length, 0);
  const commit = (p.engine_commit || "").slice(0, 7);
  return [el("h2", { "data-tour": "acc-prospective" }, "Prospective test: frozen rules, new blocks only"),
    el("p", { class: "muted" }, "Since " + (p.started_at || "").replace("T", " ").replace("Z", " UTC") + ", the rules as of commit " + commit +
      " follow every miner on each new snapshot and log each eviction warning the moment it is made, before anyone knows how it ends. " +
      "Nothing is recomputed afterwards, and no notification is sent. A warning counts as right or wrong only once its 48 hours have passed."),
    el("div", { class: "grid g4", "data-tour": "acc-prospective" },
      kpi(t.evaluated ? fmt.pct(t.recall) : "-", "recall: " + fmt.int(t.warned) + " of " + fmt.int(t.evaluated) + " eligible evictions warned so far" +
        (t.evaluated < 30 ? " (too few to judge yet)" : ""), t.evaluated >= 30 ? "ok" : ""),
      t.judged ? kpi(fmt.pct(t.incident_precision), "precision per incident: " + fmt.int(t.right) + " of " + fmt.int(t.judged) + " judged warnings")
        : kpi("pending", "precision: no warning's 48-hour window is over yet, so none is judged; " + fmt.int(t.pending) + " are waiting"),
      kpi(fmt.int(t.pending), "warnings whose 48 hours are not over yet"),
      kpi(t.median_lead_hours_from_written == null ? "-" : fmt.int(Math.round(t.median_lead_hours_from_written * 60)) + " min",
        "median warning lead, counted from when each warning was written" +
        (p.writing_delay_minutes ? " (written a median " + p.writing_delay_minutes.median + " min after its snapshot)" : "")),
      kpi(p.log_intact ? "intact" : "broken", "hash chain of the log (" + fmt.int(p.log_records) + " records)" + (gaps ? ", " + gaps + " collector gaps" : ""), p.log_intact ? "ok" : "critical")),
    el("p", { class: "small muted" }, "A warning counts only if it was written before the eviction happened (each eviction is timed by the block the next neuron registered at). " +
      fmt.int(p.warnings_written_after_the_eviction || 0) + " evictions had warnings that were written only afterwards, during the recorder's warm-up, and count as missed."),
    el("div", { class: "row mt" }, el("a", { class: "btn ghost small", href: "/api/prospective", download: "neuron-doctor-prospective.json" }, "Download the score"),
      commit ? el("a", { class: "btn ghost small", href: "https://github.com/kemevo/Neuron-Doctor/tree/" + p.engine_commit, rel: "noopener" }, "Frozen rules on GitHub") : null)];
}

// The eviction model against the chain: three checks with their own periods, never added up.
function chainBlock(c) {
  if (!c || c.available === false) return null;
  const o = c.observed.totals, ref = c.rule.reference, p = c.rule.parameters, code = c.code.totals;
  const subs = c.observed.subnets || [];
  const first = Math.min(...subs.map((s) => s.first_block)), last = Math.max(...subs.map((s) => s.last_block));
  const r = o.rank_when_last_seen_not_immune || {};
  const pastImmunity = Object.values(r).reduce((a, b) => a + b, 0);
  return [el("h2", { id: "chain" }, "Chain verification: is the eviction line the chain's?"),
    el("p", { class: "muted" }, "Three separate checks. Each says what it covers; their numbers come from different periods and are not added up."),
    el("div", { class: "grid g3 chain-checks" },
      el("div", { class: "card" }, el("h3", {}, "1. The rule beside the chain's code"),
        el("p", { class: "small muted" }, "subtensor " + ref.function + " at commit " + ref.commit.slice(0, 10) + " (" + ref.repository + "). " +
          "Parameters read from the chain at block " + fmt.int(p.block) + " on all " + p.subnets.length + " subnets: MinNonImmuneUids " + p.MinNonImmuneUids +
          ", ImmuneOwnerUidsLimit " + p.ImmuneOwnerUidsLimit + "." +
          (p.added ? " The " + p.added.subnets.length + " subnets added on 31 Dec (" + p.added.subnets.join(", ") + "), read at block " +
            fmt.int(p.added.block) + ": MinNonImmuneUids " + p.added.MinNonImmuneUids + ", ImmuneOwnerUidsLimit " + p.added.ImmuneOwnerUidsLimit + "." : "")),
        el("ul", { class: "small" }, c.rule.rules.map((x) => el("li", {}, el("b", {}, x.aspect + ": "), x.chain + ". ", el("span", { class: "muted" }, x.status))))),
      el("div", { class: "card" }, el("h3", {}, "2. Every eviction recorded"),
        el("p", { class: "small muted" }, subs.length + " subnets, blocks " + fmt.int(first) + " to " + fmt.int(last) + ", " + fmt.int(o.snapshots) + " snapshots."),
        el("ul", { class: "small" },
          el("li", {}, el("b", { class: "num" }, fmt.int(o.evictions)), " evictions; ", el("b", { class: "num" }, fmt.int(o.validators_evicted)),
            " of them validators, which a miners-only line would never have shown"),
          el("li", {}, el("b", { class: "num" }, fmt.int(r["1"] || 0)), " of " + fmt.int(pastImmunity) + " evicted past immunity were first in the computed line, " +
            fmt.int((r["1"] || 0) + (r["2-3"] || 0)) + " in the first three"),
          el("li", {}, el("b", { class: "num" }, fmt.int(o.hotkey_swaps)), " UID changes were hotkey swaps, not evictions (" +
            c.observed.hotkey_swaps_confirmed_on_chain.length + " confirmed as HotkeySwappedOnSubnet events on an archive node)"),
          el("li", {}, el("b", { class: "num" }, fmt.int(o.unexplained)), " left unexplained"))),
      el("div", { class: "card" }, el("h3", {}, "3. Code checks (not a chain check)"),
        el("ul", { class: "small" },
          el("li", {}, "The rule before and after the 25 Dec corrections gives a different line in ", el("b", { class: "num" }, fmt.int(code.line_differs)),
            " of " + fmt.int(code.full_snapshots) + " full snapshots of the same recording."),
          el("li", {}, "One function computes the place everywhere; a test checks that " + c.code.consistency.surfaces.length +
            " surfaces agree on one snapshot: " + c.code.consistency.surfaces.join(", ") + ".")))),
    el("p", { class: "small muted" }, "Generated " + (c.generated_at || "") + "."),
    el("div", { class: "row" }, el("a", { class: "btn ghost small", href: "/api/chain-verification", download: "neuron-doctor-chain-verification.json" }, "Download JSON"),
      el("a", { class: "btn ghost small", href: "https://github.com/kemevo/Neuron-Doctor/blob/main/docs/accuracy.md#the-eviction-rule-checked-against-the-chain-25-dec-2026", rel: "noopener" }, "Method on GitHub"))];
}

// One row per cause named: drops, then per moment and per episode.
function causeTable(t) {
  const names = { subnet: "whole subnet dropped", mixed: "subnet dropped and own share fell", validators_stopped: "validators stopped weighting it",
    share_fell: "other miners score higher" };
  const pc = t.per_cause || {}, g = t.per_cause_grouped || {};
  const vcell = (o, k) => el("td", { class: "num" }, fmt.int((o || {})[k] || 0));
  return el("div", { class: "scroll mt" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Cause named", "Drops", "Confirmed", "Contradicted", "Inconclusive", "Moments: conf. / contr. / inc.", "Episodes: conf. / contr. / inc."]
        .map((h, k) => el("th", { class: k ? "num" : "" }, h)))),
      el("tbody", {}, Object.keys(names).filter((c) => (pc[c] || {}).named).map((c) => el("tr", {}, el("td", {}, names[c]),
        vcell(pc[c], "named"), vcell(pc[c], "holds"), vcell(pc[c], "contradicted"), vcell(pc[c], "cannot_tell"),
        el("td", { class: "num" }, ["holds", "contradicted", "cannot_tell"].map((k) => fmt.int(((g[c] || {}).moments || {})[k] || 0)).join(" / ")),
        el("td", { class: "num" }, ["holds", "contradicted", "cannot_tell"].map((k) => fmt.int(((g[c] || {}).episodes || {})[k] || 0)).join(" / ")))))));
}

// Root cause analysis checked against what happened after each diagnosis.
function rcaBlock(r) {
  const head = el("h2", { id: "rca" }, "Why earnings dropped: does the named cause hold up?");
  if (r && r.available === false) return [head, el("p", { class: "muted" }, "No result has been published yet for this check.")];
  if (!r || !r.totals) return null;
  const t = r.totals;
  const pm = r.prospective_manifest, ps = r.prospective_score;
  const ft = ps && ps.totals;
  return [head,
    el("p", { class: "muted" }, "A separate check from the eviction warnings above. Each time a miner's emission fell 30% or more below its level a day earlier, the diagnosis was run " +
      "as the site would have run it then. Its cause is then checked only against the " + (t.future_hours || 12) + " hours of snapshots after it, which the diagnosis never saw."),
    el("ul", { class: "small muted" },
      el("li", {}, el("b", {}, "Confirmed: "), "what the cause predicts for the next hours happened (for example, the miner's share of the subnet's miner pay held after a subnet-wide drop)."),
      el("li", {}, el("b", {}, "Contradicted: "), "the later data shows the opposite (the share fell by half, or earnings came back while validators stayed away)."),
      el("li", {}, el("b", {}, "Inconclusive: "), "too few later snapshots, a miner evicted first, or a result in between. It is never counted as right or wrong, and no percentage here includes it."),
      el("li", {}, "Miners that fall at the same block of a subnet are not independent, so each result is also counted per moment (one block) and per episode (moments on a subnet up to " +
        fmt.int(t.episode_gap_blocks || 300) + " blocks apart joined).")),
    el("p", {}, el("b", {}, "All " + fmt.int(t.events) + " drops: "), fmt.int(t.holds) + " confirmed, " + fmt.int(t.contradicted) + " contradicted, " +
      fmt.int(t.cannot_tell) + " inconclusive, " + fmt.int(t.no_cause_named) + " with no cause named. No accuracy percentage is given, because the inconclusive and unexplained drops are a large part."),
    causeTable(t),
    el("p", { class: "small muted" }, fmt.int(t.events) + " drops checked; " + fmt.int(t.no_cause_named) + " had no cause named, so the exact cause is not known for them. " +
      (has(t.context_emission_concentrated) ? fmt.int(t.context_emission_concentrated) + " came with emission concentrating on fewer miners (shown as context on the diagnosis, not as a cause). " : "") +
      "Rules " + (t.rca_version || "before version 2") + "; generated " + (r.generated_at || "") + ". Drops whose " + (t.future_hours || 12) + " hours are not over yet are left out. " +
      "These rules were last changed after looking at these same drops, so this table is not an independent test; the check below is."),
    pm && !ft ? el("div", { class: "notice mt" }, "Prospective check: the rules " + pm.rca_version + " were frozen on " + pm.started_at +
      "; only drops after that are scored, on new data. First results after 31 December.") : null,
    ft ? el("h3", { class: "mt" }, "Independent check: drops after the rules were frozen") : null,
    ft ? el("p", {}, "The rules " + pm.rca_version + " were frozen on " + pm.started_at + ". None of these drops had happened then. ",
      el("b", {}, fmt.int(ft.events) + " drops: "), fmt.int(ft.holds) + " confirmed, " + fmt.int(ft.contradicted) + " contradicted, " +
      fmt.int(ft.cannot_tell) + " inconclusive, " + fmt.int(ft.no_cause_named) + " with no cause named.") : null,
    ft ? causeTable(ft) : null,
    ft ? el("p", { class: "small muted" }, (ps.note ? ps.note + " " : "") +
      (ps.near_gap ? fmt.int(ps.near_gap.events) + " drops near the " + (ps.gap_label || "data gap") + " are kept apart (" + fmt.int(ps.near_gap.holds) + " confirmed, " +
        fmt.int(ps.near_gap.contradicted) + " contradicted, " + fmt.int(ps.near_gap.cannot_tell) + " inconclusive, " + fmt.int(ps.near_gap.no_cause_named) + " with no cause named). " : "") +
      "Generated " + ps.generated_at + ".") : null,
    el("div", { class: "row" }, el("a", { class: "btn ghost small", href: "/api/rca-accuracy", download: "neuron-doctor-rca-accuracy.json" }, "Download JSON"),
      el("a", { class: "btn ghost small", href: "https://github.com/kemevo/Neuron-Doctor/blob/main/docs/rca-accuracy.md", rel: "noopener" }, "Method on GitHub"))];
}

async function accuracy() {
  busy("Loading the accuracy report…");
  let a;
  let pro = null;
  let rca = null;
  let chain = null;
  try { [a, pro, rca, chain] = await Promise.all([api("accuracy"), api("prospective").catch(() => null), api("rca-accuracy").catch(() => null),
    api("chain-verification").catch(() => null)]); } catch (e) { fail(e); return; }
  const subs = a.subnets || [];
  const judged = subs.reduce((t, s) => t + (s.eviction_warnings_judged || 0), 0);
  const unneeded = subs.reduce((t, s) => t + (s.unnecessary_warnings || 0), 0);
  const precision = has(a.totals.precision_alerts) ? a.totals.precision_alerts : judged ? (judged - unneeded) / judged : null;
  const incidentPrecision = a.totals.precision_incidents;
  const excluded = {};
  for (const s of subs) for (const [k, v] of Object.entries(s.deregistrations_excluded || {})) excluded[k] = (excluded[k] || 0) + v;
  const reasons = { seen_in_fewer_than_two_snapshots: "seen in only one snapshot, so there is no time to warn",
    still_immune_after_the_next_snapshot: "still immune at the next snapshot" };
  const blocks = subs.flatMap((s) => s.blocks || []);
  const span = blocks.length ? (Math.max(...blocks) - Math.min(...blocks)) * 12 / 86400 : null;
  const snaps = subs.reduce((t, s) => t + (s.snapshots || 0), 0);
  put(app,
    el("div", { class: "eyebrow" }, "Measured on real mainnet evictions"),
    el("h1", { class: "page" }, "How accurate is it?"),
    el("p", { class: "lead" }, "Replay feeds recorded mainnet snapshots through the same checks and alert engine that run live, then " +
      "checks every deregistration that actually happened. No result is hand-picked: every subnet recorded is in the table."),
    el("h2", { "data-tour": "acc-replay" }, "Replay of recorded history"),
    el("div", { class: "grid g4", "data-tour": "acc-replay" },
      kpi(fmt.pct(a.totals.recall), "recall: " + fmt.int(a.totals.warned) + " of " + fmt.int(a.totals.scored) + " eligible evictions warned in advance", "ok"),
      kpi(fmt.pct(precision) + (has(incidentPrecision) ? " / " + fmt.pct(incidentPrecision) : ""),
        "precision per alert" + (has(incidentPrecision) ? " / per incident" : "") + ": warnings followed by a real eviction within 48 h"),
      kpi(fmt.int(a.totals.observed), "deregistrations observed"),
      kpi(fmt.n(a.totals.unnecessary_per_hotkey_week_max, 2), "worst subnet: unneeded warnings per hotkey per week")),
    el("p", { class: "small muted mt" }, "Coverage: " + subs.length + " subnets, " + fmt.int(snaps) + " snapshots, " + (a.window || "") +
      (span ? " (about " + span.toFixed(1) + " days)" : "") + ". Generated " + (a.generated_at || "") + "."),
    el("div", { class: "grid g2 mt" },
      el("div", { class: "card" }, el("h3", {}, "Recall by subnet"), el("p", { class: "small muted" }, "Share of evictions that got a warning first."),
        barChart(subs.map((s) => ["SN" + s.netuid, s.recall]), { color: "ok", label: "Recall by subnet" })),
      el("div", { class: "card" }, el("h3", {}, "Unneeded warnings by subnet"), el("p", { class: "small muted" }, "Per watched hotkey per week; lower is better."),
        barChart(subs.map((s) => ["SN" + s.netuid, s.unnecessary_per_hotkey_week]), { max: Math.max(1, ...subs.map((s) => s.unnecessary_per_hotkey_week || 0)),
          fmtv: (v) => v.toFixed(2), color: "warn", label: "Unneeded warnings per hotkey-week" }))),
    el("h2", {}, "Every subnet"),
    el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Subnet", "Observed", "Scored", "Recall", "Precision (alert)", "Precision (incident)", "Median lead", "Unneeded / hotkey-week"].map((h, k) =>
        el("th", { class: k ? "num" : "" }, h)))),
      el("tbody", {}, subs.map((s) => el("tr", {}, el("td", {}, el("a", { href: "#/subnet/" + s.netuid }, "SN" + s.netuid)),
        el("td", { class: "num" }, fmt.int(s.deregistrations_observed)), el("td", { class: "num" }, fmt.int(s.deregistrations_evaluated)),
        el("td", { class: "num" }, fmt.pct(s.recall, 1)), el("td", { class: "num" }, fmt.pct(s.warning_precision, 1)),
        el("td", { class: "num" }, fmt.pct(s.incident_precision, 1)),
        el("td", { class: "num" }, fmt.range(s.median_lead_hours, s.median_lead_hours_upper)),
        el("td", { class: "num" }, fmt.n(s.unnecessary_per_hotkey_week, 2))))))),
    a.matched_by_hotkey ? el("div", { class: "notice mt" }, "Every count is per registration: a hotkey that is evicted and registers again starts over, " +
      "and an earlier warning does not count for the later eviction. Counted the old way, by hotkey alone, the same run gives recall " +
      fmt.pct(a.matched_by_hotkey.recall, 1) + " (" + fmt.int(a.matched_by_hotkey.warned) + " of " + fmt.int(a.matched_by_hotkey.scored) +
      ") and precision " + fmt.pct(a.matched_by_hotkey.precision_alerts, 1) + " per alert / " + fmt.pct(a.matched_by_hotkey.precision_incidents, 1) +
      " per incident.") : null,
    chainBlock(chain),
    prospectiveBlock(pro),
    rcaBlock(rca),
    Object.keys(excluded).length ? [el("h2", {}, "Left out of the score"),
      el("ul", {}, Object.entries(excluded).map(([k, v]) => el("li", {}, el("b", { class: "num" }, v), " " + (reasons[k] || fmt.code(k)))))] : null,
    el("h2", {}, "Method and limits"),
    el("ul", { class: "muted" }, (a.method || []).map((m) => el("li", {}, m))),
    el("h2", {}, "Reproduce it"),
    copyBlock("pip install -e \".[all]\"\nneuron-doctor replay --out accuracy.json   # needs recorded data, see Integrations"),
    el("div", { class: "row" }, el("a", { class: "btn ghost small", href: "/api/accuracy", download: "neuron-doctor-accuracy.json" }, "Download JSON"),
      el("a", { class: "btn ghost small", href: "/api/accuracy.csv" }, "Download CSV"),
      el("a", { class: "btn ghost small", href: "https://github.com/kemevo/Neuron-Doctor/blob/main/docs/accuracy.md", rel: "noopener" }, "Full method on GitHub")));
}

// ---------------------------------------------------------------- integrations
function integrations() {
  const REPO = "https://github.com/kemevo/Neuron-Doctor";
  const DATA = REPO + "/releases/download/demo-data/sn102-eviction.sqlite.gz";
  put(app,
    el("div", { class: "eyebrow" }, "Developer tools"),
    el("h1", { class: "page" }, "Use it your way"),
    el("p", { class: "lead" }, "The web page, the command line, Telegram, Grafana and AI agents all use the same diagnosis engine and the same recorded data."),
    el("section", { "data-tour": "ask" },
      el("h2", {}, "Ask this site from a terminal or an AI agent"),
      el("p", { class: "muted" }, "Nothing to install but uv, and no recorded data needed: both read this site's public, read-only API."),
      el("div", { class: "grid g2" },
        el("div", { class: "card" }, el("b", {}, "Command line"),
          wrapped(copyBlock("uvx --from git+" + REPO + " neuron-doctor ask YOUR_HOTKEY"))),
        el("div", { class: "card" }, el("b", {}, "AI agents (MCP)"),
          wrapped(copyBlock('{"mcpServers": {"neuron-doctor": {"command": "uvx", "args": [\n  "--from", "neuron-doctor[mcp] @ git+' + REPO + '",\n  "neuron-doctor", "mcp"]}}}'))))),
    el("h2", {}, "1 · Try it locally in two minutes"),
    el("p", { class: "muted" }, "A fresh install has no recorded data yet. The demo dataset is the real subnet 102 eviction replayed on this site, " +
      "rebuilt from public chain data by a GitHub workflow, so the numbers you get locally match the site."),
    copyBlock("git clone " + REPO + " && cd Neuron-Doctor\npip install -e \".[all]\"\ncurl -LO " + DATA +
      "\nneuron-doctor demo --dataset sn102-eviction.sqlite.gz       # replay the incident in the terminal\n\n" +
      "gunzip -k sn102-eviction.sqlite.gz\nneuron-doctor check 102 5F211ox8pCqPHY8dQnPDneB3jUaiP1L2jEHN9LgHm86XXbvE \\\n  --db sn102-eviction.sqlite --block 9783600\n" +
      "neuron-doctor web --db sn102-eviction.sqlite                   # this site, on http://127.0.0.1:8080"),
    el("h2", {}, "2 · Record your own subnets"),
    el("p", { class: "muted" }, "The collector reads public chain state on a schedule and stores it in SQLite. Pick subnets and the hotkeys to watch in config.yaml."),
    copyBlock("cp config.example.yaml config.yaml          # subnets, hotkeys, Telegram (optional)\nneuron-doctor collect --once                # one snapshot per subnet\nneuron-doctor check 13 <hotkey>             # diagnose from recorded data\nneuron-doctor xray 13 <hotkey>\nneuron-doctor survival 13 <hotkey> --change 25"),
    el("h2", {}, "3 · Always-on: collector, Telegram alerts, Grafana"),
    copyBlock("cp deploy/config.docker.yaml config.yaml\ndocker compose up -d collector\ndocker compose --profile dashboard up -d   # Prometheus + Grafana on 127.0.0.1:3000\ndocker compose --profile web up -d         # this web app on 127.0.0.1:8081"),
    el("h2", {}, "4 · AI agents (MCP server and agent skill)"),
    el("p", { class: "muted" }, "Seven read-only tools: check_neuron, find_hotkey, get_eviction_line, simulate_survival, validator_xray, get_incident_timeline, list_subnets. They read the same SQLite database, so point the server at recorded data (your own or the demo dataset)."),
    copyBlock("pip install -e \".[mcp]\"\nclaude mcp add neuron-doctor -- neuron-doctor mcp --db /path/to/neuron-doctor.sqlite"),
    el("div", { class: "row" },
      el("a", { class: "btn ghost small", href: "https://raw.githubusercontent.com/kemevo/Neuron-Doctor/main/skills/neuron-doctor/SKILL.md", rel: "noopener" }, "Download the agent skill (SKILL.md)"),
      el("a", { class: "btn ghost small", href: REPO + "/blob/main/docs/mcp.md", rel: "noopener" }, "MCP guide")),
    el("h2", {}, "5 · JSON API"),
    el("p", {}, "Every page here is built on the read-only API. ", el("a", { href: "#/api" }, "Browse the API reference →")));
}

async function apiRef() {
  busy("Loading the API reference…");
  let spec, ex;
  try {
    const r = await fetch("/api/openapi.json");
    spec = await r.json();
    ex = await api("examples").catch(() => null);
  } catch (e) { fail(e); return; }
  const sample = ex && (ex.at_risk || ex.healthy || ex.critical);
  const rows = [];
  for (const [path, ops] of Object.entries(spec.paths || {})) {
    for (const [method, op] of Object.entries(ops)) {
      const params = (op.parameters || []).map((p) => p.name + (p.in === "query" ? "=" : "") + (p.required ? "" : " (optional)"));
      const example = sample ? path.replace("{netuid}", sample.netuid).replace("{hotkey}", sample.hotkey) : path;
      rows.push(el("div", { class: "endpoint" }, el("span", { class: "m" }, method.toUpperCase()),
        el("div", {}, el("div", { class: "p" }, path), el("div", { class: "small muted" }, op.description || op.summary || ""),
          params.length ? el("div", { class: "ev" }, params.map((p) => el("span", {}, p))) : null,
          example.includes("{") ? null : el("a", { class: "small mono", href: example, rel: "noopener" }, "Try " + example.replace(/([A-Za-z0-9]{6})[A-Za-z0-9]{36,}([A-Za-z0-9]{4})/, "$1…$2")))));
    }
  }
  put(app,
    el("div", { class: "eyebrow" }, "Read-only JSON API"),
    el("h1", { class: "page" }, "API reference"),
    el("p", { class: "lead" }, "No key needed. Answers come from recorded chain data and carry the block and time they are about. Up to 60 requests a minute per address."),
    el("div", { class: "row" }, el("a", { class: "btn ghost small", href: "/api/openapi.json", rel: "noopener" }, "OpenAPI JSON")),
    el("div", { class: "card mt" }, rows),
    el("h2", {}, "Examples"),
    el("p", { class: "muted small" }, "Every path also answers under /api/v1/. Answers about a subnet carry a data block with the block, its age, " +
      "the collector's interval and status (fresh, delayed or stale); treat a place in line from stale data as a snapshot from then."),
    el("h3", {}, "curl"),
    copyBlock("curl -s https://neurondoctor.mmcpro22.xyz/api/v1/health | jq .data\n" +
      "curl -s https://neurondoctor.mmcpro22.xyz/api/v1/diagnosis/<netuid>/<hotkey> | jq '.eviction_risk, .actions[0]'\n" +
      "curl -s https://neurondoctor.mmcpro22.xyz/api/v1/portfolio/<coldkey> | jq .summary"),
    el("h3", {}, "Python"),
    copyBlock("import requests\n\nBASE = \"https://neurondoctor.mmcpro22.xyz/api/v1\"\nd = requests.get(f\"{BASE}/diagnosis/13/<hotkey>\", timeout=30).json()\n" +
      "if d[\"data\"][\"stale\"]:\n    print(\"data is old:\", d[\"data\"][\"age_minutes\"], \"min\")\n" +
      "print(d[\"operational_score\"], d[\"eviction_risk\"][\"level\"], d[\"eviction_risk\"][\"eta_hours\"])"),
    el("h3", {}, "JavaScript"),
    copyBlock("const base = \"https://neurondoctor.mmcpro22.xyz/api/v1\";\nconst p = await (await fetch(`${base}/portfolio/<coldkey>`)).json();\n" +
      "for (const n of p.neurons.filter((n) => n.eviction_risk === \"critical\")) console.log(n.netuid, n.uid, n.eta_hours);"));
}

// ---------------------------------------------------------------- router
// ---------------------------------------------------------------- guided tour
// Seven steps through the real views, on fixed recorded mainnet cases (/api/tour),
// so the story is the same on every visit. Auto play waits for each step's data
// before its clock starts. Nothing here writes anything: no watchlist, baseline
// or alert setting is touched.
const TOUR_SECONDS = [10, 10, 10, 10, 15, 10, 10];
let T = null;

function tourSteps(c) {
  const ev = c.evicted, sim = c.simulator, vl = c.validator_loss;
  const where = (x) => x ? "SN" + x.netuid + (x.subnet_name ? " " + x.subnet_name : "") + " · UID " + x.uid + " · block " + fmt.int(x.block) +
    " · recorded " + fmt.time(x.collected_at) : "";
  const q = (x, view) => "check/" + x.hotkey + "/" + x.netuid + "/" + view + "/" + x.block;
  return [
    { title: "Is this miner about to be evicted?",
      text: "The diagnosis shows where the miner stood in the eviction line and the time left estimated from the recent registration rate.",
      who: where(ev), same: "A real miner at one recorded block.", sel: '[data-tour="verdict"]',
      go: () => check(ev.hotkey, ev.netuid, "diagnosis", ev.block),
      fetch: ["find/" + ev.hotkey, "subnets", "diagnosis/" + ev.netuid + "/" + ev.hotkey + "?block=" + ev.block], href: q(ev, "diagnosis") },
    { title: "Why: likely causes, with on-chain evidence",
      text: "Each cause is ranked by confidence and cites the block-level evidence behind it, with a next step.",
      who: where(ev), same: "Same miner and block as step 1.", sel: '[data-tour="causes"] > .cause:nth-child(2)',
      go: () => check(ev.hotkey, ev.netuid, "diagnosis", ev.block), fetch: [], href: q(ev, "diagnosis") },
    { title: "Validator X-Ray: who stopped scoring it",
      text: "Five validators stopped scoring this miner. Together they accounted for 100% of its previous support. " +
        "The chain shows between which blocks it happened, not why.",
      who: where(vl), same: "A different miner. Verified against historical on-chain data from an archive node.", sel: '[data-tour="xray"]',
      go: () => check(vl.hotkey, vl.netuid, "xray", vl.block),
      fetch: ["find/" + vl.hotkey, "xray/" + vl.netuid + "/" + vl.hotkey + "?block=" + vl.block], href: q(vl, "xray") },
    { title: "Survival simulator: what if its emission changed?",
      text: "A hypothetical on one recorded snapshot: only this miner's emission changes, everyone else stays as they were. " +
        "Each dot is its place in line; the shaded band is the warning zone.",
      who: where(sim), same: "A different miner, number 2 in line at that block.", sel: '[data-tour="sim"]',
      go: () => check(sim.hotkey, sim.netuid, "simulator", sim.block),
      fetch: ["find/" + sim.hotkey, "survival/" + sim.netuid + "/" + sim.hotkey + "?change=15&block=" + sim.block], href: q(sim, "simulator") },
    { title: "Replay: how the first miner's story ended",
      text: "The card gives the time from the first critical warning to the deregistration, and separately what the estimate said at that moment. " +
        "The estimate and the outcome are not the same number.",
      who: "SN102 · UID " + (ev.uid ?? "") + " · snapshots from block 9,770,026 to its deregistration · recorded mainnet data",
      same: "Same miner as steps 1 and 2. The replay's frames were read from an archive node 8 blocks (about 2 minutes) after step 1's snapshot, so its estimate there reads 42 min, not 44.", sel: '[data-tour="replay"]', go: () => replay({ at: "end" }), fetch: ["replay"], href: "replay" },
    { title: "How far can you trust it?",
      text: "Two separate measurements: a replay of recorded history, and a forward test with frozen rules on new blocks only. " +
        "The forward test is still running and says when its sample is small.",
      who: "Whole-site figures, not one miner.", same: "", sel: '[data-tour="acc-replay"]', then: '[data-tour="acc-prospective"]', part: "Historical replay", thenPart: "Prospective test",
      thenText: "Second, the forward test: frozen rules on new blocks only. Its precision is judged only once each warning's 48 hours are over.",
      go: () => accuracy(), fetch: ["accuracy", "prospective", "rca-accuracy"], href: "accuracy" },
    { title: "Use it from a terminal or an AI agent",
      text: "The same answers from the command line or an MCP server, read-only, from this site's public API. Nothing to install but uv.",
      who: "Generic commands; put your own hotkey in.", same: "", sel: '[data-tour="ask"]', go: () => integrations(), fetch: [], href: "integrations" },
  ];
}

async function tourStart(a, b) {
  const auto = a === "auto" || b === "auto";
  const n = /^\d+$/.test(a || "") ? Math.min(TOUR_SECONDS.length, Math.max(1, +a)) : 1;
  if (!T) {
    T = { auto, paused: false, i: n - 1, steps: null, timer: null, left: 0, runId: 0, t0: performance.now(), marks: [] };
    tourPanel();
    document.addEventListener("keydown", tourKeys);
  } else T.auto = auto;
  if (!T.steps) {
    tourMsg("Loading the recorded cases…");
    try { T.steps = tourSteps((await apiFetch("tour")).cases); }
    catch (e) { tourMsg("The tour data did not load (" + e.message + ").", true); return; }
  }
  tourGo(n - 1);
}

function tourEnd() {
  if (!T) return;
  clearInterval(T.timer);
  document.removeEventListener("keydown", tourKeys);
  for (const x of document.querySelectorAll(".tour-hl")) x.classList.remove("tour-hl");
  if (T.panel) T.panel.remove();
  document.body.classList.remove("touring");
  document.body.style.paddingBottom = "";
  tourCache.clear();
  T = null;
}

function tourPanel() {
  const b = (label, fn, cls) => el("button", { type: "button", class: "small " + (cls || "ghost"), onclick: fn }, label);
  T.ui = {
    count: el("span", { class: "tour-count" }), title: el("b", { class: "tour-title" }), text: el("p", { class: "tour-text" }),
    who: el("p", { class: "tour-who mono" }), same: el("p", { class: "tour-same" }), bar: el("i", {}), msg: el("p", { class: "tour-msg" }),
    prev: b("← Previous", () => tourGo(T.done ? T.i : T.i - 1)),
    next: b("Next →", tourNext, "primary"),
    pause: b("Pause", tourPause), mode: b("", () => { T.auto = !T.auto; T.paused = false; tourGo(T.i); }),
  };
  const u = T.ui;
  T.panel = el("aside", { class: "tour", role: "dialog", "aria-label": "Guided tour", "aria-live": "polite" },
    el("div", { class: "tour-bar" }, u.bar),
    el("div", { class: "tour-in" },
      el("div", { class: "tour-head" }, u.count, tag("Recorded mainnet data", "info"), el("span", { class: "grow" }), u.mode,
        b("Restart", () => { T.paused = false; tourGo(0); }), b("✕ Exit", () => { tourEnd(); location.hash = "#/explore"; }, "ghost")),
      el("div", { class: "tour-body" },
        el("div", { class: "tour-info" }, u.title, u.text, u.who, u.same, u.msg),
        el("div", { class: "tour-ctl" }, u.prev, u.pause, u.next))));
  append(document.body, T.panel);
  document.body.classList.add("touring");
}

function tourNext() {
  if (T.done) { T.t0 = performance.now(); T.waited = 0; tourGo(0); return; }
  if (!T.auto && tourSecond()) return;
  tourGo(T.i + 1);
}

function tourMsg(text, isErr) {
  if (!T) return;
  T.ui.msg.textContent = text || "";
  T.ui.msg.className = "tour-msg" + (isErr ? " err" : "");
  tourPad();
}

function tourPad() {
  if (T && T.panel) document.body.style.paddingBottom = (T.panel.offsetHeight + 16) + "px";
}

async function tourGo(i) {
  if (!T || !T.steps) return;
  if (i >= T.steps.length) return tourFinish();
  if (i < 0) i = 0;
  clearInterval(T.timer);
  const run = ++T.runId, st = T.steps[i], u = T.ui;
  T.i = i; T.done = false;
  u.count.textContent = (i + 1) + " / " + T.steps.length + (T.steps[i].part ? " · " + T.steps[i].part : "");
  u.title.textContent = st.title; u.text.textContent = st.text;
  u.who.textContent = st.who; u.same.textContent = st.same;
  u.prev.disabled = i === 0; u.next.textContent = i === T.steps.length - 1 ? "Finish →" : "Next →";
  u.mode.textContent = T.auto ? "Interactive" : "▶ Auto play";
  u.pause.hidden = !T.auto; u.pause.textContent = T.paused ? "Resume" : "Pause";
  u.bar.parentNode.hidden = !T.auto; u.bar.style.width = "0%";
  tourMsg("");
  for (const x of document.querySelectorAll(".tour-hl")) x.classList.remove("tour-hl");
  const ahead = (p) => { if (!tourCache.has(p)) tourCache.set(p, apiFetch(p).catch((e) => { tourCache.delete(p); throw e; })); };
  st.fetch.forEach(ahead);
  const next = T.steps[i + 1];  // the next step's fixed data, fetched ahead
  if (next) next.fetch.forEach((p) => { ahead(p); tourCache.get(p).catch(() => {}); });
  if (!(T.rendered === st.href && document.querySelector(st.sel))) { T.rendered = st.href; st.go(); }
  history.replaceState(null, "", "#/tour/" + (i + 1) + (T.auto ? "/auto" : ""));
  tourPad();
  const asked = performance.now();
  const targets = await tourWait(st.sel, run);
  if (T) T.waited = (T.waited || 0) + (performance.now() - asked);
  if (run !== T?.runId) return;
  history.replaceState(null, "", "#/tour/" + (i + 1) + (T.auto ? "/auto" : ""));
  if (!targets.length) {
    T.rendered = null;
    tourMsg("This view did not load. Press Restart or Previous to try again, or go on to the next step.", true);
    if (T.auto) tourPause(true);
    return;
  }
  T.part = 0;
  tourFocus(targets);
  T.marks[i] = performance.now();
  debugLog("tour", "step " + (i + 1) + " ready " + Math.round(T.marks[i]) + " ms after page start, waited " +
    Math.round(performance.now() - asked) + " ms");
  if (T.auto) tourClock(TOUR_SECONDS[i] * 1000, run);
}

function tourFocus(targets) {
  for (const x of document.querySelectorAll(".tour-hl")) x.classList.remove("tour-hl");
  targets.forEach((x) => x.classList.add("tour-hl"));
  tourScroll(targets);
}

// A step with a second part (accuracy: replay, then the forward test) moves to it
// half-way in auto play, or on the first Next in interactive mode.
function tourSecond() {
  const st = T.steps[T.i];
  if (!st.then || T.part) return false;
  const found = [...document.querySelectorAll(st.then)];
  if (!found.length) return false;
  T.part = 1;
  T.ui.text.textContent = st.thenText || st.text;
  T.ui.count.textContent = (T.i + 1) + " / " + T.steps.length + " · " + st.thenPart;
  tourFocus(found);
  return true;
}

// Wait until the step's element is on the page (its data has loaded).
function tourWait(sel, run) {
  return new Promise((done) => {
    const t0 = performance.now();
    const look = () => {
      if (!T || run !== T.runId) return done([]);
      const found = [...document.querySelectorAll(sel)];
      if (found.length && !document.querySelector("main .skeleton")) return done(found);
      if (performance.now() - t0 > 15000) return done([]);
      setTimeout(look, 80);
    };
    look();
  });
}

// Bring the highlighted elements into the space between the header and the panel:
// centred when they fit, top-aligned when they do not.
function tourScroll(xs) {
  const head = document.querySelector(".top") ? document.querySelector(".top").offsetHeight : 0;
  const room = window.innerHeight - head - (T.panel ? T.panel.offsetHeight : 0);
  const top = Math.min(...xs.map((x) => x.getBoundingClientRect().top));
  const bottom = Math.max(...xs.map((x) => x.getBoundingClientRect().bottom));
  const y = window.scrollY + top - head - Math.max(12, (room - (bottom - top)) / 2);
  window.scrollTo({ top: Math.max(0, y), behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

function tourClock(ms, run) {
  T.left = ms;
  let last = performance.now();
  T.timer = setInterval(() => {
    if (!T || run !== T.runId) return;
    const now = performance.now();
    if (!T.paused) T.left -= now - last;
    last = now;
    T.ui.bar.style.width = Math.min(100, 100 * (1 - T.left / ms)) + "%";
    if (T.left <= ms / 2) tourSecond();
    if (T.left <= 0) { clearInterval(T.timer); tourGo(T.i + 1); }
  }, 100);
}

function tourPause(force) {
  if (!T) return;
  T.paused = force === true ? true : !T.paused;
  T.ui.pause.textContent = T.paused ? "Resume" : "Pause";
}

function tourFinish() {
  clearInterval(T.timer);
  ++T.runId;
  for (const x of document.querySelectorAll(".tour-hl")) x.classList.remove("tour-hl");
  const total = (performance.now() - T.t0) / 1000;
  T.lastTotal = total;
  const links = el("div", { class: "row" },
    el("a", { class: "btn small", href: "#/" }, "Try a live miner"),
    el("a", { class: "btn small ghost", href: "#/explore" }, "Explore features"),
    el("a", { class: "btn small ghost", href: "https://github.com/kemevo/Neuron-Doctor", rel: "noopener" }, "View GitHub"),
    el("a", { class: "btn small ghost", href: "#/api" }, "API documentation"));
  const u = T.ui;
  u.count.textContent = "Done";
  u.title.textContent = "That was Neuron Doctor on recorded mainnet data.";
  u.text.textContent = "Every step used a real view of this site. The live site works the same way on the latest snapshots.";
  u.who.textContent = T.auto ? "This auto play took " + Math.round(total) + " s, of which " +
    Math.round(T.waited / 1000) + " s waiting for data." : ""; u.same.textContent = "";
  u.bar.parentNode.hidden = true; u.pause.hidden = true; u.next.textContent = "↺ Start again"; u.prev.disabled = false;
  T.done = true;
  u.msg.replaceChildren(links); u.msg.className = "tour-msg";
  history.replaceState(null, "", "#/tour/done");
  tourPad();
}

function tourKeys(e) {
  if (!T || e.target.closest("input, textarea, select")) return;
  if (e.key === "ArrowRight") { e.preventDefault(); tourNext(); }
  else if (e.key === "ArrowLeft") { e.preventDefault(); tourGo(T.i - 1); }
  else if (e.key === " " && T.auto) { e.preventDefault(); tourPause(); }
  else if (e.key === "Escape") { tourEnd(); location.hash = "#/explore"; }
  else if (e.key === "Home") { e.preventDefault(); tourGo(0); }
}

// ---------------------------------------------------------------- phone menu
const moreMenu = (function () {
  const btn = document.getElementById("more-btn"), menu = document.getElementById("more-menu");
  if (!btn || !menu) return { close() {}, mark() {} };
  const open = () => { menu.hidden = false; btn.setAttribute("aria-expanded", "true"); };
  const close = (focus) => {
    if (menu.hidden) return;
    menu.hidden = true; btn.setAttribute("aria-expanded", "false");
    if (focus) btn.focus();
  };
  btn.addEventListener("click", (e) => { e.stopPropagation(); menu.hidden ? open() : close(); });
  menu.addEventListener("click", (e) => { if (e.target.closest("a")) close(); });
  document.addEventListener("click", (e) => { if (!e.target.closest("#more")) close(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !menu.hidden) { e.stopImmediatePropagation(); close(true); }
  }, true);
  window.addEventListener("resize", () => close());
  return {
    close,
    mark(page) { btn.classList.toggle("on", [...menu.querySelectorAll("[data-nav]")].some((a) => a.dataset.nav === page)); },
  };
})();

function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/");
  for (const a of document.querySelectorAll("[data-nav]")) a.classList.toggle("on", a.dataset.nav === parts[0]);
  moreMenu.close(); moreMenu.mark(parts[0]);
  window.scrollTo(0, 0);
  if (parts[0] === "check" && parts[1]) return check(parts[1], parts[2], parts[3], parts[4]);
  if (parts[0] === "subnet" && parts[1]) return subnetPage(parts[1]);
  if (parts[0] === "tour") return tourStart(parts[1], parts[2]);
  tourEnd();
  if (parts[0] === "replay") return replay();
  if (parts[0] === "explore") return explorePage();
  if (parts[0] === "accuracy") return accuracy();
  if (parts[0] === "integrations") return integrations();
  if (parts[0] === "api") return apiRef();
  if (parts[0] === "status") return statusPage();
  if (parts[0] === "ondemand") return onDemandPage(parts[1], parts[2]);
  if (parts[0] === "address" && parts[1]) return address(parts[1]);
  if (parts[0] === "portfolio" && parts[1]) return portfolioPage(parts[1]);
  return home();
}
let debugLog = () => {};
// ?debug=1 lists page errors, rejected promises, policy violations and console
// warnings in a box on the page. Nothing is sent anywhere.
if (/[?&]debug=1/.test(location.search)) {
  const box = el("pre", { class: "debug-log" });
  document.body.appendChild(box);
  const log = (kind, text) => { box.textContent += kind + ": " + text + "\n"; };
  debugLog = log;
  const nav = performance.getEntriesByType("navigation")[0];
  if (nav) log("page", "html " + Math.round(nav.responseEnd) + " ms, transfer " + nav.transferSize + " B");
  window.addEventListener("error", (e) => log("error", e.message + " @ " + (e.filename || "") + ":" + (e.lineno || "")));
  window.addEventListener("unhandledrejection", (e) => log("rejection", String(e.reason && (e.reason.stack || e.reason))));
  document.addEventListener("securitypolicyviolation", (e) => log("csp", e.violatedDirective + " " + (e.blockedURI || "") + " " + (e.sourceFile || "") + ":" + (e.lineNumber || "")));
  for (const k of ["error", "warn"]) {
    const orig = console[k].bind(console);
    console[k] = (...a) => { log("console." + k, a.map(String).join(" ")); orig(...a); };
  }
}
window.addEventListener("hashchange", route);
route();
