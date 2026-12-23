"use strict";
// Neuron Doctor web front end. Plain JavaScript, no external code: every number
// shown comes from the read-only API, which answers from recorded chain data.

const app = document.getElementById("app");
const SS58 = /^[1-9A-HJ-NP-Za-km-z]{46,48}$/;

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return e;
}

async function api(path) {
  const r = await fetch("/api/" + path, { headers: { Accept: "application/json" } });
  let body = null;
  try { body = await r.json(); } catch (_) { /* not JSON */ }
  if (!r.ok) throw new Error((body && body.detail) || ("request failed (" + r.status + ")"));
  return body;
}

const fmt = {
  n: (v, d = 1) => (v === null || v === undefined ? "-" : Number(v).toFixed(d)),
  pct: (v) => (v === null || v === undefined ? "-" : (v * 100).toFixed(0) + "%"),
  sign: (v) => (v === null || v === undefined ? "-" : (v > 0 ? "+" : "") + v.toFixed(0) + "%"),
  short: (h) => (h ? h.slice(0, 6) + "..." + h.slice(-4) : "-"),
  ago: (m) => (m === null || m === undefined ? "-" : m < 60 ? Math.round(m) + " min ago"
    : (m / 60).toFixed(1) + " h ago"),
  time: (t) => new Date(t * 1000).toISOString().replace("T", " ").slice(0, 16) + " UTC",
};

function busy(text) { app.replaceChildren(el("p", { class: "muted" }, text)); }
function fail(e) { app.replaceChildren(el("p", { class: "err" }, e.message || String(e))); }

// ---------------------------------------------------------------- home
async function home() {
  const input = el("input", { placeholder: "Public hotkey (SS58 address)", "aria-label": "Hotkey",
    autocomplete: "off", spellcheck: "false" });
  const go = () => {
    const v = input.value.trim();
    if (!SS58.test(v)) { msg.textContent = "That does not look like an SS58 hotkey address."; return; }
    location.hash = "#/check/" + v;
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  const msg = el("p", { class: "err small" });
  const stats = el("div", { class: "stats" });
  app.replaceChildren(
    el("h1", {}, "Will your miner survive the next registration?"),
    el("p", { class: "lead" }, "Neuron Doctor reads public Bittensor chain data and tells you where " +
      "a hotkey stands in the eviction line, how long it has, why its earnings dropped, with the " +
      "evidence, and what would change its outlook."),
    el("div", { class: "search" }, input, el("button", { onclick: go }, "Run diagnosis"),
      el("a", { class: "btn ghost", href: "#/replay" }, "Watch a real incident")),
    msg,
    el("div", { class: "badges" }, ["Read-only", "No wallet connection", "No account",
      "Open source"].map((t) => el("span", { class: "badge" }, t))),
    stats,
  );
  try {
    const [subs, acc] = await Promise.all([api("subnets"), api("accuracy").catch(() => null)]);
    if (acc && acc.totals) {
      stats.append(
        stat(acc.totals.observed.toLocaleString("en"), "deregistrations replayed"),
        stat(fmt.pct(acc.totals.recall), "warned in advance"),
        stat(acc.totals.unnecessary_per_hotkey_week_max.toFixed(2),
          "most unneeded warnings per hotkey-week, any subnet"),
      );
    }
    stats.append(stat(subs.length, "subnets recorded"),
      stat(fmt.ago(Math.min(...subs.map((s) => s.age_minutes))), "latest snapshot"));
    stats.append(el("p", { class: "small muted", style: "grid-column: 1 / -1" },
      "Supported subnets: " + subs.map((s) => s.netuid + (s.name ? " " + s.name : "")).join(", ") +
      ". A hotkey on another subnet is not recorded yet."));
  } catch (e) { stats.append(el("p", { class: "err" }, e.message)); }
}

function stat(big, small) { return el("div", { class: "stat" }, el("b", {}, big), el("span", {}, small)); }

// ---------------------------------------------------------------- check
async function check(hotkey, netuidWanted) {
  if (!SS58.test(hotkey)) { fail(new Error("That does not look like an SS58 hotkey address.")); return; }
  busy("Looking for this hotkey on the recorded subnets...");
  let found;
  try { found = await api("find/" + hotkey); } catch (e) { fail(e); return; }
  if (!found.length) {
    app.replaceChildren(el("h1", {}, "Not found"),
      el("p", {}, "This hotkey is not registered on any subnet Neuron Doctor records right now. " +
        "If it was evicted recently, its incident timeline may still be in the recording."),
      el("p", {}, el("a", { href: "#/" }, "Back")));
    return;
  }
  const pick = found.find((f) => String(f.netuid) === String(netuidWanted)) || found[0];
  const head = el("div", {});
  const body = el("div", {});
  const tabs = el("div", { class: "tabs", role: "tablist" });
  const views = { Diagnosis: diagView, "Validator X-Ray": xrayView, Simulator: simView,
    Timeline: timelineView };
  let current = "Diagnosis";
  const show = (name) => {
    current = name;
    for (const b of tabs.children) b.classList.toggle("on", b.textContent === name);
    body.replaceChildren(el("p", { class: "muted" }, "Loading..."));
    views[name](pick.netuid, hotkey).then((v) => body.replaceChildren(v)).catch((e) =>
      body.replaceChildren(el("p", { class: "err" }, e.message)));
  };
  for (const name of Object.keys(views)) tabs.append(el("button", { role: "tab", onclick: () => show(name) }, name));
  head.append(el("h1", {}, "Subnet " + pick.netuid + " · UID " + pick.uid),
    el("p", { class: "muted small" }, pick.role + " · " + hotkey));
  if (found.length > 1) {
    head.append(el("p", { class: "small" }, "Also on: ",
      found.filter((f) => f !== pick).map((f) =>
        el("a", { href: "#/check/" + hotkey + "/" + f.netuid, style: "margin-right:10px" }, "subnet " + f.netuid))));
  }
  app.replaceChildren(head, tabs, body);
  show(current);
}

async function diagView(netuid, hotkey) {
  const d = await api("diagnosis/" + netuid + "/" + hotkey);
  const m = d.metrics || {};
  const risk = d.findings.find((f) => f.code === "EVICTION_RISK");
  const wrap = el("div", {});
  const color = d.worst === "critical" ? "critical" : d.worst === "warn" ? "warn" : "ok";
  wrap.append(
    el("div", { class: "row" },
      el("div", { class: "card" }, el("div", { class: "score " + color }, d.score),
        el("span", { class: "small muted" }, "health score / 100")),
      el("div", { class: "stats", style: "flex:1;margin:0" },
        stat(m.eviction_rank ? m.eviction_rank + " / " + m.eviction_candidates : "immune",
          "place in the eviction line"),
        stat(m.eviction_eta_hours ? "about " + fmt.n(m.eviction_eta_hours) + " h" : "-",
          "estimated time left"),
        stat(m.immunity_blocks_left ? fmt.n(m.immunity_blocks_left * 12 / 3600) + " h" : "ended",
          "immunity"),
        stat(fmt.sign(d.own_change_pct), "its emission, last day"),
        stat(fmt.sign(d.subnet_change_pct), "subnet median, last day"),
      )),
    el("p", { class: "small muted" }, "Data from block " + d.data.block + ", " + fmt.ago(d.data.age_minutes) +
      ". Time left is an estimate from the last three days' registration rate."),
  );
  if (risk) wrap.append(el("p", {}, el("b", { class: risk.severity }, risk.title)));
  wrap.append(el("h2", {}, "Likely causes"));
  if (!d.causes.length) wrap.append(el("p", { class: "muted" }, "No cause stands out in the recorded data."));
  for (const c of d.causes) {
    wrap.append(el("div", { class: "finding" },
      el("div", {}, el("b", {}, c.title), " ", el("span", { class: "badge" }, c.confidence + " confidence")),
      el("div", {}, c.explanation),
      el("div", { class: "evidence" }, c.evidence.map((e) => el("div", {},
        e.what + ": ", el("code", {}, String(e.value)),
        e.reference !== null && e.reference !== undefined ? [" (before: ", el("code", {}, String(e.reference)), ")"] : "",
        " at block " + e.block))),
      el("div", { class: "small" }, el("b", {}, "Next step: "), c.fix)));
  }
  wrap.append(el("h2", {}, "All findings"));
  for (const f of d.findings) {
    wrap.append(el("div", { class: "finding " + f.severity },
      el("div", {}, el("span", { class: "sev " + f.severity }, f.severity), " ", f.title),
      el("div", { class: "evidence" }, Object.entries(f.evidence).map(([k, v]) => el("span", {},
        k + "=", el("code", {}, String(v)), " "))),
      f.suggestion ? el("div", { class: "small" }, f.suggestion) : null));
  }
  if (!d.findings.length) wrap.append(el("p", { class: "ok" }, "No problems found."));
  wrap.append(baselineBox(netuid, hotkey, d));
  return wrap;
}

// Personal baseline: kept in this browser only, compared with the next check.
function baselineBox(netuid, hotkey, d) {
  const key = "nd-baseline:" + netuid + ":" + hotkey;
  const box = el("div", { class: "card", style: "margin-top:24px" });
  const now = { at: Date.now(), score: d.score, rank: d.metrics.eviction_rank,
    emission: d.metrics.emission_rao, incentive: d.metrics.incentive,
    block: d.data.block };
  const render = () => {
    const saved = JSON.parse(localStorage.getItem(key) || "null");
    box.replaceChildren(el("h3", { style: "margin-top:0" }, "Personal baseline"));
    if (!saved) {
      box.append(el("p", { class: "small muted" }, "Save this check before you change the miner, then come back to see what moved. It stays in this browser."));
    } else {
      const rows = [["Health score", saved.score, now.score], ["Place in line", saved.rank, now.rank],
        ["Emission (alpha per epoch)", saved.emission / 1e9, now.emission / 1e9],
        ["Incentive", saved.incentive, now.incentive]];
      box.append(el("p", { class: "small muted" }, "Saved " + new Date(saved.at).toLocaleString() + " at block " + saved.block + "."),
        el("table", {}, el("tr", {}, el("th", {}, ""), el("th", { class: "num" }, "Then"), el("th", { class: "num" }, "Now")),
          rows.map(([n, a, b]) => el("tr", {}, el("td", {}, n), el("td", { class: "num" }, a === null || a === undefined ? "-" : +Number(a).toFixed(4)),
            el("td", { class: "num" }, b === null || b === undefined ? "-" : +Number(b).toFixed(4))))),
        el("p", { class: "small muted" }, "A change here includes whatever moved on the whole subnet; compare with the subnet median above."));
    }
    box.append(el("div", { class: "row", style: "margin-top:8px" },
      el("button", { class: "ghost", onclick: () => { localStorage.setItem(key, JSON.stringify(now)); render(); } },
        saved ? "Replace baseline" : "Save baseline"),
      saved ? el("button", { class: "ghost", onclick: () => { localStorage.removeItem(key); render(); } }, "Forget it") : null));
  };
  render();
  return box;
}

async function xrayView(netuid, hotkey) {
  const x = await api("xray/" + netuid + "/" + hotkey);
  const wrap = el("div", {}, el("p", {}, el("b", {}, x.headline)));
  if (x.baseline_blocks) {
    wrap.append(el("p", { class: "small muted" }, "Earlier = blocks " + x.baseline_blocks[0] + "-" + x.baseline_blocks[1] +
      ", now = block " + x.block + ". Weight is the share of each validator's weights that goes to this miner."));
  }
  if (x.validators.length) {
    wrap.append(el("div", { class: "scroll" }, el("table", {},
      el("tr", {}, el("th", {}, "Validator"), el("th", { class: "num" }, "Earlier"), el("th", { class: "num" }, "Now"),
        el("th", {}, "Status"), el("th", { class: "num" }, "Share of earlier support"), el("th", {}, "Why")),
      x.validators.map((v) => el("tr", {},
        el("td", {}, "UID " + v.uid + " ", el("span", { class: "muted small" }, fmt.short(v.hotkey))),
        el("td", { class: "num" }, v.weight_before.toFixed(4)), el("td", { class: "num" }, v.weight_now.toFixed(4)),
        el("td", { class: v.status === "stopped" ? "critical" : v.status === "reduced" ? "warn" : "ok" }, v.status),
        el("td", { class: "num" }, fmt.pct(v.share_of_previous_weight)),
        el("td", { class: "small" }, v.reason || ""))))));
  }
  if (x.commit_reveal) wrap.append(el("p", { class: "notice" }, "This subnet uses commit-reveal, so weights on chain lag the validators' current scores."));
  wrap.append(el("p", { class: "small muted" }, "Validator weights are recorded since 23 December 2026, so the X-Ray covers the time since then."));
  return wrap;
}

async function simView(netuid, hotkey) {
  const wrap = el("div", {});
  const input = el("input", { type: "number", value: "15", min: "-99", max: "1000", step: "1",
    style: "width:110px;padding:8px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--fg)" });
  const out = el("div", {});
  const run = async () => {
    out.replaceChildren(el("p", { class: "muted" }, "Simulating..."));
    try {
      const s = await api("survival/" + netuid + "/" + hotkey + "?change=" + encodeURIComponent(input.value || 0));
      out.replaceChildren(simTable(s));
    } catch (e) { out.replaceChildren(el("p", { class: "err" }, e.message)); }
  };
  wrap.append(el("p", {}, "Where would this neuron stand if its emission changed, or if registrations sped up?"),
    el("div", { class: "row" }, el("label", {}, "Also try emission change (%) ", input), el("button", { onclick: run }, "Simulate")), out);
  run();
  return wrap;
}

function simTable(s) {
  const label = (x) => x.rate_change_pct ? "Registrations +" + x.rate_change_pct + "%" :
    x.emission_change_pct ? "Emission " + (x.emission_change_pct > 0 ? "+" : "") + x.emission_change_pct + "%" : "Now";
  const risk = (x) => !x.rank ? "-" : x.eta_hours !== null && x.eta_hours <= 1 ? "critical" : x.rank <= 3 || (x.eta_hours !== null && x.eta_hours <= 2) ? "warn" : "ok";
  return el("div", {},
    el("div", { class: "scroll" }, el("table", {},
      el("tr", {}, el("th", {}, "Scenario"), el("th", { class: "num" }, "Place in line"), el("th", { class: "num" }, "Time left"), el("th", {}, "")),
      s.scenarios.map((x) => el("tr", {}, el("td", {}, label(x)), el("td", { class: "num" }, x.rank ? x.rank + " / " + x.candidates : "-"),
        el("td", { class: "num" }, x.eta_hours !== null ? "about " + x.eta_hours.toFixed(1) + " h" : "-"),
        el("td", { class: risk(x) }, risk(x) === "ok" ? "outside the warning zone" : risk(x) === "-" ? "" : risk(x)))))),
    el("h3", {}, "To get out of the front of the line"),
    el("ul", {}, s.targets.map((t) => el("li", {},
      t.emission_rao === null ? "Outside the first " + t.places + ": not possible, fewer candidates than that." :
      t.already ? "Outside the first " + t.places + ": already." :
      t.change_pct === null ? "Outside the first " + t.places + ": needs " + (t.emission_rao <= 1 ? "any emission above zero" : (t.emission_rao / 1e9).toFixed(4) + " alpha per epoch") + " (it earns nothing now)." :
      "Outside the first " + t.places + ": emission +" + t.change_pct.toFixed(1) + "% (" + (t.emission_rao / 1e9).toFixed(4) + " alpha per epoch)."))),
    el("p", { class: "small muted" }, s.assumptions.join(" ") + " A simulation is a conditional estimate, not a promise."));
}

async function timelineView(netuid, hotkey) {
  const t = await api("timeline/" + netuid + "/" + hotkey);
  if (!t.events.length) return el("p", { class: "muted" }, "Nothing has changed for this hotkey in the recording.");
  return el("table", {}, t.events.map((e) => el("tr", {}, el("td", { class: "small" }, fmt.time(e.at)),
    el("td", {}, e.kind.replace(/_/g, " ")), el("td", { class: "small muted" }, JSON.stringify(e.detail)))));
}

// ---------------------------------------------------------------- replay
async function replay() {
  busy("Loading the recorded incident...");
  let r;
  try { r = await api("replay"); } catch (e) { fail(e); return; }
  const frames = r.frames;
  const slider = el("input", { type: "range", min: 0, max: frames.length - 1, value: 0, "aria-label": "Snapshot" });
  const playBtn = el("button", {}, "Play");
  const panel = el("div", {});
  const chart = el("div", {});
  let timer = null;
  const alertAt = (f) => r.alerts.filter((a) => a.block <= f.block);
  const draw = () => {
    const i = +slider.value, f = frames[i];
    const sent = alertAt(f);
    panel.replaceChildren(
      el("p", { class: "small muted" }, fmt.time(f.at) + " · block " + f.block + " · snapshot " + (i + 1) + " of " + frames.length),
      el("div", { class: "stats" },
        stat(f.registered ? f.score : "gone", f.registered ? "health score" : "deregistered"),
        stat(f.rank ? f.rank + " / " + f.candidates : f.registered ? "immune" : "-", "place in line"),
        stat(f.eta_hours ? "about " + f.eta_hours + " h" : "-", "estimated time left"),
        stat(f.validators_weighting ?? "-", "validators weighting it"),
        stat(f.emission_alpha === null ? "-" : f.emission_alpha.toFixed(4), "emission, alpha per epoch")),
      el("h3", {}, "Alerts sent so far"),
      sent.length ? el("ul", {}, sent.map((a) => el("li", { class: a.severity === "critical" ? "critical" : a.severity === "warn" ? "warn" : "" },
        fmt.time(a.at) + " · " + a.title))) : el("p", { class: "muted small" }, "None yet."),
      !f.registered && r.summary.warning_lead_hours ? el("p", { class: "notice" },
        "Deregistered. Neuron Doctor's eviction warning came " + r.summary.warning_lead_hours[0] + "-" + r.summary.warning_lead_hours[1] +
        " h before, and the first problem (" + (r.summary.first_problem || "").replace(/_/g, " ").toLowerCase() + ") was flagged " +
        r.summary.first_problem_lead_hours + " h before.") : null,
    );
    chart.replaceChildren(rankChart(frames, i, r.alerts));
  };
  slider.addEventListener("input", draw);
  playBtn.addEventListener("click", () => {
    if (timer) { clearInterval(timer); timer = null; playBtn.textContent = "Play"; return; }
    if (+slider.value >= frames.length - 1) slider.value = 0;
    playBtn.textContent = "Pause";
    timer = setInterval(() => {
      if (+slider.value >= frames.length - 1) { clearInterval(timer); timer = null; playBtn.textContent = "Play"; return; }
      slider.value = +slider.value + 1; draw();
    }, 120);
  });
  const jump = (pred, label) => el("button", { class: "ghost", onclick: () => {
    const k = frames.findIndex(pred); if (k >= 0) { slider.value = k; draw(); } } }, label);
  const firstWarn = r.alerts.find((a) => a.code === "EVICTION_RISK");
  app.replaceChildren(
    el("h1", {}, "Watch a real eviction"),
    el("p", { class: "lead" }, (r.notes.story || "A recorded incident") + ". Subnet " + r.netuid + ", hotkey " + fmt.short(r.hotkey) +
      ". Every frame is a snapshot the collector recorded from the chain; the alerts are what the engine sends when it replays them."),
    el("div", { class: "player" }, playBtn, slider,
      firstWarn ? jump((f) => f.block >= firstWarn.block, "First warning") : null,
      jump((f) => !f.registered, "Deregistration")),
    chart, panel,
    el("p", { class: "small muted" }, "Rebuild this dataset yourself from public chain data with the demo-dataset workflow on GitHub."));
  draw();
}

function rankChart(frames, at, alerts) {
  const W = 880, H = 180, P = 30;
  const ranks = frames.map((f) => f.rank || null);
  const maxR = Math.max(10, ...ranks.filter(Boolean).map((r) => Math.min(r, 60)));
  const x = (i) => P + (i / Math.max(1, frames.length - 1)) * (W - 2 * P);
  const y = (r) => P / 2 + (Math.min(r, maxR) / maxR) * (H - P);
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 " + W + " " + (H + 10));
  svg.setAttribute("class", "chart");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Place in the eviction line over time (lower is closer to eviction)");
  const add = (tag, attrs) => { const e = document.createElementNS(ns, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); svg.append(e); return e; };
  add("line", { x1: P, x2: W - P, y1: y(3), y2: y(3), stroke: "var(--warn)", "stroke-dasharray": "4 4" });
  const lbl = add("text", { x: P, y: y(3) - 4 }); lbl.textContent = "warning zone (place 3)";
  let d = "";
  ranks.forEach((r, i) => { if (r) d += (d && ranks[i - 1] ? "L" : "M") + x(i).toFixed(1) + " " + y(r).toFixed(1); });
  add("path", { d, fill: "none", stroke: "var(--accent)", "stroke-width": 2 });
  for (const a of alerts) {
    const i = frames.findIndex((f) => f.block >= a.block);
    if (i < 0) continue;
    add("circle", { cx: x(i), cy: H - 4, r: 4, fill: a.severity === "critical" ? "var(--bad)" : a.severity === "warn" ? "var(--warn)" : "var(--muted)" });
  }
  add("line", { x1: x(at), x2: x(at), y1: 0, y2: H, stroke: "var(--fg)", "stroke-opacity": .4 });
  const t1 = add("text", { x: P, y: H + 8 }); t1.textContent = "place in line (top = next to go); dots = alerts";
  return svg;
}

// ---------------------------------------------------------------- accuracy
async function accuracy() {
  busy("Loading the accuracy report...");
  let a;
  try { a = await api("accuracy"); } catch (e) { fail(e); return; }
  app.replaceChildren(
    el("h1", {}, "How accurate is it?"),
    el("p", { class: "lead" }, "Replay feeds recorded mainnet snapshots through the same checks and alert engine that run live, then checks every deregistration that happened."),
    el("div", { class: "stats" }, stat(a.totals.observed.toLocaleString("en"), "deregistrations observed"),
      stat(a.totals.scored.toLocaleString("en"), "scored"), stat(fmt.pct(a.totals.recall), "warned in advance (recall)")),
    el("div", { class: "scroll" }, el("table", {},
      el("tr", {}, ["Subnet", "Observed", "Scored", "Recall", "Median lead", "Unneeded / hotkey-week"].map((h, k) => el("th", { class: k ? "num" : "" }, h))),
      a.subnets.map((s) => el("tr", {}, el("td", {}, s.netuid), el("td", { class: "num" }, s.deregistrations_observed),
        el("td", { class: "num" }, s.deregistrations_evaluated), el("td", { class: "num" }, fmt.pct(s.recall)),
        el("td", { class: "num" }, fmt.n(s.median_lead_hours) + "-" + fmt.n(s.median_lead_hours_upper) + " h"),
        el("td", { class: "num" }, fmt.n(s.unnecessary_per_hotkey_week, 2)))))),
    el("h2", {}, "Method and limits"),
    el("ul", {}, (a.method || []).map((m) => el("li", {}, m))),
    el("p", { class: "small muted" }, "Generated " + (a.generated_at || "") + " from " + (a.window || "the recording") + ". Full method: docs/accuracy.md on GitHub."));
}

// ---------------------------------------------------------------- integrations
function integrations() {
  app.replaceChildren(
    el("h1", {}, "Use it your way"),
    el("p", { class: "lead" }, "The web page, the command line, Telegram, Grafana and AI agents all use the same diagnosis engine and the same recorded data."),
    el("h2", {}, "Command line"),
    el("pre", {}, "git clone https://github.com/kemevo/Neuron-Doctor && cd Neuron-Doctor\npip install -e .\nneuron-doctor check 13 <hotkey>\nneuron-doctor xray 13 <hotkey>\nneuron-doctor survival 13 <hotkey> --change 25"),
    el("h2", {}, "Self-hosted collector, Telegram and Grafana"),
    el("pre", {}, "cp deploy/config.docker.yaml config.yaml\ndocker compose up -d collector\ndocker compose --profile dashboard up -d"),
    el("h2", {}, "AI agents (MCP)"),
    el("pre", {}, "claude mcp add neuron-doctor -- neuron-doctor mcp --db data/neuron-doctor.sqlite"),
    el("p", {}, "Seven read-only tools: check_neuron, find_hotkey, get_eviction_line, simulate_survival, validator_xray, get_incident_timeline, list_subnets. An agent skill (SKILL.md) tells the agent how to report them."),
    el("h2", {}, "JSON API"),
    el("p", {}, "Every page here is built on the read-only API. ", el("a", { href: "/api/docs" }, "API reference")));
}

// ---------------------------------------------------------------- router
function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/");
  window.scrollTo(0, 0);
  if (parts[0] === "check" && parts[1]) return check(parts[1], parts[2]);
  if (parts[0] === "replay") return replay();
  if (parts[0] === "accuracy") return accuracy();
  if (parts[0] === "integrations") return integrations();
  return home();
}
window.addEventListener("hashchange", route);
route();
