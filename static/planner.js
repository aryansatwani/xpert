/* 10-gameweek planner: chop and change transfers, chips and captains week by week (PlanFPL-style).
   Everything is computed in the browser from 10-GW projections; plans are saved to config.json. */
const PL = { players: [], byId: {}, gws: [], plans: {}, active: "Main", picker: null, loaded: false, view: "list" };
const CHIPS_BY_COMP = {
  fpl: { "": "No chip", wildcard: "Wildcard", freehit: "Free Hit", bboost: "Bench Boost", "3xc": "Triple Captain" },
  ucl: { "": "No chip", wildcard: "Wildcard", limitless: "Limitless" },
};
let CHIPS = CHIPS_BY_COMP.fpl;
// transfer rules for the current game (FPL: 1 free/GW rolling to 5; UCL: 2 per matchday, no roll-over)
const RULES = () => ({ teamLimit: state.rules?.team_limit ?? 3, ftPer: state.rules?.ft_per_gw ?? 1, ftMax: state.rules?.ft_max ?? 5 });
const POS_ORDER = { GKP: 1, DEF: 2, MID: 3, FWD: 4 };
const SQUAD_RULES = { GKP: 2, DEF: 5, MID: 5, FWD: 3 };

function newPlan() { return { weeks: {} }; }
function activePlan() { return PL.plans[PL.active] || (PL.plans[PL.active] = newPlan()); }
function week(plan, gw) { return plan.weeks[gw] || (plan.weeks[gw] = { transfers: [], chip: "", captain: null }); }

async function loadPlanner() {
  if (!state.team) { $("#plannerBody").innerHTML = '<div class="empty"><h2>Load your team first</h2><p>Enter your Team ID and press Analyse.</p></div>'; return; }
  status("Loading 10-gameweek projections for the planner…", "load");
  try {
    const j = await api("/api/players?horizon=10");
    PL.players = j.players; PL.gws = j.gws;
    PL.byId = Object.fromEntries(j.players.map(p => [p.id, p]));
    CHIPS = CHIPS_BY_COMP[state.comp] || CHIPS_BY_COMP.fpl;
    const cfg = await fetch("/api/config").then(r => r.json()).catch(() => ({}));
    // plans are kept separately per game
    const plansKey = state.comp === "ucl" ? "plans_ucl" : "plans", activeKey = state.comp === "ucl" ? "activePlan_ucl" : "activePlan";
    PL.plansKey = plansKey; PL.activeKey = activeKey;
    PL.plans = {}; PL.active = "Main";
    if (cfg[plansKey] && Object.keys(cfg[plansKey]).length) { PL.plans = cfg[plansKey]; PL.active = cfg[activeKey] && cfg[plansKey][cfg[activeKey]] ? cfg[activeKey] : Object.keys(cfg[plansKey])[0]; }
    PL.view = (typeof UI !== "undefined" && UI.state.plView) || PL.view;
    PL.loaded = true;
    status();
    renderPlanner();
  } catch (e) { status(e.message, "error"); }
}
function savePlans() {
  fetch("/api/config", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ [PL.plansKey || "plans"]: PL.plans, [PL.activeKey || "activePlan"]: PL.active }) });
}

/* ---- simulate a plan week by week */
function simulate(plan) {
  const t = state.team;
  const sell0 = Object.fromEntries(t.squad.map(p => [p.id, Math.round(p.sell_price * 10)]));
  let squad = t.squad.map(p => p.id);
  let bank = Math.round(t.bank * 10), ft = t.free_transfers;
  const bought = {};  // players bought within the plan sell back at purchase price (price moves ignored)
  const sellPrice = id => bought[id] ?? sell0[id] ?? PL.byId[id]?.now_cost ?? 0;
  const out = [];
  PL.gws.forEach((gw, i) => {
    const w = week(plan, gw);
    const fh = w.chip === "freehit" || w.chip === "limitless";  // both revert after the week
    let sq = [...squad], bk = bank;
    const errs = [];
    const boughtNow = {};
    w.transfers.forEach(([o, n]) => {
      if (!sq.includes(o)) { errs.push(`${PL.byId[o]?.name ?? o} isn't in the squad this week`); return; }
      sq = sq.filter(x => x !== o); bk += sellPrice(o);
      sq.push(n); bk -= PL.byId[n].now_cost; boughtNow[n] = PL.byId[n].now_cost;
    });
    const cnt = {}, teams = {};
    const R = RULES();
    sq.forEach(id => { const p = PL.byId[id]; cnt[p.pos] = (cnt[p.pos] || 0) + 1; teams[p.team_short] = (teams[p.team_short] || 0) + 1; });
    Object.entries(SQUAD_RULES).forEach(([pos, k]) => { if ((cnt[pos] || 0) !== k) errs.push(`${cnt[pos] || 0} ${pos} (need ${k})`); });
    Object.entries(teams).forEach(([tm, k]) => { if (k > R.teamLimit) errs.push(`${k} players from ${tm} (max ${R.teamLimit})`); });
    if (bk < 0 && w.chip !== "limitless") errs.push(`over budget by ${state.comp === "ucl" ? "€" : "£"}${(-bk / 10).toFixed(1)}m`);
    const n = w.transfers.length;
    const free = w.chip === "wildcard" || fh;
    const hits = free ? 0 : Math.max(0, n - ft) * 4;
    const ps = sq.map(id => PL.byId[id]);
    const { xi, bench } = bestXiFor(ps, i);
    let cap = xi.find(p => p.id === w.captain) || [...xi].sort((a, b) => b.xp[i] - a.xp[i])[0];
    const capMult = w.chip === "3xc" ? 3 : 2;
    const xp = xi.reduce((s, p) => s + p.xp[i], 0) + (capMult - 1) * (cap?.xp[i] || 0) + (w.chip === "bboost" ? bench.reduce((s, p) => s + p.xp[i], 0) : 0) - hits;
    out.push({ gw, i, squad: sq, xi, bench, captain: cap, bank: bk, ft, n, hits, xp, errs, chip: w.chip });
    if (!fh) {  // a Free Hit squad reverts the following week (and saved transfers are kept through it)
      squad = sq; bank = bk; Object.assign(bought, boughtNow);
      ft = free ? ft : Math.min(RULES().ftMax, Math.max(0, ft - n) + RULES().ftPer);
    }
  });
  return out;
}
function bestXiFor(ps, i) {
  const by = pos => ps.filter(p => p.pos === pos).sort((a, b) => b.xp[i] - a.xp[i]);
  const xi = [...by("GKP").slice(0, 1), ...by("DEF").slice(0, 3), ...by("MID").slice(0, 2), ...by("FWD").slice(0, 1)];
  const rest = [...by("DEF").slice(3), ...by("MID").slice(2), ...by("FWD").slice(1)].sort((a, b) => b.xp[i] - a.xp[i]);
  const cap = { DEF: 5, MID: 5, FWD: 3 };
  for (const p of rest) {
    if (xi.length >= 11) break;
    if (xi.filter(q => q.pos === p.pos).length < cap[p.pos]) xi.push(p);
  }
  return { xi, bench: ps.filter(p => !xi.includes(p)).sort((a, b) => (a.pos === "GKP") - (b.pos === "GKP") || b.xp[i] - a.xp[i]) };
}

/* ---- best single transfer for a week, judged on xP from that week to the end of the plan */
function suggest(plan, gw) {
  const sim = simulate(plan);
  const wk = sim.find(s => s.gw === gw);
  const i = wk.i;
  const rest = p => p.xp.slice(i).reduce((s, x) => s + x, 0);
  const teams = {};
  wk.squad.forEach(id => { const t = PL.byId[id].team_short; teams[t] = (teams[t] || 0) + 1; });
  const sell0 = Object.fromEntries(state.team.squad.map(p => [p.id, Math.round(p.sell_price * 10)]));
  const best = [];
  wk.squad.forEach(oid => {
    const o = PL.byId[oid];
    const budget = wk.bank + (sell0[oid] ?? o.now_cost);
    PL.players.forEach(n => {
      if (n.pos !== o.pos || wk.squad.includes(n.id) || n.now_cost > budget || n.status === "u") return;
      if ((teams[n.team_short] || 0) - (n.team_short === o.team_short ? 1 : 0) >= RULES().teamLimit) return;
      best.push({ out: oid, in: n.id, gain: rest(n) - rest(o) });
    });
  });
  return best.sort((a, b) => b.gain - a.gain).slice(0, 5);
}

/* ---- rendering */
function renderPlanner() {
  if (!PL.loaded) return;
  const plan = activePlan();
  const sim = simulate(plan);
  const total = sim.reduce((s, w) => s + w.xp, 0);
  const elite = (typeof eliteData !== "undefined" && eliteData?.top10k?.eo_map) || {};
  const names = Object.keys(PL.plans).length ? Object.keys(PL.plans) : ["Main"];
  const compare = names.map(nm => { const s = simulate(PL.plans[nm] || newPlan()); return { nm, xp: s.reduce((a, w) => a + w.xp, 0), hits: s.reduce((a, w) => a + w.hits, 0), moves: s.reduce((a, w) => a + w.n, 0), chips: s.filter(w => w.chip).map(w => `${CHIPS[w.chip]} GW${w.gw}`).join(", ") }; });

  $("#plannerBody").innerHTML = `
    <div class="filters card">
      <label>Plan <select id="plSel">${names.map(n => `<option ${n === PL.active ? "selected" : ""}>${esc(n)}</option>`).join("")}</select></label>
      <button class="mini-btn" data-pl="new">New plan</button><button class="mini-btn" data-pl="dup">Duplicate</button>
      <button class="mini-btn" data-pl="rename">Rename</button><button class="mini-btn" data-pl="reset">Reset to current team</button>
      <button class="mini-btn" data-pl="delete">Delete</button>
      ${state.team?.best?.pairs?.length ? `<button class="mini-btn" data-pl="import">Import recommended transfers into GW${PL.gws[0]}</button>` : ""}
      <span class="muted">Total projected over GW${PL.gws[0]}–${PL.gws[PL.gws.length - 1]}: <b style="color:var(--ink)">${f1(total)} xP</b> (after hits)</span>
      <input id="plName" placeholder="name for new / rename" style="width:160px">
    </div>
    <div class="card"><div class="card-h"><h3>Plan summary</h3>
      <div class="seg"><button class="${PL.view === "list" ? "on" : ""}" data-view="list">List</button><button class="${PL.view === "pitch" ? "on" : ""}" data-view="pitch">Pitch</button></div></div>
      <div class="scroll"><table class="tbl mini pltable"><colgroup><col class="lab">${sim.map(() => "<col>").join("")}<col></colgroup>
      <thead><tr><th>Gameweek</th>${sim.map(w => `<th>GW${w.gw}</th>`).join("")}<th>Total</th></tr></thead><tbody>
      <tr><td>Projected points</td>${sim.map(w => `<td><b>${f1(w.xp)}</b></td>`).join("")}<td><b>${f1(total)}</b></td></tr>
      <tr><td>Free transfers</td>${sim.map(w => `<td>${w.chip === "wildcard" || w.chip === "freehit" || w.chip === "limitless" ? "∞" : w.ft}</td>`).join("")}<td>–</td></tr>
      <tr><td>Transfers made</td>${sim.map(w => `<td>${w.n}</td>`).join("")}<td>${sim.reduce((a, w) => a + w.n, 0)}</td></tr>
      <tr><td>Hits</td>${sim.map(w => `<td class="${w.hits ? "neg" : "muted"}">${w.hits ? "−" + w.hits : "–"}</td>`).join("")}<td class="${sim.some(w => w.hits) ? "neg" : ""}">${sim.reduce((a, w) => a + w.hits, 0) ? "−" + sim.reduce((a, w) => a + w.hits, 0) : "–"}</td></tr>
      <tr><td>Bank after</td>${sim.map(w => `<td class="${w.bank < 0 ? "neg" : ""}">${cur()}${(w.bank / 10).toFixed(1)}m</td>`).join("")}<td>–</td></tr>
      <tr><td>Captain</td>${sim.map(w => `<td title="${esc(w.captain?.name ?? "")}">${esc(w.captain?.name ?? "–")}</td>`).join("")}<td>–</td></tr>
      <tr><td>Chip</td>${sim.map(w => `<td>${w.chip ? `<span class="badge v-WATCH">${{ wildcard: "WC", freehit: "FH", bboost: "BB", "3xc": "TC", limitless: "LIM" }[w.chip]}</span>` : "–"}</td>`).join("")}<td>–</td></tr>
    </tbody></table></div>
    <p class="muted" style="margin:6px 0 0">Rules used: free transfers roll to a max of 5; Wildcard/Free Hit weeks cost nothing and keep your saved transfers; a Free Hit squad reverts the next week; players bought in the plan sell back at their purchase price (price changes ignored). Best XI and captain are picked automatically each week unless you set a captain.</p></div>
    ${compare.length > 1 ? `<div class="card"><div class="card-h"><h3>Compare plans</h3></div><table class="tbl mini"><thead><tr><th>Plan</th><th class="num">Total xP</th><th class="num">Transfers</th><th class="num">Hits</th><th>Chips</th></tr></thead><tbody>
      ${compare.sort((a, b) => b.xp - a.xp).map(c => `<tr class="${c.nm === PL.active ? "me" : ""}"><td>${esc(c.nm)}</td><td class="num"><b>${f1(c.xp)}</b></td><td class="num">${c.moves}</td><td class="num">−${c.hits}</td><td>${esc(c.chips || "–")}</td></tr>`).join("")}</tbody></table></div>` : ""}
    <div id="plPicker"></div>
    <div class="planner-cols">${sim.map(w => weekCard(w, plan, elite)).join("")}</div>`;
  if (PL.picker) renderPicker();
}

function weekCard(w, plan, elite) {
  const i = w.i;
  const wk = week(plan, w.gw);
  const row = (p, inXi) => {
    const f = (p.fixtures[i] || []);
    const fxs = f.length ? f.map(x => fxCell(x, p.pos === "GKP" || p.pos === "DEF" ? "def" : "att")).join("") : '<span class="fx" style="background:#240028;color:#fff">BLANK</span>';
    const isCap = w.captain?.id === p.id;
    const flag = p.status !== "a" ? ` <span class="badge v-SELL" title="${esc(p.news)}">${p.chance ?? 0}%</span>` : "";
    const pt = p.price_trend?.direction && p.price_trend.eta != null && p.price_trend.eta <= 1 ? ` <span title="${esc(p.price_trend.label)}">${p.price_trend.direction === "rise" ? "▲" : "▼"}</span>` : "";
    return `<div class="plrow ${inXi ? "" : "bench"}">
      <span class="pos">${p.pos}</span><span class="plname"><span class="pname" title="${esc(p.full_name)}">${esc(p.name)}</span>${flag}${pt}</span>
      <span class="plfx">${fxs}</span><b class="num">${f1(p.xp[i])}</b>
      <button class="mini-btn ${isCap ? "on lock" : ""}" data-cap="${w.gw}:${p.id}" title="Make captain">C</button>
      <button class="mini-btn" data-out="${w.gw}:${p.id}" title="Transfer out">⇄</button></div>`;
  };
  const sorted = arr => [...arr].sort((a, b) => POS_ORDER[a.pos] - POS_ORDER[b.pos]);
  const capOpts = [...w.xi].sort((a, b) => b.xp[i] - a.xp[i]).slice(0, 3);
  // pitch view: compact shirts per line, same actions as the list
  const shirt = p => {
    const f = (p.fixtures[i] || [])[0];
    const isCap = w.captain?.id === p.id;
    const fx = f ? fxCell(f, p.pos === "GKP" || p.pos === "DEF" ? "def" : "att") : '<span class="fx" style="background:#240028;color:#fff">BLANK</span>';
    return `<div class="mpc">
      <div class="mpc-top">${esc(p.team_short)}${isCap ? '<span class="cap">C</span>' : ""}${p.status !== "a" ? `<span class="flag" title="${esc(p.news)}">${p.chance ?? 0}%</span>` : ""}</div>
      <div class="mpc-name" title="${esc(p.full_name)}">${esc(p.name)}</div>
      <div class="mpc-fx">${fx}</div>
      <div class="mpc-xp">${f1(p.xp[i])}</div>
      <div class="mpc-act"><button class="mini-btn ${isCap ? "on lock" : ""}" data-cap="${w.gw}:${p.id}" title="Captain">C</button><button class="mini-btn" data-out="${w.gw}:${p.id}" title="Transfer out">⇄</button></div>
    </div>`;
  };
  const line = (ps, cls = "") => `<div class="mprow ${cls}">${ps.map(shirt).join("")}</div>`;
  const pitchView = `<div class="mpitch">
    ${["GKP", "DEF", "MID", "FWD"].map(pos => line(w.xi.filter(p => p.pos === pos))).join("")}
    ${line(w.bench, "bench")}</div>`;
  return `<div class="plcard ${w.errs.length ? "bad" : ""}">
    <div class="plhead"><b>GW${w.gw}</b>
      <select data-chip="${w.gw}">${Object.entries(CHIPS).map(([k, v]) => `<option value="${k}" ${wk.chip === k ? "selected" : ""}>${v}</option>`).join("")}</select>
      <span class="muted">${w.chip === "wildcard" || w.chip === "freehit" || w.chip === "limitless" ? "unlimited" : `${w.ft} FT`} · ${cur()}${(w.bank / 10).toFixed(1)}m</span>
      <span class="plxp">${f1(w.xp)} xP</span></div>
    ${w.errs.length ? `<div class="plerr">${w.errs.map(esc).join(" · ")}</div>` : ""}
    ${wk.transfers.length ? `<div class="plmoves">${wk.transfers.map(([o, n], k) => `<span class="chip">${esc(PL.byId[o]?.name)} → <b>${esc(PL.byId[n]?.name)}</b> <button data-undo="${w.gw}:${k}" title="Undo">×</button></span>`).join("")}${w.hits ? ` <span class="neg">−${w.hits} hit</span>` : ""}</div>` : ""}
    ${PL.view === "pitch" ? pitchView : `${sorted(w.xi).map(p => row(p, true)).join("")}
    <div class="muted" style="font-size:11px;margin:4px 0 2px">Bench${w.chip === "bboost" ? " (counts — Bench Boost)" : ""}</div>
    ${w.bench.map(p => row(p, false)).join("")}`}
    <div class="plcap"><b>Captain picks:</b> ${capOpts.map(p => `${esc(p.name)} ${f1(p.xp[i])}${elite[p.id] != null ? ` <span class="muted">(${elite[p.id]}% top-10k EO)</span>` : ""}`).join(" · ")}</div>
    <button class="mini-btn" data-suggest="${w.gw}" style="margin-top:6px">Suggest a transfer for GW${w.gw}</button>
    <div id="sug-${w.gw}"></div>
  </div>`;
}

function renderPicker() {
  const { gw, out } = PL.picker;
  const sim = simulate(activePlan());
  const w = sim.find(s => s.gw === gw);
  const o = PL.byId[out];
  const sell0 = Object.fromEntries(state.team.squad.map(p => [p.id, Math.round(p.sell_price * 10)]));
  const budget = w.bank + (sell0[out] ?? o.now_cost);
  const teams = {};
  w.squad.forEach(id => { const t = PL.byId[id].team_short; teams[t] = (teams[t] || 0) + 1; });
  const rest = p => p.xp.slice(w.i).reduce((s, x) => s + x, 0);
  // build the shell once per picker; typing in the search box only refreshes the rows (keeps focus)
  if (!$("#plRows") || $("#plPicker").dataset.key !== `${gw}:${out}`) {
    $("#plPicker").dataset.key = `${gw}:${out}`;
    $("#plPicker").innerHTML = `<div class="card">
      <div class="card-h"><h3>GW${gw}: replace ${esc(o.name)}</h3><span class="muted">Budget ${cur()}${(budget / 10).toFixed(1)}m · ranked by xP from GW${gw} to the end of the plan</span></div>
      <div class="filters" style="margin-bottom:8px"><input id="plSearch" placeholder="Search name or team (e.g. ARS)"><button class="mini-btn" data-pl="closepick">Close</button></div>
      <div class="scroll"><table class="tbl mini"><thead><tr><th>Player</th><th class="num">£</th><th class="num">xP rest of plan</th><th class="num">vs ${esc(o.name)}</th><th>Next 3</th><th>Price</th><th>Injury</th><th></th></tr></thead><tbody id="plRows"></tbody></table></div></div>`;
    $("#plPicker").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  const q = ($("#plSearch")?.value || "").toLowerCase();
  const cands = PL.players.filter(p => p.pos === o.pos && !w.squad.includes(p.id) && p.status !== "u"
    && (!q || p.name.toLowerCase().includes(q) || p.team_short.toLowerCase() === q))
    .sort((a, b) => rest(b) - rest(a)).slice(0, 40);
  $("#plRows").innerHTML = `
      ${cands.map(p => {
        const afford = p.now_cost <= budget || week(activePlan(), gw).chip === "limitless";
        const teamOk = (teams[p.team_short] || 0) - (p.team_short === o.team_short ? 1 : 0) < RULES().teamLimit;
        return `<tr><td><span class="pname">${esc(p.name)}</span> <span class="muted">${esc(p.team_short)}</span></td><td class="num">${p.price.toFixed(1)}</td>
        <td class="num"><b>${f1(rest(p))}</b></td><td class="num ${rest(p) >= rest(o) ? "posv" : "neg"}">${(rest(p) - rest(o) >= 0 ? "+" : "") + f1(rest(p) - rest(o))}</td>
        <td>${[0, 1, 2].map(k => (p.fixtures[w.i + k] || []).map(x => fxCell(x, p.pos === "GKP" || p.pos === "DEF" ? "def" : "att")).join("")).join(" ")}</td>
        <td>${esc(p.price_trend?.label ?? "")}</td><td>${riskBadge(p.injury_risk)}</td>
        <td>${afford && teamOk ? `<button class="mini-btn on lock" data-pick="${p.id}">Bring in</button>` : `<span class="muted">${!afford ? "too expensive" : "3 from club"}</span>`}</td></tr>`;
      }).join("")}`;
}

/* ---- events */
document.addEventListener("click", e => {
  if (!e.target.closest("#plannerBody")) return;
  const d = e.target.dataset;
  const plan = activePlan();
  if (d.view) { PL.view = d.view; if (typeof uiSave === "function") uiSave("plView", d.view); renderPlanner(); return; }
  if (d.out) { const [gw, id] = d.out.split(":").map(Number); PL.picker = { gw, out: id }; $("#plPicker").dataset.key = ""; renderPicker(); return; }
  if (d.pick) { const { gw, out } = PL.picker; week(plan, gw).transfers.push([out, +d.pick]); PL.picker = null; savePlans(); renderPlanner(); return; }
  if (d.undo) { const [gw, k] = d.undo.split(":").map(Number); week(plan, gw).transfers.splice(k, 1); savePlans(); renderPlanner(); return; }
  if (d.cap) { const [gw, id] = d.cap.split(":").map(Number); const w = week(plan, gw); w.captain = w.captain === id ? null : id; savePlans(); renderPlanner(); return; }
  if (d.suggest) {
    const gw = +d.suggest;
    const s = suggest(plan, gw);
    $("#sug-" + gw).innerHTML = (s.length ? '<p class="muted" style="margin:6px 0 2px">Gain = extra xP from this GW to the end of the plan</p>' : "") +
      (s.map(x => `<div class="plsug"><span>${esc(PL.byId[x.out].name)} → <b>${esc(PL.byId[x.in].name)}</b> <span class="muted">${cur()}${PL.byId[x.in].price.toFixed(1)}</span></span>
      <span class="posv">+${f1(x.gain)}</span><button class="mini-btn on lock" data-apply="${gw}:${x.out}:${x.in}">Apply</button></div>`).join("") || '<p class="muted">No affordable upgrade found.</p>');
    return;
  }
  if (d.apply) { const [gw, o, n] = d.apply.split(":").map(Number); week(plan, gw).transfers.push([o, n]); savePlans(); renderPlanner(); return; }
  const act = d.pl, nm = ($("#plName")?.value || "").trim();
  if (act === "closepick") { PL.picker = null; $("#plPicker").innerHTML = ""; }
  if (act === "new") { const n = nm || `Plan ${Object.keys(PL.plans).length + 1}`; PL.plans[n] = newPlan(); PL.active = n; }
  if (act === "dup") { const n = nm || `${PL.active} copy`; PL.plans[n] = JSON.parse(JSON.stringify(plan)); PL.active = n; }
  if (act === "rename" && nm && !PL.plans[nm]) { PL.plans[nm] = plan; delete PL.plans[PL.active]; PL.active = nm; }
  if (act === "reset") { PL.plans[PL.active] = newPlan(); }
  if (act === "delete" && Object.keys(PL.plans).length > 1) { delete PL.plans[PL.active]; PL.active = Object.keys(PL.plans)[0]; }
  if (act === "import") { const gw = PL.gws[0]; week(plan, gw).transfers = state.team.best.pairs.map(p => [p.out, p.in]); }
  if (act && act !== "closepick") { savePlans(); renderPlanner(); }
});
document.addEventListener("change", e => {
  if (e.target.id === "plSel") { PL.active = e.target.value; PL.picker = null; savePlans(); renderPlanner(); }
  if (e.target.dataset?.chip) { week(activePlan(), +e.target.dataset.chip).chip = e.target.value; savePlans(); renderPlanner(); }
});
document.addEventListener("input", e => { if (e.target.id === "plSearch") renderPicker(); });
$$('.tabs button[data-tab="planner"]').forEach(b => b.addEventListener("click", () => { if (!PL.loaded) loadPlanner(); else renderPlanner(); }));
