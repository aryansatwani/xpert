/* ======================================================================  F1 Fantasy
   Race hub, team planner, calendar (flags + track maps), circuits, grid simulator, chips and track record.
   "Explain simply" rewrites every recommendation in plain English. */
const F1 = { m: null, by: {}, team: null, best: null, track: null, circ: {}, grid: null, scen: 0, edit: false,
             pick: new Set(), charts: {}, timer: null, cfg: {} };

const fSimple = () => $("#f1Simple").checked;
const money = v => `$${Number(v).toFixed(1)}m`;
const fpct = v => `${Math.round((v || 0) * 100)}%`;
const flag = (iso, w = 32) => iso ? `<img class="f1-flag" src="https://flagcdn.com/w80/${esc(iso)}.png" alt="" width="${w}" height="${Math.round(w * 2 / 3)}" loading="lazy">` : "";
const trackSvg = (path, cls = "") => path ? `<svg class="f1-track ${cls}" viewBox="0 0 100 100" aria-hidden="true"><path d="${esc(path)}"/></svg>` : "";
const teamChip = (p, drs) => `<span class="f1-chipteam ${drs ? "drs" : ""}" style="--tc:${p.colour}" title="${esc(p.name)} · ${money(p.price)}">${esc(p.code)}</span>`;
const nextRace = () => F1.m && F1.m.races.find(r => r.gameday === F1.m.upcoming[0]);
const raceIdx = gd => F1.m.upcoming.indexOf(gd);
const xpAt = (p, gd) => { const i = raceIdx(gd); return i >= 0 ? p.xp[i] : null; };

function f1Status(msg, kind) {
  const el = $("#f1Status");
  if (msg === "stale") return;
  if (!msg) { el.hidden = true; return; }
  el.hidden = false;
  el.className = "status" + (kind === "error" ? " error" : "");
  el.innerHTML = (kind === "load" ? '<span class="spin"></span>' : "") + esc(msg);
}
async function f1api(path, opts) {
  const gen = state.gen;
  const r = await fetch(path, opts);
  if (state.gen !== gen || state.comp !== "f1") throw Object.assign(new Error("stale"), { stale: true });
  if (r.status === 401) { location.href = "/login"; throw new Error("Please sign in."); }
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (state.gen !== gen) throw Object.assign(new Error("stale"), { stale: true });
  if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
function localTime(iso, opts = { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) {
  return new Date(iso).toLocaleString([], opts);
}
function countdown(iso) {
  const ms = new Date(iso) - Date.now();
  if (ms <= 0) return "locked";
  const d = Math.floor(ms / 864e5), h = Math.floor(ms / 36e5) % 24, m = Math.floor(ms / 6e4) % 60;
  return `${d}d ${h}h ${m}m`;
}

/* ---------------------------------------------------------------- loading */
async function f1Load() {
  try {
    const cfg = await fetch("/api/config").then(r => r.json()).catch(() => ({}));
    F1.cfg = cfg.f1 || {};
    $("#f1Simple").checked = UI.state.f1Simple ?? true;
    if (F1.cfg.horizon) $("#f1Horizon").value = String(F1.cfg.horizon);
    $("#f1Ft").value = UI.state.f1Ft ?? "";
    f1Status("Simulating every remaining race weekend 4,000 times (the first run downloads 12 seasons of results, about a minute)…", "load");
    F1.m = await f1api("/api/f1/overview");
    F1.by = Object.fromEntries(F1.m.players.map(p => [p.id, p]));
    F1.best = null; F1.track = null; F1.circ = {}; F1.grid = null;
    f1RenderStatic();
    await f1LoadTeam();
    f1Status();
    const tab = UI.state.f1tab || "hub";
    $(`#f1Tabs button[data-f1tab="${tab}"]`)?.click();
  } catch (e) { f1Status(e.message, "error"); }
}
async function f1LoadTeam() {
  const q = new URLSearchParams({ horizon: $("#f1Horizon").value, simple: fSimple() ? "1" : "0" });
  if ($("#f1Ft").value !== "") q.set("ft", $("#f1Ft").value);
  F1.team = await f1api(`/api/f1/team?${q}`);
  F1.edit = F1.edit || !!F1.team.needs_squad;
  f1RenderHub(); f1RenderTeam(); f1RenderChips();
}
function f1RenderStatic() { f1RenderHub(); f1RenderCalendar(); f1RenderDrivers(); }

$$("#f1Tabs button").forEach(b => b.addEventListener("click", () => {
  $$("#f1Tabs button").forEach(x => x.classList.toggle("active", x === b));
  $$(".f1tab").forEach(s => (s.hidden = s.id !== "f1-" + b.dataset.f1tab));
  uiSave("f1tab", b.dataset.f1tab);
  const t = b.dataset.f1tab;
  if (!F1.m) return;
  if (t === "circuits" && !F1.circ.cur) f1LoadCircuit((nextRace() || F1.m.races[0]).circuit);
  if (t === "grid" && !F1.grid) f1LoadGrid();
  if (t === "best" && !F1.best) f1LoadBest();
  if (t === "track" && !F1.track) f1LoadTrack();
}));
$("#f1Simple").addEventListener("change", () => {
  uiSave("f1Simple", $("#f1Simple").checked);
  if (!F1.m) return;
  f1RenderStatic();
  if (F1.circ.cur) f1RenderCircuit();
  if (F1.grid) f1RenderGrid();
  if (F1.best) f1RenderBest();
  if (F1.track) f1RenderTrack();
  f1LoadTeam().catch(e => f1Status(e.message, "error"));
});
$("#f1Horizon").addEventListener("change", () => {
  fetch("/api/f1/team", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ horizon: +$("#f1Horizon").value }) });
  f1Go();
});
$("#f1Ft").addEventListener("change", () => { uiSave("f1Ft", $("#f1Ft").value); f1Go(); });
$("#f1Go").addEventListener("click", () => f1Go());
$("#f1Refresh").addEventListener("click", async () => {
  f1Status("Re-downloading prices, results and the calendar…", "load");
  await fetch("/api/refresh", { method: "POST" });
  f1Load();
});
async function f1Go() {
  f1Status("Re-planning your team…", "load");
  try { await f1LoadTeam(); f1Status(); } catch (e) { f1Status(e.message, "error"); }
}

/* plain-English one-liner for any driver/team at a race (client side, mirrors the server's wording) */
function quickStory(p, gd) {
  const i = raceIdx(gd), pr = p.proj[i];
  if (!pr) return "";
  if (p.kind === "constructor") {
    return fSimple()
      ? `Scores from both cars. Both make the top-10 in qualifying ${fpct(pr.p_both_q3)} of the time; ${fpct(pr.p_dnf_any)} chance a car retires.`
      : `both-Q3 ${fpct(pr.p_both_q3)} · any-DNF ${fpct(pr.p_dnf_any)} · extras ${pr.extra >= 0 ? "+" : ""}${f1(pr.extra)}/race`;
  }
  if (!fSimple()) return `grid ~P${f1(pr.exp_grid)} · win ${fpct(pr.p_win)} · podium ${fpct(pr.p_podium)} · top-10 ${fpct(pr.p_points)} · DNF ${fpct(pr.p_dnf)}`;
  let s = `Should start around P${Math.max(1, Math.round(pr.exp_grid))}`;
  if (pr.p_win >= 0.12) s += ` and wins ${fpct(pr.p_win)} of our simulated races.`;
  else if (pr.p_podium >= 0.2) s += ` with a ${fpct(pr.p_podium)} chance of a podium.`;
  else if (pr.p_points >= 0.35) s += ` and scores (top 10) ${fpct(pr.p_points)} of the time.`;
  else s += ".";
  if (pr.p_dnf >= 0.2) s += ` ${fpct(pr.p_dnf)} chance of not finishing.`;
  return s;
}
function bar(pr) {
  const tot = Math.max(1, (pr.xp_quali || 0) + (pr.xp_sprint || 0) + Math.max(0, pr.xp_race || 0));
  const w = v => `${Math.max(0, (v || 0) / tot * 100)}%`;
  return `<div class="f1-bar" title="Qualifying ${f1(pr.xp_quali)} · Sprint ${f1(pr.xp_sprint)} · Race ${f1(pr.xp_race)}"><i class="q" style="width:${w(pr.xp_quali)}"></i><i class="s" style="width:${w(pr.xp_sprint)}"></i><i class="r" style="width:${w(pr.xp_race)}"></i></div>`;
}
const barLegend = `<div class="f1-legend"><span><i style="background:#8f8fa3"></i>Qualifying</span><span><i style="background:#ffd23f"></i>Sprint</span><span><i style="background:#e10600"></i>Race</span></div>`;

/* ---------------------------------------------------------------- race hub */
function f1RenderHub() {
  const el = $("#f1-hub"), m = F1.m;
  if (!m) return;
  const r = nextRace();
  if (!r) { el.innerHTML = `<div class="empty"><h2>Season complete</h2><p>No races left to plan.</p></div>`; return; }
  const live = m.races.find(x => x.locked && !x.done);
  const sessions = r.sessions.slice().sort((a, b) => a.start.localeCompare(b.start));
  const pf = r.profile || {};
  const simple = fSimple();
  const gridTxt = !pf.known ? "–" : simple
    ? ({ high: "Matters a lot", average: "Matters a fair bit", low: "Matters less" }[pf.grid_vs_avg])
    : `ρ ${f2(pf.grid_importance)}`;
  const advice = F1.team && !F1.team.needs_squad ? F1.team.advice : null;
  const scratch = F1.team && F1.team.needs_squad ? F1.team.scratch : null;
  const top = m.players.filter(p => p.kind === "driver").sort((a, b) => b.xp[0] - a.xp[0]).slice(0, 6);
  const topC = m.players.filter(p => p.kind === "constructor").sort((a, b) => b.xp[0] - a.xp[0]).slice(0, 3);
  el.innerHTML = `
    ${live ? `<div class="banner" style="border-left-color:#ffd23f">${flag(live.iso, 24)} <b>${esc(live.name)}</b> is under way: teams are locked until it finishes. Everything below is for the next race.</div>` : ""}
    <div class="f1-hero">
      <div>
        <div class="f1-round">Round ${r.round} ${r.sprint ? '<span class="f1-badge sprint">Sprint weekend</span>' : ""}</div>
        <h2>${esc(r.name)}</h2>
        <div class="where">${flag(r.iso, 36)} <span>${esc(r.circuit_label || "")} · ${esc(r.locality || "")}, ${esc(r.country || "")}</span></div>
        <div class="f1-sessions">${sessions.map(s => `<div class="f1-sess ${s.type.startsWith("Sprint") ? "sprint" : ""}"><b>${esc(s.type === "Sprint Qualifying" ? "Sprint" : s.type)}</b><span>${localTime(s.start)}</span></div>`).join("")}</div>
        <div class="f1-count">Team deadline (start of the first session): <b id="f1Count">${countdown(r.deadline)}</b> <span class="muted">· ${localTime(r.deadline)} your time</span></div>
      </div>
      <div>${trackSvg(r.track, "big")}</div>
    </div>
    <div class="tiles">
      <div class="tile"><div class="k">${simple ? "Type of track" : "Track type"}</div><div class="v" style="font-size:20px">${esc((m.type_text[r.type] || r.type).split(" (")[0])}</div></div>
      <div class="tile"><div class="k">Lap length</div><div class="v">${r.track_km ? r.track_km.toFixed(2) + " km" : "–"}</div></div>
      <div class="tile"><div class="k">${simple ? "Starting position" : "Grid → finish"}</div><div class="v" style="font-size:22px">${gridTxt}</div></div>
      <div class="tile"><div class="k">${simple ? "Won from pole" : "Pole → win"}</div><div class="v">${pf.known ? fpct(pf.pole_win_rate) : "–"}</div></div>
      <div class="tile"><div class="k">${simple ? "Cars that retire" : "DNF rate"}</div><div class="v">${pf.known ? fpct(pf.dnf_rate) : "–"}</div></div>
    </div>
    <div class="f1-advice">
      ${advice ? advice.map((l, i) => `<p class="${i === 0 ? "lead" : ""}">${esc(l)}</p>`).join("")
        : scratch ? `<p class="lead">You haven't entered your F1 Fantasy team yet.</p>
            <p>${simple ? "If you were starting from scratch with $100m, this is the team we'd pick for this race:" : "Best $100m team (from scratch):"}
            ${scratch.team.map(i => teamChip(F1.by[i], i === scratch.drs)).join(" ")} · ${f1(scratch.xp_next)} pts expected · ${money(scratch.cost)}</p>
            <p><button class="btn btn-primary" type="button" onclick="document.querySelector('#f1Tabs button[data-f1tab=team]').click()">Enter my team</button></p>`
        : `<p>Loading recommendations…</p>`}
    </div>
    <div class="card">
      <div class="card-h"><h3>${simple ? "Who should score the most here" : "Top projections"}</h3><span class="muted">${simple ? "Average fantasy points across 4,000 simulated weekends" : "mean xP over 4,000 sims"}</span></div>
      ${barLegend}
      <div class="f1-grid-cards">${top.concat(topC).map(p => {
        const pr = p.proj[0];
        return `<div class="f1-card" style="--tc:${p.colour}">
          <div class="row"><div><div class="code">${esc(p.code)}</div><div class="nm">${esc(p.name)}</div><div class="tm">${esc(p.kind === "driver" ? p.team : "Constructor")} · ${money(p.price)}</div></div>
          <div class="xp">${f1(pr.xp)}<span class="muted" style="font-size:12px"> pts</span></div></div>
          ${bar(pr)}<div class="story">${esc(quickStory(p, r.gameday))}</div></div>`;
      }).join("")}</div>
    </div>
    ${simple && F1.m.glossary ? `<div class="card"><div class="card-h"><h3>New to F1 Fantasy? The basics</h3></div>
      <div class="f1-glossary">${F1.m.glossary.map(([k, v]) => `<div><b>${esc(k)}</b> · ${esc(v)}</div>`).join("")}</div></div>` : ""}`;
  clearInterval(F1.timer);
  F1.timer = setInterval(() => { const c = $("#f1Count"); if (c) c.textContent = countdown(r.deadline); }, 30000);
}

/* ---------------------------------------------------------------- calendar */
function f1RenderCalendar() {
  const m = F1.m, nxt = nextRace();
  $("#f1-calendar").innerHTML = `<div class="card-h"><h3>2026 calendar</h3><span class="muted">Click a race for its circuit history</span></div>
    <div class="f1-cal">${m.races.map(r => {
      const status = r.done ? '<span class="f1-badge done">Finished</span>' : r.locked ? '<span class="f1-badge red">Live / locked</span>' : r === nxt ? '<span class="f1-badge red">Next</span>' : "";
      const pod = r.podium && r.podium.length ? `<div class="pod">🏆 ${r.podium.map((x, i) => `${i + 1}. ${esc(x.name)}`).join(" · ")}</div>` : "";
      return `<div class="f1-race ${r.done ? "done" : ""} ${r === nxt ? "next" : ""}" data-circuit="${esc(r.circuit)}" role="button" tabindex="0">
        <div><div class="rn">Round ${r.round} ${r.sprint ? '<span class="f1-badge sprint">Sprint</span>' : ""}</div>
          <div class="nm">${flag(r.iso, 24)} ${esc(r.name.replace(" Grand Prix", " GP"))}</div>
          <div class="dt">${esc(r.locality || "")} · ${r.date ? new Date(r.date + "T12:00:00Z").toLocaleDateString([], { day: "numeric", month: "short" }) : ""}</div>
          <div style="margin-top:6px">${status}</div>${pod}</div>
        ${trackSvg(r.track)}</div>`;
    }).join("")}</div>`;
  $$("#f1-calendar .f1-race").forEach(c => {
    const go = () => { $('#f1Tabs button[data-f1tab="circuits"]').click(); f1LoadCircuit(c.dataset.circuit); };
    c.addEventListener("click", go);
    c.addEventListener("keydown", e => { if (e.key === "Enter") go(); });
  });
}

/* ---------------------------------------------------------------- drivers & constructors */
F1.sort = { key: "xp0", asc: false };
function f1RenderDrivers() {
  const m = F1.m, simple = fSimple(), T = m.upcoming.length;
  const H = Math.min(+$("#f1Horizon").value || 3, T);
  const val = (p, k) => k === "xp0" ? p.xp[0] : k === "xpH" ? p.xp.slice(0, H).reduce((a, b) => a + b, 0)
    : k === "value" ? p.xp.slice(0, H).reduce((a, b) => a + b, 0) / p.price : k.startsWith("pr.") ? (p.proj[0] || {})[k.slice(3)] : p[k];
  const sorter = (a, b) => (F1.sort.asc ? 1 : -1) * ((val(a, F1.sort.key) ?? -1e9) - (val(b, F1.sort.key) ?? -1e9));
  const cols = [
    ["price", simple ? "Price" : "$", p => money(p.price)],
    ["xp0", simple ? "Points next race" : "xP next", p => f1(p.xp[0])],
    ["xpH", simple ? `Points next ${H}` : `xP ${H}`, p => f1(val(p, "xpH"))],
    ["value", simple ? "Points per $m" : "xP/$m", p => f2(val(p, "value"))],
    ["pts_per_race", simple ? "Avg this season" : "Pts/race", p => f1(p.pts_per_race)],
    ["selected", simple ? "Picked by" : "Sel%", p => Math.round(p.selected) + "%"],
  ];
  const dcols = cols.concat([
    ["pr.exp_grid", simple ? "Usually starts" : "E[grid]", p => "P" + f1(p.proj[0].exp_grid)],
    ["pr.p_win", "Win", p => fpct(p.proj[0].p_win)], ["pr.p_podium", "Podium", p => fpct(p.proj[0].p_podium)],
    ["pr.p_dnf", simple ? "Crash/retire" : "DNF", p => fpct(p.proj[0].p_dnf)],
  ]);
  const table = (rows, cs, kind) => `<div class="f1-scroll"><table class="tbl sortable"><thead><tr><th>${kind}</th>${cs.map(c => `<th class="num ${F1.sort.key === c[0] ? "sorted" + (F1.sort.asc ? " asc" : "") : ""}" data-k="${c[0]}">${c[1]}</th>`).join("")}</tr></thead>
    <tbody>${rows.slice().sort(sorter).map(p => `<tr title="${esc(quickStory(p, m.upcoming[0]))}"><td><span class="f1-tc" style="background:${p.colour}"></span><b>${esc(p.code)}</b> ${esc(p.name)}${p.kind === "driver" ? ` <span class="muted">${esc(p.team)}</span>` : ""}</td>${cs.map(c => `<td class="num">${c[2](p)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  $("#f1-drivers").innerHTML = `
    ${simple ? `<div class="banner">“Points” are the average fantasy points we expect, from simulating each race weekend thousands of times using this season's results and each track's history. Hover a row for a one-line summary. Click a column to sort.</div>` : ""}
    <div class="card"><div class="card-h"><h3>Drivers</h3><span class="muted">Next race: ${esc(nextRace()?.name || "")}</span></div>${table(m.players.filter(p => p.kind === "driver"), dcols, "Driver")}</div>
    <div class="card"><div class="card-h"><h3>Constructors</h3></div>${table(m.players.filter(p => p.kind === "constructor"), cols, "Team")}</div>`;
  $$("#f1-drivers th[data-k]").forEach(th => th.addEventListener("click", () => {
    F1.sort = { key: th.dataset.k, asc: F1.sort.key === th.dataset.k ? !F1.sort.asc : false };
    f1RenderDrivers();
  }));
}

/* ---------------------------------------------------------------- my team */
function f1RenderTeam() {
  const el = $("#f1-team"), t = F1.team, simple = fSimple();
  if (!t) return;
  if (F1.edit) return f1RenderBuilder();
  const by = F1.by;
  const sc = t.scenarios[F1.scen] || t.scenarios[0];
  const drsNext = sc ? sc.steps[0].drs : t.drs;
  el.innerHTML = `
    <div class="tiles">
      <div class="tile"><div class="k">Team value</div><div class="v">${money(t.value)}</div></div>
      <div class="tile"><div class="k">${simple ? "Money left" : "Bank"}</div><div class="v">${money(t.bank)}</div></div>
      <div class="tile"><div class="k">Free transfers</div><div class="v">${t.ft}</div></div>
      <div class="tile accent"><div class="k">${simple ? "Expected next race" : "xP next (best DRS)"}</div><div class="v">${f1(t.team_xp_next)}</div></div>
    </div>
    <div class="f1-advice">${t.advice.map((l, i) => `<p class="${i === 0 ? "lead" : ""}">${esc(l)}</p>`).join("")}</div>
    <div class="card"><div class="card-h"><h3>Your team</h3>
      <span><button class="btn btn-ghost" type="button" id="f1Edit">Edit team</button></span></div>
      ${barLegend}
      <div class="f1-grid-cards">${t.squad.map(row => {
        const p = by[row.id], pr = p.proj[0];
        return `<div class="f1-card" style="--tc:${p.colour}">
          <span class="verdict f1-badge ${row.verdict === "sell" ? "red" : ""}">${row.verdict === "sell" ? (simple ? "Swap out" : "SELL") : (simple ? "Keep" : "HOLD")}</span>
          <div class="code">${esc(p.code)}${row.id === drsNext ? ' <span class="f1-badge red" title="DRS Boost: double points">DRS</span>' : ""}</div>
          <div class="nm">${esc(p.name)}</div><div class="tm">${esc(p.kind === "driver" ? p.team : "Constructor")} · ${money(p.price)}</div>
          <div class="row" style="margin-top:6px"><span class="muted">${row.xp.map((x, i) => `${esc(t.races[i].name.replace(" Grand Prix", ""))}: <b style="color:#fff">${f1(x)}</b>`).join(" · ")}</span></div>
          ${bar(pr)}<div class="story">${esc(row.story)}</div></div>`;
      }).join("")}</div></div>
    <div class="card"><div class="card-h"><h3>${simple ? "Your plan, race by race" : "Transfer plans"}</h3>
      <span class="muted">${simple ? "Compare: our best plan, making just one swap now, or saving your swaps" : "weighted xP over horizon, net of hits"}</span></div>
      <div class="f1-scen-tabs">${t.scenarios.map((s, i) => `<button type="button" data-scen="${i}" class="${i === F1.scen ? "on" : ""}">${esc(s.label)} · ${f1(s.total)}</button>`).join("")}</div>
      ${sc ? `<div class="f1-steps">${sc.steps.map((st, i) => {
        const r = t.races[i];
        return `<div class="f1-step"><h4>${flag(r.iso, 22)} ${esc(r.name)} ${r.sprint ? '<span class="f1-badge sprint">Sprint</span>' : ""}
          <span class="muted" style="font-weight:400">· ${f1(st.xp)} pts expected${st.hits ? ` · ${st.hits} extra swap${st.hits > 1 ? "s" : ""} (−${st.hits * 10})` : ""}</span></h4>
          <div>${st.team.map(id => teamChip(by[id], id === st.drs)).join("")}</div>
          ${st.explain.length ? `<ul>${st.explain.map(e => `<li>${esc(e.text)}</li>`).join("")}</ul>`
            : `<div class="muted" style="margin-top:6px">${simple ? "No swaps: keep the same team" + (i === 0 ? " and save your free transfer." : ".") : "Roll."}</div>`}
          ${i === 0 && st.explain.length && F1.scen !== 2 ? `<button class="mini-btn on" type="button" id="f1Made" style="margin-top:8px">I've made these swaps</button>` : ""}
        </div>`;
      }).join("")}</div>` : `<p class="muted">No valid plan found.</p>`}
    </div>`;
  $("#f1Edit").addEventListener("click", () => { F1.edit = true; f1RenderBuilder(); });
  $$("#f1-team [data-scen]").forEach(b => b.addEventListener("click", () => { F1.scen = +b.dataset.scen; f1RenderTeam(); }));
  $("#f1Made")?.addEventListener("click", async () => {
    const st = sc.steps[0];
    const spent = st.team.reduce((a, i) => a + by[i].price, 0) - t.squad.reduce((a, r) => a + by[r.id].price, 0);
    await f1SaveTeam({ squad: st.team, bank: Math.round((t.bank - spent) * 10) / 10 });
  });
}

function f1RenderBuilder() {
  const el = $("#f1-team"), m = F1.m, simple = fSimple();
  const cur = F1.team && F1.team.squad ? F1.team.squad.map(r => r.id) : (F1.cfg.squad || []);
  if (!F1.pick.size) cur.forEach(i => F1.pick.add(i));
  const used = new Set(F1.cfg.chips_used || []);
  const card = p => `<div class="f1-card pick ${F1.pick.has(p.id) ? "sel" : ""}" style="--tc:${p.colour}" data-pick="${p.id}" role="button" tabindex="0">
      <div class="row"><div><div class="code">${esc(p.code)}</div><div class="tm">${esc(p.kind === "driver" ? p.name : "Constructor")}</div></div>
      <div style="text-align:right"><b>${money(p.price)}</b><div class="muted">${f1(p.xp[0])} pts</div></div></div></div>`;
  const drivers = m.players.filter(p => p.kind === "driver").sort((a, b) => b.price - a.price);
  const ctors = m.players.filter(p => p.kind === "constructor").sort((a, b) => b.price - a.price);
  el.innerHTML = `<div class="f1-builder">
    <div class="banner">${simple ? "Tap the 5 drivers and 2 teams that are in your F1 Fantasy team right now (open the F1 Fantasy app → My Team). Then enter how much money you have left and save. We'll remember it for next time."
      : "Select your current 5 drivers + 2 constructors, bank and used chips."}</div>
    <div class="card"><div class="card-h"><h3>Drivers <span class="muted" id="f1CntD"></span></h3></div><div class="f1-grid-cards">${drivers.map(card).join("")}</div></div>
    <div class="card"><div class="card-h"><h3>Constructors <span class="muted" id="f1CntC"></span></h3></div><div class="f1-grid-cards">${ctors.map(card).join("")}</div></div>
    <div class="card"><div class="card-h"><h3>Chips you've already used</h3></div>
      <div class="f1-row">${m.rules.chips.map(c => `<label style="display:flex;gap:6px;align-items:center"><input type="checkbox" class="f1ChipUsed" value="${c}" ${used.has(c) ? "checked" : ""}> ${esc(m.rules.chip_names[c])}</label>`).join("")}</div></div>
    <div class="f1-sticky">
      <span>Team cost: <b id="f1Cost"></b></span>
      <label>${simple ? "Money left (bank)" : "Bank"} $<input class="f1-input" id="f1Bank" inputmode="decimal" value="${F1.cfg.bank ?? ""}" placeholder="auto"></label>
      <button class="btn btn-primary" type="button" id="f1Save">Save my team</button>
      ${F1.team && !F1.team.needs_squad ? '<button class="btn btn-ghost" type="button" id="f1Cancel">Cancel</button>' : ""}
      <span class="muted" id="f1BuildMsg"></span>
    </div></div>`;
  const upd = () => {
    const ps = [...F1.pick].map(i => F1.by[i]).filter(Boolean);
    const d = ps.filter(p => p.kind === "driver").length, c = ps.length - d;
    $("#f1CntD").textContent = `${d}/5`; $("#f1CntC").textContent = `${c}/2`;
    const cost = ps.reduce((a, p) => a + p.price, 0);
    $("#f1Cost").textContent = money(cost);
    $("#f1Bank").placeholder = `auto (${money(Math.max(0, m.rules.budget - cost))})`;
    $("#f1Save").disabled = !(d === 5 && c === 2);
  };
  $$("#f1-team [data-pick]").forEach(c => {
    const toggle = () => {
      const id = +c.dataset.pick, p = F1.by[id];
      if (F1.pick.has(id)) F1.pick.delete(id);
      else {
        const same = [...F1.pick].filter(i => F1.by[i]?.kind === p.kind).length;
        if (same >= (p.kind === "driver" ? 5 : 2)) { $("#f1BuildMsg").textContent = `You already have ${p.kind === "driver" ? "5 drivers" : "2 constructors"}: tap one to remove it first.`; return; }
        F1.pick.add(id);
      }
      $("#f1BuildMsg").textContent = "";
      c.classList.toggle("sel", F1.pick.has(id)); upd();
    };
    c.addEventListener("click", toggle);
    c.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
  });
  $("#f1Save").addEventListener("click", () => {
    const bank = $("#f1Bank").value.trim();
    f1SaveTeam({ squad: [...F1.pick], bank: bank === "" ? null : parseFloat(bank),
                 chips_used: $$(".f1ChipUsed").filter(x => x.checked).map(x => x.value) });
  });
  $("#f1Cancel")?.addEventListener("click", () => { F1.edit = false; F1.pick.clear(); f1RenderTeam(); });
  upd();
}
async function f1SaveTeam(body) {
  f1Status("Saving your team and re-planning…", "load");
  try {
    const j = await f1api("/api/f1/team", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    F1.cfg = j.f1; F1.edit = false; F1.pick.clear(); F1.scen = 0;
    await f1LoadTeam();
    f1Status();
  } catch (e) { f1Status(e.message, "error"); }
}

/* ---------------------------------------------------------------- chips */
function f1RenderChips() {
  const el = $("#f1-chips"), t = F1.team, simple = fSimple();
  if (!t || t.needs_squad) { el.innerHTML = `<div class="empty"><h2>Enter your team first</h2><p>Chip timing depends on the team you already have. Add it on <b>My team</b>.</p></div>`; return; }
  const races = F1.m.races.filter(r => F1.m.upcoming.includes(r.gameday));
  el.innerHTML = `${simple ? `<div class="banner">Chips are one-off power-ups. Each can be used once a season, so timing matters. We worked out how many extra points each chip would add at every remaining race.</div>` : ""}
    <div class="f1-grid-cards" style="grid-template-columns:repeat(auto-fill,minmax(280px,1fr))">${t.chips.map(c => {
      const mx = Math.max(...(c.by_race || []).map(x => x.value), 1);
      const best = races.find(r => r.gameday === c.best_gameday);
      return `<div class="f1-chipcard"><h4><span>${esc(c.name)}</span><span class="f1-badge ${c.verdict === "now" || c.verdict === "use now" ? "red" : ""}">${esc(c.verdict === "now" ? "use this race" : c.verdict)}</span></h4>
        ${best ? `<div class="muted">${flag(best.iso, 20)} Best: <b style="color:#fff">${esc(best.name)}</b>${c.value != null ? ` · +${f1(c.value)} pts` : ""}</div>` : ""}
        <p style="margin:8px 0 0">${esc(c.text)}</p>
        ${c.by_race && c.by_race.length ? `<div class="f1-spark">${c.by_race.map(x => {
          const r = races.find(z => z.gameday === x.gameday);
          return `<i class="${x.gameday === c.best_gameday ? "top" : ""}" style="height:${Math.max(4, x.value / mx * 100)}%" title="${esc(r ? r.name : "")}: +${f1(x.value)}"></i>`;
        }).join("")}</div><div class="muted" style="font-size:11px;display:flex;justify-content:space-between"><span>${esc(races[0]?.name.replace(" Grand Prix", "") || "")}</span><span>${esc(races.at(-1)?.name.replace(" Grand Prix", "") || "")}</span></div>` : ""}
      </div>`;
    }).join("")}</div>`;
}

/* ---------------------------------------------------------------- circuits */
async function f1LoadCircuit(cid) {
  if (!cid) return;
  try {
    F1.circ.cur = cid;
    if (!F1.circ[cid]) {
      $("#f1-circuits").innerHTML = `<div class="status"><span class="spin"></span>Loading circuit history…</div>`;
      F1.circ[cid] = await f1api(`/api/f1/circuit/${encodeURIComponent(cid)}`);
    }
    f1RenderCircuit();
  } catch (e) { f1Status(e.message, "error"); }
}
function f1RenderCircuit() {
  const c = F1.circ[F1.circ.cur], m = F1.m, simple = fSimple();
  if (!c) return;
  const r = c.race || m.races.find(x => x.circuit === c.circuit) || {};
  const pf = c.profile || {};
  const opts = m.races.map(x => `<option value="${esc(x.circuit)}" ${x.circuit === c.circuit ? "selected" : ""}>R${x.round} · ${esc(x.name)}</option>`).join("");
  let summary = "";
  if (pf.known) {
    const moveTxt = pf.moves < pf.moves_avg - 0.15 ? "less than" : pf.moves > pf.moves_avg + 0.15 ? "more than" : "about the same as";
    summary = simple
      ? `Since 2014 there have been ${pf.races} races here. The driver starting on pole won ${fpct(pf.pole_win_rate)} of them. During a race, cars here change places ${moveTxt} at an average track, so ${pf.grid_vs_avg === "high" ? "qualifying well is extra important" : pf.grid_vs_avg === "low" ? "drivers starting further back can still climb" : "a good qualifying matters, but places can still be made up"}. About ${fpct(pf.dnf_rate)} of cars retire here (average track: ${fpct(pf.dnf_avg)}).`
      : `n=${pf.races} races since 2014. Grid→finish rank corr ${f2(pf.grid_importance)} (${pf.grid_vs_avg}); mean |Δrank| ${f1(pf.moves)} vs ${f1(pf.moves_avg)}; pole→win ${fpct(pf.pole_win_rate)}; DNF ${fpct(pf.dnf_rate)} vs ${fpct(pf.dnf_avg)}.`;
  } else summary = simple ? "This track is new or rarely used, so we lean on how teams have done on similar tracks this season." : "No circuit history: profile = global prior.";
  const drv = c.drivers.filter(d => d.starts);
  $("#f1-circuits").innerHTML = `
    <div class="f1-row"><select class="f1-select" id="f1CircSel">${opts}</select></div>
    <div class="f1-hero"><div>
      <div class="f1-round">${r.round ? "Round " + r.round : ""} ${r.sprint ? '<span class="f1-badge sprint">Sprint weekend</span>' : ""}</div>
      <h2>${esc(r.circuit_label || c.circuit)}</h2>
      <div class="where">${flag(r.iso, 32)} ${esc(r.locality || "")}, ${esc(r.country || "")} · ${esc((m.type_text[c.type] || c.type || "").split(" (")[0])}</div>
      <p style="font-size:16px;line-height:1.5">${esc(summary)}</p>
      ${pf.winners && pf.winners.length ? `<div class="muted">${simple ? "Recent winners" : "Winners"}: ${pf.winners.map(w => `${w.season} <b style="color:#fff">${esc(w.code || w.driver)}</b>${w.grid ? ` (from P${w.grid})` : ""}`).join(" · ")}</div>` : ""}
    </div><div>${trackSvg(r.track, "big")}</div></div>
    <div class="f1-two">
      <div class="card"><div class="card-h"><h3>${simple ? "Where you start vs where you finish" : "Avg finish by grid slot"}</h3>
        <span class="muted">${simple ? "Average finishing place for each starting place (lower is better)" : "finishers only, 2014+"}</span></div>
        <div class="f1-chart"><canvas id="f1GridChart" aria-label="Average finishing position by starting position"></canvas></div></div>
      <div class="card"><div class="card-h"><h3>${simple ? "Chance of winning from each starting place" : "Win % by grid slot"}</h3></div>
        <div class="f1-chart"><canvas id="f1WinChart" aria-label="Win percentage by starting position"></canvas></div></div>
    </div>
    <div class="card"><div class="card-h"><h3>${simple ? "Current drivers at this track" : "Driver record here"}</h3>
      <span class="muted">${simple ? "“Form here” = places better (+) or worse (−) than their usual level, in past visits" : "form = shrunk, recency-weighted Δposition vs season mean"}</span></div>
      <div class="f1-scroll"><table class="tbl"><thead><tr><th>Driver</th><th class="num">Races</th><th class="num">Best</th><th class="num">Avg finish</th><th class="num">Wins</th><th class="num">Podiums</th><th class="num">${simple ? "Retired" : "DNF"}</th><th class="num">${simple ? "Form here" : "Adj"}</th><th>${simple ? "Last visits" : "History"}</th></tr></thead>
      <tbody>${drv.map(d => `<tr><td><span class="f1-tc" style="background:${d.colour}"></span><b>${esc(d.code)}</b> ${esc(d.name)}</td><td class="num">${d.starts}</td><td class="num">${d.best ? "P" + d.best : "–"}</td><td class="num">${d.avg_finish ?? "–"}</td><td class="num">${d.wins}</td><td class="num">${d.podiums}</td><td class="num">${d.dnfs}</td>
        <td class="num" style="color:${d.form > 0.3 ? "#5fe08a" : d.form < -0.3 ? "#ff6b5f" : "inherit"}">${d.form > 0 ? "+" : ""}${f2(d.form)}</td>
        <td class="muted">${d.history.slice(0, 5).map(h => `${String(h.season).slice(2)}: ${h.dnf ? "DNF" : "P" + h.pos}`).join(" · ")}</td></tr>`).join("") || `<tr><td colspan="9" class="muted">No current driver has raced here yet.</td></tr>`}</tbody></table></div>
    </div>`;
  $("#f1CircSel").addEventListener("change", e => f1LoadCircuit(e.target.value));
  const curve = (pf.grid_curve || []).filter(g => g.n >= 3);
  const base = { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } },
    scales: { x: { ticks: { color: "#a2a2b0" }, grid: { color: "#2a2a36" }, title: { display: true, text: "Starting position", color: "#a2a2b0" } },
              y: { ticks: { color: "#a2a2b0" }, grid: { color: "#2a2a36" } } } };
  Object.values(F1.charts).forEach(ch => ch.destroy?.());
  if (window.Chart && curve.length) {
    F1.charts.g = new Chart($("#f1GridChart"), { type: "bar", data: { labels: curve.map(g => "P" + g.grid),
      datasets: [{ data: curve.map(g => g.avg_finish), backgroundColor: "#e10600", borderRadius: 4, maxBarThickness: 22 }] },
      options: { ...base, plugins: { legend: { display: false }, tooltip: { callbacks: { label: x => `Avg finish P${x.raw} (${curve[x.dataIndex].n} starts)` } } },
        scales: { ...base.scales, y: { ...base.scales.y, reverse: false, title: { display: true, text: "Average finish", color: "#a2a2b0" } } } } });
    F1.charts.w = new Chart($("#f1WinChart"), { type: "bar", data: { labels: curve.map(g => "P" + g.grid),
      datasets: [{ data: curve.map(g => Math.round((g.win || 0) * 100)), backgroundColor: "#ffd23f", borderRadius: 4, maxBarThickness: 22 }] },
      options: { ...base, plugins: { legend: { display: false }, tooltip: { callbacks: { label: x => `${x.raw}% won from here` } } },
        scales: { ...base.scales, y: { ...base.scales.y, title: { display: true, text: "Won the race (%)", color: "#a2a2b0" } } } } });
  }
}

/* ---------------------------------------------------------------- grid simulator */
async function f1LoadGrid(gd, pid) {
  const m = F1.m;
  gd = gd || m.upcoming[0];
  if (!pid) {
    const mine = F1.team && F1.team.squad ? F1.team.squad.map(r => F1.by[r.id]).filter(p => p.kind === "driver") : [];
    pid = (mine.sort((a, b) => b.xp[0] - a.xp[0])[0] || m.players.filter(p => p.kind === "driver").sort((a, b) => b.xp[0] - a.xp[0])[0]).id;
  }
  $("#f1-grid").innerHTML = `<div class="status"><span class="spin"></span>Simulating the race from every starting position…</div>`;
  try { F1.grid = await f1api(`/api/f1/grid?gameday=${gd}&driver=${pid}`); F1.grid.pid = pid; f1RenderGrid(); }
  catch (e) { f1Status(e.message, "error"); }
}
function f1RenderGrid() {
  const g = F1.grid, m = F1.m, simple = fSimple();
  const races = m.races.filter(r => m.upcoming.includes(r.gameday));
  const p = F1.by[g.pid];
  const rows = g.rows, p1 = rows[0], p10 = rows[9] || rows.at(-1);
  const perPlace = (p1.race_pts - p10.race_pts) / 9;
  const expGrid = p.proj[raceIdx(g.gameday)]?.exp_grid;
  const txt = simple
    ? `If ${p.name} starts on pole at the ${g.race}, we expect about ${f1(p1.race_pts)} race points (wins ${fpct(p1.p_win)} of the time). From P10 that drops to about ${f1(p10.race_pts)}. Every place on the grid is worth roughly ${f1(perPlace)} points here. Our simulations have ${p.code} qualifying around P${Math.round(expGrid || 0)}.`
    : `${p.code} @ ${g.race}: E[race pts | P1] ${f1(p1.race_pts)}, | P10 ${f1(p10.race_pts)}; ≈${f1(perPlace)} pts per grid slot (β=${g.beta}). E[grid] ${f1(expGrid)}.`;
  $("#f1-grid").innerHTML = `
    <div class="f1-row">
      <select class="f1-select" id="f1GridRace">${races.map(r => `<option value="${r.gameday}" ${r.gameday === g.gameday ? "selected" : ""}>R${r.round} · ${esc(r.name)}</option>`).join("")}</select>
      <select class="f1-select" id="f1GridDrv">${m.players.filter(x => x.kind === "driver").sort((a, b) => b.xp[0] - a.xp[0]).map(x => `<option value="${x.id}" ${x.id === g.pid ? "selected" : ""}>${esc(x.code)} · ${esc(x.name)}</option>`).join("")}</select>
    </div>
    <div class="f1-advice"><p class="lead">${simple ? "What if they start from…?" : "Grid scenarios"}</p><p>${esc(txt)}</p>
      ${simple ? `<p class="muted">Handy after qualifying: once you know the real starting grid, see how many points each starting spot is worth at this track.</p>` : ""}</div>
    <div class="f1-two">
      <div class="card"><div class="card-h"><h3>${simple ? "Expected race points by starting place" : "E[race pts] by grid"}</h3></div>
        <div class="f1-chart"><canvas id="f1GsChart" aria-label="Expected race points by starting position"></canvas></div></div>
      <div class="card"><div class="f1-scroll"><table class="tbl"><thead><tr><th>Start</th><th class="num">${simple ? "Race points" : "E[pts]"}</th><th class="num">${simple ? "Avg finish" : "E[fin]"}</th><th class="num">Win</th><th class="num">Podium</th><th class="num">Top 10</th></tr></thead>
        <tbody>${rows.map(r => `<tr><td>P${r.grid}</td><td class="num"><b>${f1(r.race_pts)}</b></td><td class="num">${r.avg_finish ? "P" + f1(r.avg_finish) : "–"}</td><td class="num">${fpct(r.p_win)}</td><td class="num">${fpct(r.p_podium)}</td><td class="num">${fpct(r.p_points)}</td></tr>`).join("")}</tbody></table></div></div>
    </div>`;
  $("#f1GridRace").addEventListener("change", e => f1LoadGrid(+e.target.value, +$("#f1GridDrv").value));
  $("#f1GridDrv").addEventListener("change", e => f1LoadGrid(+$("#f1GridRace").value, +e.target.value));
  F1.charts.gs?.destroy?.();
  if (window.Chart) F1.charts.gs = new Chart($("#f1GsChart"), { type: "bar",
    data: { labels: rows.map(r => "P" + r.grid), datasets: [{ data: rows.map(r => r.race_pts), backgroundColor: rows.map(r => r.grid === Math.round(expGrid) ? "#ffd23f" : "#e10600"), borderRadius: 4, maxBarThickness: 20 }] },
    options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: x => `${f1(x.raw)} race points expected` } } },
      scales: { x: { ticks: { color: "#a2a2b0" }, grid: { color: "#2a2a36" }, title: { display: true, text: "Starting position (yellow = where we expect them to qualify)", color: "#a2a2b0" } },
                y: { ticks: { color: "#a2a2b0" }, grid: { color: "#2a2a36" }, title: { display: true, text: "Race points", color: "#a2a2b0" } } } } });
}

/* ---------------------------------------------------------------- best teams */
async function f1LoadBest() {
  $("#f1-best").innerHTML = `<div class="status"><span class="spin"></span>Finding the best team for every race…</div>`;
  try { F1.best = await f1api("/api/f1/best"); f1RenderBest(); } catch (e) { f1Status(e.message, "error"); }
}
function f1RenderBest() {
  const simple = fSimple(), m = F1.m;
  $("#f1-best").innerHTML = `${simple ? `<div class="banner">The highest-scoring team we can build for each race: on the normal $${m.rules.budget}m budget, and with no budget at all (what the Limitless chip lets you do). The red DRS tag is who gets double points.</div>` : ""}
    <div class="card"><div class="f1-scroll"><table class="tbl"><thead><tr><th>Race</th><th>${simple ? "Best team on budget" : "Best $100m"}</th><th class="num">Pts</th><th class="num">Cost</th><th>${simple ? "No-limit team" : "Limitless"}</th><th class="num">Pts</th></tr></thead>
    <tbody>${F1.best.rows.map(row => {
      const r = m.races.find(x => x.gameday === row.gameday) || {};
      const b = row.budget || {}, l = row.limitless || {};
      return `<tr><td>${flag(r.iso, 22)} <b>${esc(row.name.replace(" Grand Prix", ""))}</b> ${r.sprint ? '<span class="f1-badge sprint">S</span>' : ""}</td>
        <td style="white-space:normal">${(b.team || []).map(i => teamChip(F1.by[i], i === b.drs)).join("")}</td><td class="num"><b>${f1(b.xp)}</b></td><td class="num">${b.cost ? money(b.cost) : "–"}</td>
        <td style="white-space:normal">${(l.team || []).map(i => teamChip(F1.by[i], i === l.drs)).join("")}</td><td class="num">${f1(l.xp)}</td></tr>`;
    }).join("")}</tbody></table></div></div>`;
}

/* ---------------------------------------------------------------- track record */
async function f1LoadTrack() {
  $("#f1-track").innerHTML = `<div class="status"><span class="spin"></span>Re-running the model on every finished race (first time takes about a minute)…</div>`;
  try { F1.track = await f1api("/api/f1/track"); f1RenderTrack(); } catch (e) { f1Status(e.message, "error"); }
}
function f1RenderTrack() {
  const t = F1.track, simple = fSimple(), m = F1.m;
  const d = t.stats.driver || {}, c = t.stats.constructor || {};
  const rs = t.rounds.filter(r => r.our_team);
  const ours = rs.reduce((a, r) => a + r.our_team.actual, 0), tmpl = rs.reduce((a, r) => a + (r.template?.actual || 0), 0);
  $("#f1-track").innerHTML = `
    <div class="banner">${simple
      ? "Honest test: for every finished race we re-ran the model using only what was known before that weekend, then compared with the real fantasy points. No peeking."
      : "Walk-forward back-test: model rebuilt with cutoff = round, scored vs official GamedayPoints."}</div>
    <div class="tiles">
      <div class="tile accent"><div class="k">${simple ? "Our pick vs most-picked team" : "Σ our team − Σ template"}</div><div class="v">${ours - tmpl >= 0 ? "+" : ""}${Math.round(ours - tmpl)}</div></div>
      <div class="tile"><div class="k">${simple ? "Our team, avg per race" : "Our team avg"}</div><div class="v">${rs.length ? f1(ours / rs.length) : "–"}</div></div>
      <div class="tile"><div class="k">${simple ? "Most-picked team, avg" : "Template avg"}</div><div class="v">${rs.length ? f1(tmpl / rs.length) : "–"}</div></div>
      <div class="tile"><div class="k">${simple ? "Driver forecasts: how well ranked" : "Driver corr"}</div><div class="v">${d.corr ?? "–"}</div></div>
      <div class="tile"><div class="k">${simple ? "Driver forecasts: avg miss" : "Driver MAE / bias"}</div><div class="v">${d.mae ?? "–"}${simple ? "" : ` / ${d.bias > 0 ? "+" : ""}${d.bias ?? ""}`}</div></div>
      <div class="tile"><div class="k">${simple ? "Team forecasts: how well ranked" : "Constructor corr"}</div><div class="v">${c.corr ?? "–"}</div></div>
    </div>
    ${simple ? `<p class="muted">“How well ranked” is a correlation from 0 (no better than guessing) to 1 (perfect). F1 is chaotic (crashes, safety cars, rain), so around 0.5–0.6 for drivers is good.</p>` : ""}
    ${t.mine.length ? `<div class="card"><div class="card-h"><h3>What we told you</h3></div><table class="tbl"><thead><tr><th>Race</th><th>Team</th><th class="num">Expected</th><th class="num">Scored</th></tr></thead>
      <tbody>${t.mine.map(x => { const r = m.races.find(z => z.gameday === x.gameday) || {}; return `<tr><td>${flag(r.iso, 20)} ${esc(r.name || "GD" + x.gameday)}</td><td>${esc((x.codes || []).join(" "))}</td><td class="num">${f1(x.xp)}</td><td class="num"><b>${f1(x.actual)}</b></td></tr>`; }).join("")}</tbody></table></div>` : ""}
    <div class="card"><div class="card-h"><h3>${simple ? "Race by race" : "Per round"}</h3><span class="muted">${simple ? "Our team gets the same budget the most-picked team cost that week. “Perfect team” = the best possible team, known only after the race" : "budget = max($100m, template cost); hindsight optimum on same budget"}</span></div>
    <div class="f1-scroll"><table class="tbl"><thead><tr><th>Race</th><th>${simple ? "Our team (before the race)" : "Our team"}</th><th class="num">Expected</th><th class="num">Scored</th><th class="num">${simple ? "Most-picked team" : "Template"}</th><th class="num">${simple ? "Perfect team" : "Hindsight"}</th></tr></thead>
    <tbody>${t.rounds.map(r => `<tr><td>${flag(r.iso, 20)} R${r.round} ${esc((r.name || "").replace(" Grand Prix", ""))}</td>
      <td>${r.our_team ? r.our_team.codes.map(cd => `<span class="${cd === r.our_team.drs_code ? "f1-badge red" : ""}">${esc(cd)}</span>`).join(" ") : "–"}</td>
      <td class="num">${r.our_team ? f1(r.our_team.xp) : "–"}</td><td class="num"><b>${r.our_team ? f1(r.our_team.actual) : "–"}</b></td>
      <td class="num">${r.template ? f1(r.template.actual) : "–"}</td><td class="num">${r.perfect ? f1(r.perfect.actual) : "–"}</td></tr>`).join("")}</tbody></table></div></div>`;
}
