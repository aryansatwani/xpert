const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const cur = () => (typeof state === "undefined" ? "£" : state.comp === "ucl" ? "€" : state.comp === "f1" ? "$" : "£");
const f1 = x => (x == null ? "–" : Number(x).toFixed(1));
const f2 = x => (x == null ? "–" : Number(x).toFixed(2));

const state = {
  comp: "fpl", rules: null, gen: 0,
  players: [], byId: {}, gws: [], weights: [], teams: {},
  team: null, league: null, eo: {},
  locks: new Set(), bans: new Set(),
  sort: { key: "xp_weighted", asc: false },
  selected: null,
};

/* ---------------- per-account UI memory: last tab, filters and toggles follow the user across devices */
const UI = { state: {}, timer: null };
const PERSIST = ["maxK", "fSearch", "fPos", "fTeam", "fPrice", "fMins", "fView", "fxMode", "iScope", "iPos", "iTeam",
  "iPrice", "iMins", "mTeam", "mNew", "mMine", "prScope", "prPos"];
function uiSave(key, val) {
  UI.state[key] = val;
  clearTimeout(UI.timer);
  UI.timer = setTimeout(() => fetch("/api/config", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ui: UI.state }) }), 700);
}
function restoreValue(id) {
  const el = document.getElementById(id), v = UI.state["c:" + id];
  if (!el || v === undefined) return;
  if (el.type === "checkbox") el.checked = !!v;
  else if (el.tagName !== "SELECT" || [...el.options].some(o => o.value === String(v) || o.text === String(v))) el.value = v;
}
document.addEventListener("change", e => {
  const id = e.target.id;
  if (PERSIST.includes(id)) uiSave("c:" + id, e.target.type === "checkbox" ? e.target.checked : e.target.value);
});
$$(".tabs button[data-tab]").forEach(b => b.addEventListener("click", () => uiSave("tab", b.dataset.tab)));
["#horizon", "#ftOverride"].forEach(sel => $(sel).addEventListener("change", saveCompSettings));

/* ---------------- competition switch (FPL / UCL): re-themes the whole interface and reloads its data */
const COMP_TEXT = { fpl: { title: "XPERT · FPL", sub: "Premier League fantasy, by the numbers" },
                    ucl: { title: "XPERT · UCL", sub: "Champions League fantasy, by the numbers" },
                    f1: { title: "XPERT · F1", sub: "Formula 1 fantasy, by the numbers" },
                    cricket: { title: "XPERT · Cricket", sub: "Live cricket, predicted ball by ball" },
                    intl: { title: "XPERT · Intl Football", sub: "National teams & tournaments, by the numbers" } };
// Horizon and Free transfers are separate settings per game
function compSettings(comp) {
  return UI.state["set:" + comp] || { horizon: "6", ft: "" };
}
function saveCompSettings() {
  uiSave("set:" + state.comp, { horizon: $("#horizon").value, ft: $("#ftOverride").value });
}
function applyComp(comp) {
  const st = compSettings(comp);
  $("#horizon").value = st.horizon || "6";
  $("#ftOverride").value = st.ft ?? "";
  state.comp = comp;
  document.body.dataset.comp = comp;
  document.title = COMP_TEXT[comp].title;
  $("#brandSub").textContent = COMP_TEXT[comp].sub;
  $$(".comp-switch button").forEach(b => b.classList.toggle("on", b.dataset.comp === comp));
  // FPL-only inputs/tabs hide in UCL mode
  $("#teamId").closest("label").hidden = comp === "ucl";
  $("#editSquad").hidden = comp !== "ucl";
  const eliteBtn = $('.tabs button[data-tab="elite"]');
  if (eliteBtn) eliteBtn.textContent = comp === "ucl" ? "Top 1k" : "Top 10k";
  $$(".fpl-only").forEach(el => (el.hidden = comp !== "fpl"));
  $$(".fpl-ucl").forEach(el => (el.hidden = comp !== "fpl" && comp !== "ucl"));
  if (typeof predData !== "undefined") predData = null;
  if (comp !== "fpl") { showSubView("players", "rank"); showSubView("league", "outlook"); if (comp !== "ucl" || UI.state["view:fixtures"] === "cups") showSubView("fixtures", "fdr"); }
  ["prices"].forEach(t => { const b = $(`.tabs button[data-tab="${t}"]`); if (b) b.hidden = comp === "ucl"; });
}
$$(".comp-switch button").forEach(b => b.addEventListener("click", () => {
  const comp = b.dataset.comp;
  if (comp === state.comp) return;
  uiSave("comp", comp);
  state.gen++;  // invalidates every request still in flight for the other game
  applyComp(comp);
  // drop everything loaded for the other game
  Object.assign(state, { team: null, players: [], byId: {}, chips: null, league: null, eo: {}, fixtures: null, rules: null });
  if (typeof insightData !== "undefined") insightData = null;
  if (typeof eliteData !== "undefined") { eliteData = null; newsData = null; bestData = null; liveData = null; }
  if (typeof mgrData !== "undefined") mgrData = null;
  if (typeof PL !== "undefined") PL.loaded = false;
  if (typeof trackData !== "undefined") trackData = null;
  if (typeof recapData !== "undefined") recapData = null;
  $("#teamBody").hidden = true; $("#teamEmpty").hidden = false;
  const active = $(".tabs button[data-tab].active");
  if (active?.hidden) $('.tabs button[data-tab="team"]').click();
  if (comp === "f1") { f1Load(); return; }
  if (comp === "cricket") { ckLoad(); return; }
  if (comp === "intl") { inLoad(); return; }
  run();
}));

/* ---------------- config persistence */
async function loadConfig() {
  const c = await fetch("/api/config").then(r => r.json()).catch(() => ({}));
  UI.state = c.ui || {};
  $("#diffMode").checked = !!UI.state.diffMode;
  $("#followMode").checked = !!UI.state.followMode && !UI.state.diffMode;
  state.uclCfg = c.ucl || {};
  applyComp(UI.state.comp || "fpl");
  PERSIST.forEach(restoreValue);
  if (c.teamId) $("#teamId").value = c.teamId;
  if (c.horizon && !UI.state["set:" + state.comp]) $("#horizon").value = c.horizon;
  if (c.leagueId) $("#leagueId").value = c.leagueId;
  (c.locks || []).forEach(i => state.locks.add(i));
  (c.bans || []).forEach(i => state.bans.add(i));
  return c;
}
function saveConfig() {
  fetch("/api/config", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      teamId: $("#teamId").value.trim(), horizon: $("#horizon").value,
      leagueId: $("#leagueId").value.trim() || $("#leagueSel").value,
      locks: [...state.locks], bans: [...state.bans],
    }),
  });
}

/* ---------------- status */
function status(msg, kind) {
  const el = $("#status");
  if (msg === "stale") return;  // a discarded reply from the other game: nothing to show
  if (!msg) { el.hidden = true; return; }
  el.hidden = false;
  el.className = "status" + (kind === "error" ? " error" : "");
  el.innerHTML = (kind === "load" ? '<span class="spin"></span>' : "") + esc(msg);
}
/* competition routing: in UCL mode the same calls go to the /api/ucl/* endpoints */
function compPath(path) {
  if (state.comp !== "ucl") return path;
  const map = [[/^\/api\/players/, "/api/ucl/players"], [/^\/api\/fixtures/, "/api/ucl/fixtures"],
    [/^\/api\/team\/\d*/, "/api/ucl/team"], [/^\/api\/chips\/\d*/, "/api/ucl/chips"], [/^\/api\/bestxi/, "/api/ucl/bestxi"],
    [/^\/api\/news/, "/api/ucl/news"], [/^\/api\/insights/, "/api/ucl/insights"], [/^\/api\/live/, "/api/ucl/live"], [/^\/api\/managers/, "/api/ucl/managers"], [/^\/api\/league\//, "/api/ucl/league/"], [/^\/api\/elite/, "/api/ucl/elite"], [/^\/api\/predictions/, "/api/ucl/predictions"]];
  for (const [re, to] of map) if (re.test(path)) return path.replace(re, to);
  return path;
}
async function api(path) {
  // every request is tied to the game it was made for; a reply that arrives after a switch is thrown away,
  // so FPL data can never land on the UCL screen (or the other way round)
  const gen = state.gen;
  path = compPath(path);
  const r = await fetch(path);
  if (state.gen !== gen) throw Object.assign(new Error("stale"), { stale: true });
  if (r.status === 401) { location.href = "/login"; throw new Error("Please sign in."); }
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (state.gen !== gen) throw Object.assign(new Error("stale"), { stale: true });
  if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
const q = () => `horizon=${$("#horizon").value}`;

/* ---------------- sub-views: Players (rankings | similar), Mini-League (this week | GW recap) */
const SUBVIEWS = { players: { rank: "#playersRank", similar: "#similarBody" }, league: { outlook: "#leagueOutlook", recap: "#recapBody" },
  fixtures: { fdr: "#fixturesFdr", cups: "#cupsBody", pred: "#predBody" } };
function showSubView(group, view) {
  const map = SUBVIEWS[group];
  Object.entries(map).forEach(([v, sel]) => { const el = $(sel); if (el) el.hidden = v !== view; });
  $$(`#${group}Seg button`).forEach(b => b.classList.toggle("on", b.dataset.view === view));
  if (group === "players" && view === "similar" && typeof openSimilar === "function") openSimilar();
  if (group === "league" && view === "recap" && typeof loadRecap === "function" && !recapData) loadRecap();
  if (group === "fixtures" && view === "cups" && typeof loadCups === "function") loadCups();
  if (group === "fixtures" && view === "pred" && typeof loadPredictions === "function" && !predData) loadPredictions();
}
["players", "league", "fixtures"].forEach(group => $(`#${group}Seg`)?.addEventListener("click", e => {
  const b = e.target.closest("button[data-view]"); if (!b) return;
  showSubView(group, b.dataset.view);
  uiSave("view:" + group, b.dataset.view);
}));

/* ---------------- tabs */
$$(".tabs button[data-tab]").forEach(b => b.addEventListener("click", () => {
  $$(".tabs button[data-tab]").forEach(x => x.classList.toggle("active", x === b));
  $$(".tab").forEach(t => (t.hidden = t.id !== "tab-" + b.dataset.tab));
}));

/* ---------------- helpers */
/* Fixture difficulty 1 (easiest) .. 5 (hardest), relative to the team's OWN average:
   attack = how many goals this opponent + venue let the team score vs its usual rate;
   defence = how few goals the opponent + venue let it concede vs its usual rate. Same scale everywhere. */
const FDR_COLORS = { 1: ["#00ff85", "#37003c"], 2: ["#9dffcf", "#37003c"], 3: ["#ece4ee", "#37003c"], 4: ["#ff8fb6", "#37003c"], 5: ["#e90052", "#fff"] };
function fxCell(f, mode = "att") {
  const d = mode === "att" ? f.fdr_att : f.fdr_def;
  const [bg, fg] = FDR_COLORS[d] || FDR_COLORS[3];
  const tip = `Difficulty ${d}/5 for ${mode === "att" ? "attackers" : "defenders"}` +
    (f.date ? ` · ${f.date}` : "") +
    (f.att != null ? ` · expected goals x${f2(f.att)} of usual` : "") +
    (f.cs != null ? ` · clean-sheet chance ${Math.round(f.cs * 100)}%` : "") +
    (f.notes && f.notes.length ? " · " + f.notes.join("; ") : "") +
    (f.min_mult != null && f.min_mult < 1 ? ` · minutes x${f2(f.min_mult)} (rotation/fatigue record)` : "");
  return `<span class="fx ${f.congested ? "cong" : ""}" style="background:${bg};color:${fg}" title="${esc(tip)}">${esc(f.opp.toUpperCase())} (${f.home ? "H" : "A"})</span>`;
}
function gwFixtures(p, i, mode) {
  const fl = p.fixtures[i] || [];
  if (!fl.length) return `<span class="fx" style="background:#240028;color:#fff">BLANK</span>`;
  return fl.map(f => fxCell(f, mode)).join(" ");
}
const weighted = p => p.xp.reduce((s, x, i) => s + x * (state.weights[i] ?? 1), 0);

/* ---------------- players */
async function loadPlayers() {
  const j = await api(`/api/players?${q()}`);
  state.players = j.players; state.gws = j.gws; state.weights = j.weights; state.teams = j.teams;
  state.rules = j.rules || { budget: 100, team_limit: 3, ft_per_gw: 1, ft_max: 5, hit: 4, chips: ["wildcard", "freehit", "bboost", "3xc"] };
  j.players.forEach(p => {
    const w = p.workload || {};
    p.pl_start_share = w.pl_start_share ?? null;
    p.club_start_rate = w.club_start_rate_8 ?? null;
    p.role = w.recent_role ?? null;
    p.intl_mins = w.intl_mins_10d ?? null;
  });
  state.byId = Object.fromEntries(j.players.map(p => [p.id, p]));
  const s = j.sources || {};
  $("#sources").textContent = state.comp === "ucl"
    ? `· UEFA: ${s.uefa?.players ?? 0} players · FotMob: ${s.fotmob?.ok ? s.fotmob.matched + " players matched" : "unavailable"}`
    : `· FotMob: ${s.fotmob?.ok ? s.fotmob.matched + " players matched" : "unavailable"} · Cups & Europe: ${s.cups ? s.cups.fixtures + " fixtures (UEFA, Wikipedia)" + (s.cups.missing.length ? ", missing " + s.cups.missing.join(", ") : "") : "unavailable"}`;
  const sel = $("#fTeam");
  sel.innerHTML = '<option value="">All teams</option>' +
    Object.values(j.teams).sort((a, b) => a.name.localeCompare(b.name)).map(t => `<option>${esc(t.short)}</option>`).join("");
  restoreValue("fTeam");
  renderPlayers();
}

const VIEWS = {
  proj: [
    ["xp_next", "xP next", f2], ["xp_total", "xP horizon", f1], ["xp_weighted", "xP weighted", f1],
    ["exp_mins", "Exp mins", f1], ["form", "Form", f1], ["total_points", "Pts", null],
  ],
  att: [
    ["xg", "xG", f2], ["xa", "xA", f2], ["goals", "G", null], ["assists", "A", null], ["g_minus_xg", "G−xG", f2],
    ["xg90", "xG/90", f2], ["xa90", "xA/90", f2], ["shots90", "Shots/90", f2], ["kp90", "KP/90", f2],
    ["xgchain90", "xGChain/90", f2], ["xgbuildup90", "xGBuild/90", f2], ["last4_xgi", "xGI L4", f2], ["xp_total", "xP horizon", f1],
  ],
  def: [
    ["cs", "CS", null], ["xgc", "xGC", f2], ["dc90", "DefCon/90", f2], ["saves90", "Saves/90", f2],
    ["bonus90", "Bonus/90", f2], ["p60", "P(60+)", f2], ["minutes", "Mins", null], ["xp_total", "xP horizon", f1],
  ],
  load: [
    ["allcomp_mins", "All-comp mins", null], ["minutes", "PL mins", null], ["mins_14d", "Mins 14d", null],
    ["intl_mins", "Intl mins 10d", null], ["pl_start_share", "PL start %", pct], ["club_start_rate", "Club start % (8)", pct],
    ["role", "Recent role", null], ["load_label", "Heavy-load record", loadBadge],
    ["load_min_mult", "Mins when congested", f2], ["load_perf_mult", "Output when congested", f2],
    ["congested_gws", "Congested GWs", null], ["injury_risk", "Injury risk", riskBadge], ["acwr", "Workload ratio", f2],
    ["return_speed", "Return speed", f2], ["xp_total", "xP horizon", f1],
  ],
};
function riskBadge(r) {
  if (!r) return "–";
  return `<span class="load ${r === "High" ? "load-rotated" : r === "Elevated" ? "load-drops" : "load-handles"}">${esc(r)}</span>`;
}
function pct(x) { return x == null ? "–" : Math.round(x * 100) + "%"; }
function loadBadge(l) {
  if (!l) return "–";
  const cls = l.startsWith("Thrives") ? "thrives" : l.startsWith("Handles") ? "handles" : l.startsWith("Output") ? "drops" : l.startsWith("Rotated") ? "rotated" : "limited";
  return `<span class="load load-${cls}">${esc(l.replace(" under heavy load", "").replace(" congested-match data", " data"))}</span>`;
}

function renderPlayers() {
  const s = $("#fSearch").value.trim().toLowerCase(), pos = $("#fPos").value, team = $("#fTeam").value;
  const maxP = parseFloat($("#fPrice").value) || 99, minM = parseInt($("#fMins").value) || 0;
  const view = VIEWS[$("#fView").value];
  let rows = state.players.filter(p =>
    (!pos || p.pos === pos) && (!team || p.team_short === team) && p.price <= maxP && p.minutes >= minM &&
    (!s || p.name.toLowerCase().includes(s) || p.full_name.toLowerCase().includes(s)));
  const { key, asc } = state.sort;
  rows.sort((a, b) => ((a[key] ?? -1e9) > (b[key] ?? -1e9) ? 1 : -1) * (asc ? 1 : -1));
  rows = rows.slice(0, 150);
  const mine = new Set((state.team?.squad || []).map(p => p.id));
  const cols = [["name", "Player"], ["team_short", "Team"], ["pos", "Pos"], ["price", "£"], ["own", "Own%"],
    ...view.map(v => [v[0], v[1]]), ["eo", "League EO"], ["_fx", "Next fixtures"], ["_act", ""]];
  $("#playersTable").innerHTML =
    `<thead><tr>${cols.map(([k, l]) => `<th data-k="${k}" class="${k === key ? "sorted" + (asc ? " asc" : "") : ""} ${["name", "team_short", "pos", "_fx", "_act"].includes(k) ? "" : "num"}">${l}</th>`).join("")}</tr></thead><tbody>` +
    rows.map(p => `<tr>
      <td><span class="pname">${esc(p.name)}</span>${mine.has(p.id) ? ' <span class="badge v-IN">YOURS</span>' : ""}${p.status !== "a" ? ` <span class="badge v-SELL" title="${esc(p.news)}">${p.chance ?? 0}%</span>` : ""}${p.pens ? ' <span class="badge v-BENCH" title="On penalties">PEN</span>' : ""}</td>
      <td>${esc(p.team_short)}</td><td><span class="pos">${p.pos}</span></td>
      <td class="num">${p.price.toFixed(1)}</td><td class="num">${f1(p.own)}</td>
      ${view.map(([k, , fmt]) => `<td class="num">${fmt ? fmt(p[k]) : p[k] ?? "–"}</td>`).join("")}
      <td class="num">${state.eo[p.id] != null ? state.eo[p.id] + "%" : "–"}</td>
      <td>${[0, 1, 2].map(i => gwFixtures(p, i, p.pos === "GKP" || p.pos === "DEF" ? "def" : "att")).join(" ")}</td>
      <td><button class="mini-btn lock ${state.locks.has(p.id) ? "on" : ""}" data-lock="${p.id}" title="Force into team">Lock</button>
          <button class="mini-btn ban ${state.bans.has(p.id) ? "on" : ""}" data-ban="${p.id}" title="Never recommend">Ban</button></td>
    </tr>`).join("") + "</tbody>";
}
$("#playersTable").addEventListener("click", e => {
  const th = e.target.closest("th");
  if (th && th.dataset.k && !th.dataset.k.startsWith("_")) {
    const k = th.dataset.k === "eo" ? null : th.dataset.k;
    if (!k) return;
    state.sort = { key: k, asc: state.sort.key === k ? !state.sort.asc : false };
    return renderPlayers();
  }
  const l = e.target.dataset.lock, b = e.target.dataset.ban;
  if (l) { toggle(state.locks, +l); state.bans.delete(+l); }
  if (b) { toggle(state.bans, +b); state.locks.delete(+b); }
  if (l || b) { saveConfig(); renderPlayers(); renderLockBan(); }
});
const toggle = (set, v) => (set.has(v) ? set.delete(v) : set.add(v));
["#fSearch", "#fPos", "#fTeam", "#fPrice", "#fMins", "#fView"].forEach(s => ["input", "change"].forEach(ev => $(s).addEventListener(ev, renderPlayers)));

/* ---------------- fixtures */
async function loadFixtures() {
  const j = await api(`/api/fixtures?${q()}`);
  state.fixtures = j;
  renderFixtures();
}
function renderFixtures() {
  const j = state.fixtures; if (!j) return;
  const mode = $("#fxMode").value;
  const key = mode === "att" ? "fdr_att" : "fdr_def";
  // average difficulty over the run (blanks count as 5 — nothing to score from)
  const avg = t => { const gw = t.gws.map(g => g.length ? g.reduce((s, f) => s + f[key], 0) / g.length - (g.length - 1) * 1.5 : 5); return gw.reduce((s, x) => s + x, 0) / gw.length; };
  const rows = [...j.teams].sort((a, b) => avg(a) - avg(b));
  $("#fixturesTable").innerHTML =
    `<thead><tr><th>Team</th><th class="num">${mode === "att" ? "Attack" : "Defence"} rating</th>${j.gws.map(g => `<th>GW${g}</th>`).join("")}<th class="num">Avg difficulty</th></tr></thead><tbody>` +
    rows.map(t => `<tr><td class="pname">${esc(t.name)}</td>
      <td class="num">${mode === "att" ? f2(t.att) : f2(t.def)}</td>
      ${t.gws.map(g => `<td>${g.length ? g.map(f => fxCell(f, mode)).join("") : '<span class="fx" style="background:#240028;color:#fff;width:100%">BLANK</span>'}</td>`).join("")}
      <td class="num"><b>${f1(avg(t))}</b></td></tr>`).join("") + "</tbody>";
}
$("#fxMode").addEventListener("input", renderFixtures);

/* ---------------- my team */
async function loadTeam() {
  const id = $("#teamId").value.trim();
  if (state.comp !== "ucl" && !id) return;
  const ft = $("#ftOverride").value;
  const extra = `&lock=${[...state.locks].join(",")}&ban=${[...state.bans].join(",")}${ft !== "" ? "&ft=" + ft : ""}${$("#diffMode")?.checked ? "&diff=1" : ""}${$("#followMode")?.checked && state.comp === "fpl" ? "&follow=1" : ""}${$("#maxK")?.value ? "&maxk=" + $("#maxK").value : ""}`;
  const res = await api(`/api/team/${id}?${q()}${extra}`);
  if (res.needs_squad) {  // UCL: no squad saved yet -> squad builder
    state.team = null;
    if (typeof openSquadBuilder === "function") openSquadBuilder(res.squad_ids || [], res.message);
    return;
  }
  state.team = res;
  $("#squadBuilder").hidden = true;
  state.chips = null;
  $("#chipsEmpty").hidden = false; $("#chipsBody").hidden = true;
  if (typeof renderCaptains === "function") setTimeout(renderCaptains, 0);
  renderTeam(); renderTransfers();
  const sel = $("#leagueSel");
  sel.innerHTML = '<option value="">Choose a mini-league…</option>' +
    state.team.entry.leagues.map(l => `<option value="${l.id}">${esc(l.name)} (#${l.rank ?? "–"})</option>`).join("");
  const saved = $("#leagueId").value.trim();
  if (saved && state.team.entry.leagues.some(l => String(l.id) === saved)) { sel.value = saved; $("#leagueId").value = ""; }
}

function card(p, opts = {}) {
  const v = opts.verdict ?? p.verdict;
  const cap = opts.captain ? '<span class="cap">C</span>' : opts.vice ? '<span class="cap v">V</span>' : "";
  return `<div class="pc ${state.selected === p.id ? "selected" : ""}" data-pid="${p.id}">
    <div class="shirt">${cap}${esc(p.team_short)}</div>
    <div class="nm">${esc(p.name)}</div>
    <div class="xp" title="xP next GW · xP over ${state.gws.length} GWs">${opts.xpText ?? `${f1(p.xp_next)} · ${f1(p.xp_total)}`}</div>
    ${v ? `<div class="vd v-${v}">${v}</div>` : ""}
  </div>`;
}
function pitch(xi, bench, opts = {}) {
  const row = pos => `<div class="prow">${xi.filter(p => p.pos === pos).map(p => card(p, {
    captain: p.id === opts.captain, vice: p.id === opts.vice, verdict: opts.verdictFor?.(p), xpText: opts.xpFor?.(p) })).join("")}</div>`;
  return ["GKP", "DEF", "MID", "FWD"].map(row).join("") +
    `<div class="prow bench">${bench.map(p => card(p, { verdict: opts.verdictFor?.(p), xpText: opts.xpFor?.(p) })).join("")}</div>`;
}

function renderTeam() {
  const t = state.team;
  $("#teamEmpty").hidden = true; $("#teamBody").hidden = false;
  const sells = t.squad.filter(p => p.verdict === "SELL").length;
  $("#teamTiles").innerHTML = [
    ["Team", esc(t.entry.name)], ["Overall rank", t.entry.overall_rank?.toLocaleString() ?? "–"],
    ["Points", t.entry.points ?? "–"], ["Bank", cur() + t.bank.toFixed(1) + "m"],
    ["Free transfers", t.free_transfers], ["Squad value", cur() + t.squad_value + "m"],
    ["Sell flags", sells, sells ? "accent" : ""],
  ].map(([k, v, c]) => `<div class="tile ${c || ""}"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("");
  $("#pickNote").textContent = `Squad as of GW${t.picks_gw} deadline`;
  $("#fhNote").hidden = !t.free_hit_gw;
  if (t.free_hit_gw) $("#fhNote").innerHTML = `<b>Your Free Hit is over.</b> The GW${t.free_hit_gw} team was for that week only. FPL has put back your GW${t.picks_gw} squad and bank, so everything here uses that squad. Nothing to undo: just plan your GW${state.gws[0]} transfers from it.`;
  const xi = t.squad.filter(p => p.slot <= 11), bench = t.squad.filter(p => p.slot > 11).sort((a, b) => a.slot - b.slot);
  const cap = t.squad.find(p => p.is_captain)?.id, vice = t.squad.find(p => p.is_vice)?.id;
  $("#pitch").innerHTML = pitch(xi, bench, { captain: cap, vice, xpFor: t.lineup?.two_days ? p => `${f1(p.xp_next)} · ${dayName(t, p.match_day)}` : undefined });
  renderLineupNote(t, xi, bench, cap, vice);
  if (!state.selected || !t.squad.some(p => p.id === state.selected)) state.selected = null;
  renderDetail();

  $("#squadTable").innerHTML =
    `<thead><tr><th>Player</th><th>Verdict</th><th class="num">Sell £</th><th class="num">Form</th><th class="num">G−xG</th>
     ${state.gws.map(g => `<th>GW${g}</th>`).join("")}<th class="num">Total</th></tr></thead><tbody>` +
    t.squad.map(p => `<tr class="clickable" data-pid="${p.id}">
      <td><span class="pos">${p.pos}</span> <span class="pname">${esc(p.name)}</span> <span class="muted">${esc(p.team_short)}</span></td>
      <td><span class="badge v-${p.verdict}">${p.verdict}</span></td>
      <td class="num">${p.sell_price.toFixed(1)}</td><td class="num">${f1(p.form)}</td>
      <td class="num ${p.g_minus_xg < -0.9 ? "posv" : p.g_minus_xg > 1.5 ? "neg" : ""}">${f2(p.g_minus_xg)}</td>
      ${p.xp.map((x, i) => `<td><b>${f1(x)}</b> ${gwFixtures(p, i, p.pos === "GKP" || p.pos === "DEF" ? "def" : "att")}</td>`).join("")}
      <td class="num"><b>${f1(p.xp_total)}</b></td></tr>`).join("") + "</tbody>";
}

/* UCL matchdays run over two days: which day a player's match is on */
function dayName(t, d) {
  const iso = t.day_dates?.[d];
  return iso ? new Date(iso + "T12:00:00Z").toLocaleDateString("en-GB", { weekday: "short" }) : d ? `day ${d}` : "–";
}
/* UCL: the plan for the matchday - who starts, who comes on if a day-1 starter blanks, where the armband goes */
function uclPlanHtml(t, L, nameOf) {
  if (!L) return "";
  const nm = id => `<b>${esc(nameOf(id))}</b>`;
  if (!L.two_days) return "All of this matchday's games are on one day, so there are no substitutions to plan.";
  const d1 = dayName(t, 1), d2 = dayName(t, 2);
  const parts = [`Start players who play on <b>${d1}</b> where it costs little; ${d2} players wait on the bench.`];
  if (L.swaps.length) parts.push(`After ${d1}'s games (up to ${L.subs_allowed} substitution${L.subs_allowed === 1 ? "" : "s"}): ` +
    L.swaps.map(s => `if ${nm(s.out)} blanks (${Math.round(s.p_blank * 100)}% chance), bring on ${nm(s.in)}`).join("; ") + ".");
  else parts.push(`No ${d2} bench player is worth bringing on for a ${d1} starter.`);
  const C = L.captain_switch;
  if (C?.switchable) parts.push(`Captain ${nm(C.captain)} (${d1}); if he blanks, move the armband to ${nm(C.switch_to)} (${d2}).`);
  const gk = L.xi.find(id => (state.byId[id] || {}).pos === "GKP"), gkSwap = L.swaps.find(s => s.out === gk);
  if (!L.keepers_split) parts.push(`<span style="color:#e90052">Both your keepers play on the same day, so there's no keeper switch.</span> Transfer plans give extra credit for keepers on different days.`);
  else if (gkSwap) parts.push(`Your keepers play on different days: that's the ${nm(gk)} → ${nm(gkSwap.in)} switch above.`);
  else if (L.days[gk] === 2) parts.push(`Your keepers play on different days, but ${nm(gk)} (${d2}) projects clearly more, so he starts and there's no switch to make.`);
  else parts.push(`Your keepers play on different days; a switch isn't worth one of your substitutions this time.`);
  return parts.join(" ");
}

/* The pitch is the highest-xP line-up for the coming gameweek; say what that changes from the one last set on FPL */
function renderLineupNote(t, xi, bench, cap, vice) {
  if (t.lineup) {
    const n = pos => xi.filter(p => p.pos === pos).length;
    $("#pitchTitle").textContent = `Best line-up · MD${state.gws[0]} · ${n("DEF")}-${n("MID")}-${n("FWD")}`;
    $("#lineupNote").innerHTML = uclPlanHtml(t, t.lineup, id => t.squad.find(p => p.id === id)?.name ?? "–") + " The Transfers tab shows the plan after the recommended moves.";
    return;
  }
  const name = id => `<b>${esc(t.squad.find(p => p.id === id)?.name ?? "–")}</b>`;
  const n = pos => xi.filter(p => p.pos === pos).length;
  const unit = state.comp === "ucl" ? "MD" : "GW";
  $("#pitchTitle").textContent = `Best line-up · ${unit}${state.gws[0]} · ${n("DEF")}-${n("MID")}-${n("FWD")}`;
  const total = xi.reduce((s, p) => s + p.xp_next, 0) + (t.squad.find(p => p.id === cap)?.xp_next ?? 0);
  let html = `Highest xP from the squad you own: ${f1(total)} xP with captain ${name(cap)}${vice ? `, vice ${name(vice)}` : ""}.`;
  if (xi[0]?.last_slot) {  // FPL only: UEFA doesn't show the line-up you set
    const start = xi.filter(p => p.last_slot > 11), drop = bench.filter(p => p.last_slot <= 11);
    const was = t.squad.find(p => p.was_captain)?.id;
    const ch = [];
    if (start.length) ch.push(`start ${start.map(p => name(p.id)).join(", ")}`, `bench ${drop.map(p => name(p.id)).join(", ")}`);
    if (was && was !== cap) ch.push(`move the armband from ${name(was)} to ${name(cap)}`);
    html += ch.length ? ` Change from your GW${t.picks_gw} line-up: ${ch.join("; ")}.` : ` Same as your GW${t.picks_gw} line-up.`;
  }
  $("#lineupNote").innerHTML = html + " The Transfers tab shows the line-up after the recommended moves.";
}

function renderDetail() {
  const p = state.team?.squad.find(x => x.id === state.selected);
  if (!p) { $("#playerDetail").innerHTML = '<p class="muted">Select a player to see why they\'re a hold or a sell.</p>'; return; }
  const alt = state.byId[p.alt];
  const max = Math.max(1, ...p.xp);
  $("#playerDetail").innerHTML = `
    <h2>${esc(p.full_name)}</h2>
    <div class="sub">${esc(p.team_short)} · ${p.pos} · ${cur()}${p.price.toFixed(1)}m (sell ${cur()}${p.sell_price.toFixed(1)}m) · ${f1(p.own)}% owned</div>
    <span class="badge v-${p.verdict}" style="font-size:13px">${p.verdict}</span>
    <ul>${p.reasons.map(r => `<li>${esc(r)}</li>`).join("")}</ul>
    <div class="kv">
      <div><b>${f1(p.xp_total)}</b><span>xP ${state.gws.length} GWs</span></div>
      <div><b>${p.last4_pts}</b><span>Pts last 4</span></div>
      <div><b>${f2(p.last4_xgi)}</b><span>xGI last 4</span></div>
      <div><b>${f2(p.xg90)}</b><span>xG / 90</span></div>
      <div><b>${f2(p.xa90)}</b><span>xA / 90</span></div>
      <div><b>${f1(p.exp_mins)}</b><span>Exp. mins</span></div>
      ${p.pos === "GKP" ? `<div><b>${f2(p.saves90)}</b><span>Saves / 90</span></div>` : `<div><b>${f2(p.dc90)}</b><span>DefCon / 90</span></div>`}
      <div><b>${f2(p.g_minus_xg)}</b><span>Goals − xG</span></div>
    </div>
    <div class="bars">${p.xp.map((x, i) => `<div class="b"><em>${f1(x)}</em><i style="height:${(x / max) * 70}%"></i>GW${state.gws[i]}${(p.fixtures[i] || []).some(f => f.congested) ? " ⚡" : ""}</div>`).join("")}</div>
    ${alt ? `<p class="muted" style="margin-top:12px">Best affordable ${p.pos}: <b>${esc(alt.name)}</b> (${esc(alt.team_short)}, ${cur()}${alt.price.toFixed(1)}m) — ${f1(alt.xp_total)} xP over the horizon.</p>` : ""}
    ${workloadHtml(p)}`;
}

function injuryHtml(p) {
  const i = p.injury;
  if (!i) return "";
  const ramps = (p.fixtures || []).map((fl, k) => fl.find(f => f.ramp) ? `GW${state.gws[k]} ${Math.round(fl.find(f => f.ramp).ramp * 100)}%` : null).filter(Boolean);
  return `
    <div class="section-h">Injury risk &amp; recovery ${riskBadge(i.risk_label)}</div>
    <div class="kv">
      <div><b>${i.acwr != null ? f2(i.acwr) : "–"}</b><span>Workload ratio (7d vs 28d)</span></div>
      <div><b>${i.absences_12m}</b><span>Absences, 12 months</span></div>
      <div><b>x${f2(i.risk_rr)}</b><span>Risk vs league avg</span></div>
      <div><b>${i.n_returns ? f2(i.speed) : "–"}</b><span>Return speed (1 = avg)</span></div>
    </div>
    <p class="muted">${esc(i.speed_label)}${i.state === "returning" ? ` · currently match ${i.k_next} back from a ${i.bucket_now} absence` : i.state === "out" ? ` · out now (${i.bucket_now} absence)` : ""}${ramps.length ? ` · minutes ramp: ${ramps.join(", ")}` : ""}.
    Workload ratio above 1.5 = minutes spike. Absences are inferred from gaps in matchday squads, so suspensions or being dropped count too.</p>
    ${i.absences.length ? `<table class="tbl mini"><thead><tr><th>Absence</th><th class="num">Days</th><th>Length</th></tr></thead><tbody>${i.absences.map(a => `<tr><td>${esc(a.from)} → ${esc(a.to)}</td><td class="num">${a.days}</td><td>${a.bucket}</td></tr>`).join("")}</tbody></table>` : ""}`;
}

function workloadHtml(p) {
  const w = p.workload;
  if (!w) return '<p class="muted">No FotMob match log for this player — projections use Premier League data only.</p>';
  const comps = Object.entries(w.by_comp || {});
  const cong = (p.fixtures || []).flatMap((fl, i) => fl.filter(f => f.notes && f.notes.length).map(f => `GW${state.gws[i]} ${f.opp}: ${f.notes.join("; ")}`));
  return `
    <div class="section-h">Heavy fixture load · last 12 months ${loadBadge(w.label)}</div>
    <table class="tbl mini">
      <thead><tr><th></th><th class="num">Matches</th><th class="num">Start rate</th><th class="num">G+A /90</th><th class="num">Rating</th></tr></thead>
      <tbody>
        <tr><td>After ≤3 days' rest / heavy week</td><td class="num">${w.congested_matches}</td><td class="num">${pct(w.start_rate_congested)}</td><td class="num">${f2(w.ga90_congested)}</td><td class="num">${f2(w.rating_congested)}</td></tr>
        <tr><td>Normal rest</td><td class="num">${w.normal_matches}</td><td class="num">${pct(w.start_rate_normal)}</td><td class="num">${f2(w.ga90_normal)}</td><td class="num">${f2(w.rating_normal)}</td></tr>
      </tbody>
    </table>
    <p class="muted">Applied to congested fixtures (⚡): minutes x${f2(w.min_mult)}, attacking output x${f2(w.perf_mult)} — shrunk towards the league average so small samples don't dominate.</p>
    <div class="section-h">This season, all competitions</div>
    <table class="tbl mini"><thead><tr><th>Comp</th><th class="num">Apps</th><th class="num">Starts</th><th class="num">Mins</th><th class="num">G</th><th class="num">A</th></tr></thead><tbody>
      ${comps.map(([c, b]) => `<tr><td><span class="comp comp-${c}">${c}</span></td><td class="num">${b.apps}</td><td class="num">${b.starts}</td><td class="num">${b.mins}</td><td class="num">${b.goals}</td><td class="num">${b.assists}</td></tr>`).join("") || '<tr><td colspan="6" class="muted">No matches yet</td></tr>'}
    </tbody></table>
    <p class="muted">Last 7 days: ${w.mins_7d} mins · last 14 days: ${w.mins_14d} mins · PL start share: ${pct(w.pl_start_share)} · role: ${esc(w.recent_role ?? "–")}${w.usual_role && w.usual_role !== w.recent_role ? ` (usually ${esc(w.usual_role)})` : ""}</p>
    ${cong.length ? `<div class="section-h">Fixture congestion ahead</div><ul class="flags">${cong.map(c => `<li>${esc(c)}</li>`).join("")}</ul>` : ""}
    ${injuryHtml(p)}
    <div class="section-h">Recent matches</div>
    <table class="tbl mini"><tbody>
      ${(w.recent || []).map(m => `<tr><td>${esc(m.date)}</td><td><span class="comp comp-${m.comp}" title="${esc(m.league)}">${m.comp}</span></td>
        <td>${esc(m.comp === "INT" ? m.team + " v " + m.opp : "v " + m.opp)}</td>
        <td class="num">${m.start ? m.mins + "'" : m.bench && !m.mins ? "bench" : m.mins ? "sub " + m.mins + "'" : "–"}</td>
        <td>${esc(m.pos ?? "")}</td><td class="num">${m.rating ? f1(m.rating) : ""}</td><td>${m.g ? "⚽".repeat(m.g) : ""}${m.a ? " 🅰".repeat(m.a) : ""}</td></tr>`).join("")}
    </tbody></table>`;
}
document.addEventListener("click", e => {
  const el = e.target.closest("#pitch .pc, #squadTable tr[data-pid]");
  if (!el) return;
  state.selected = +el.dataset.pid;
  $$("#pitch .pc").forEach(c => c.classList.toggle("selected", +c.dataset.pid === state.selected));
  renderDetail();
});

/* ---------------- transfers */
function renderTransfers() {
  const t = state.team; if (!t) return;
  const best = t.best;
  $("#advice").innerHTML = `<b>Recommendation:</b> ${esc(t.advice)} <span class="muted" style="color:#d9c6dc">· ${t.free_transfers} free transfer(s), ${cur()}${t.bank.toFixed(1)}m ITB</span>` +
    (t.follow_mode && !t.follow_pending ? `<div class="muted" style="color:#d9c6dc;margin-top:4px">Follow the proven is on: gains include a nudge of up to +15% for players proven managers own and are buying, so they read higher than pure expected points.</div>` : "") +
    (t.diff_mode ? `<div class="muted" style="color:#d9c6dc;margin-top:4px">Differential mode is on: gains are discounted by top-1k ownership.</div>` : "");
  $("#scenarios").innerHTML = t.scenarios.map((s, si) => {
    const label = s.max_transfers === 0 ? "Roll / no transfer" : `${s.max_transfers} transfer${s.max_transfers > 1 ? "s" : ""}`;
    return `<div class="sc ${best && s.max_transfers === best.max_transfers ? "best" : ""}">
      <h4>${label}${s.max_transfers > t.free_transfers ? ' <span class="badge v-WATCH">HIT</span>' : ""}</h4>
      <div class="gain">${s.gain >= 0 ? "+" : ""}${f1(s.gain)} <small>weighted xP vs. holding${s.hits ? ` · includes −${s.hits * 4} hit` : ""}</small></div>
      ${s.pairs.map((pr, pi) => {
        const o = state.byId[pr.out], i = state.byId[pr.in];
        const eo = id => (state.eo[id] != null ? ` · ${state.eo[id]}% league EO` : "") + (t.top_eo ? ` · ${t.top_eo[id] ?? 0}% top-1k EO` : "");
        return `<div class="pair drillable" data-si="${si}" data-pi="${pi}" title="Compare and see alternatives"><div class="o">${esc(o.name)}<small>${o.team_short} · ${cur()}${(t.squad.find(x => x.id === o.id)?.sell_price ?? o.price).toFixed(1)} · ${f1(o.xp_total)} xP${eo(o.id)}${priceTag(o)}</small></div><div>→</div>
          <div class="i">${esc(i.name)}<small>${i.team_short} · ${cur()}${i.price.toFixed(1)} · ${f1(i.xp_total)} xP${eo(i.id)}${priceTag(i)}${provenTag(i.id)}</small></div></div>`;
      }).join("") || '<div class="pair muted" style="grid-template-columns:1fr">Keep the squad, bank the transfer.</div>'}
      <div class="muted" style="margin-top:6px">Bank after: ${cur()}${(s.bank_after / 10).toFixed(1)}m${s.pairs.length ? " · click a move to drill down" : ""}</div>
      ${state.comp === "ucl" && s.pairs.length ? `<button class="mini-btn on lock" style="margin-top:8px" data-madesc="${si}" title="Updates your saved UCL squad and bank">I've made these transfers</button>` : ""}
    </div>`;
  }).join("");
  $("#drill").hidden = true;
  if (best) {
    const xi = best.xi_next.map(i => state.byId[i]), bench = best.lineup ? best.bench_next.map(i => state.byId[i]) : best.bench_next.map(i => state.byId[i]).sort((a, b) => (b.pos === "GKP") - (a.pos === "GKP") || b.xp_next - a.xp_next);
    const capOrder = [...xi].sort((a, b) => b.xp_next - a.xp_next);
    const incoming = new Set(best.in);
    $("#xiPitch").innerHTML = pitch(xi, bench, { captain: best.captains[0], vice: best.lineup?.vice ?? capOrder.find(p => p.id !== best.captains[0])?.id, verdictFor: p => incoming.has(p.id) ? "IN" : null,
      xpFor: best.lineup?.two_days ? p => `${f1(p.xp_next)} · ${dayName(t, best.lineup.days[p.id])}` : undefined });
    $("#xiNote").textContent = `Captain: ${state.byId[best.captains[0]].name} (${f1(state.byId[best.captains[0]].xp_next)} xP)`;
    if (best.lineup) $("#xiNote").innerHTML = uclPlanHtml(t, best.lineup, id => state.byId[id]?.name ?? "–");
  }
  renderLockBan();
  if (typeof renderProvenTransfers === "function") renderProvenTransfers();
}
/* proven managers' ownership / buying of an incoming player, on transfer suggestions */
function provenTag(id) {
  const m = typeof provenMovesFor === "function" ? provenMovesFor(id) : null;
  if (!m || (m.own < 1 && m.in < 1)) return "";
  return ` · <span style="color:#2a78d6;font-weight:600">proven: ${m.own}% own${m.in >= 1 ? `, ${m.in}% just bought` : ""}</span>`;
}
/* price change due by tomorrow -> small tag on transfer suggestions */
function priceTag(p) {
  const t = p?.price_trend;
  if (!t?.direction || t.eta == null || t.eta > 1) return "";
  return ` · <span style="color:${t.direction === "rise" ? "#2a78d6" : "#e90052"};font-weight:700">${t.direction === "rise" ? "▲" : "▼"} ${esc(t.label.toLowerCase())}</span>`;
}

/* other-competition context around a GW for one player: midweek games, rest, rotation adjustments */
function aroundGw(p, i) {
  const bits = [];
  (p.fixtures[i] || []).forEach(f => {
    (f.notes || []).forEach(n => bits.push(esc(n)));
    if (f.pre_rest) bits.push("big midweek game straight after — rotation risk");
    if (f.congested) bits.push("short rest before this one ⚡");
    if (f.min_mult != null && f.min_mult < 0.97) bits.push(`minutes x${f2(f.min_mult)}`);
    if (f.ramp) bits.push(`returning from absence: minutes ${Math.round(f.ramp * 100)}%`);
  });
  return bits.length ? `<div class="muted" style="font-size:11.5px;margin-top:3px;white-space:normal">${bits.join(" · ")}</div>` : "";
}

/* ---------------- transfer drill-down: compare out vs in, and every alternative for the slot */
function openDrill(si, pi, pickId) {
  const t = state.team, s = t.scenarios[si], pr = s.pairs[pi];
  const out = { ...state.byId[pr.out], ...(t.squad.find(x => x.id === pr.out) || {}) };
  const rec = state.byId[pr.in];
  const inn = state.byId[pickId ?? pr.in];
  // the slot's budget: what the recommended player costs plus whatever is left in the bank after the plan
  const budget = rec.now_cost + s.bank_after;
  const squadAfter = new Set(s.squad); squadAfter.delete(rec.id);
  const teams = {};
  squadAfter.forEach(id => { const p = state.byId[id]; if (p) teams[p.team] = (teams[p.team] || 0) + 1; });
  const alts = state.players
    .filter(p => p.pos === out.pos && !squadAfter.has(p.id) && p.id !== out.id && p.now_cost <= budget
      && (teams[p.team] || 0) < 3 && p.status !== "u" && !state.bans.has(p.id))
    .sort((a, b) => weighted(b) - weighted(a)).slice(0, 15);
  const wOut = weighted(out);

  const fx = (p, i) => gwFixtures(p, i, p.pos === "GKP" || p.pos === "DEF" ? "def" : "att");
  const row = (label, a, b, better) => {
    const cls = better == null ? "" : better > 0 ? "posv" : better < 0 ? "neg" : "";
    return `<tr><td class="muted">${label}</td><td class="num">${a}</td><td class="num ${cls}">${b}</td></tr>`;
  };
  const cmp = (k, fmt = f2, lowerBetter = false) => row(k[1], fmt(out[k[0]]), fmt(inn[k[0]]),
    out[k[0]] == null || inn[k[0]] == null ? null : (lowerBetter ? -1 : 1) * Math.sign(inn[k[0]] - out[k[0]]));
  const eoTxt = p => (state.eo[p.id] != null ? state.eo[p.id] + "%" : "–");

  $("#drill").hidden = false;
  $("#drill").innerHTML = `
    <div class="card-h"><h3>${esc(out.name)} → ${esc(inn.name)}${inn.id !== rec.id ? ` <span class="badge v-WATCH">ALTERNATIVE</span>` : ""}</h3>
      <span class="muted">Slot budget ${cur()}${(budget / 10).toFixed(1)}m · ${out.pos} · ${s.max_transfers}-transfer plan</span></div>
    <div class="grid-2">
      <div>
        <div class="legend" style="display:flex;gap:14px;font-size:12.5px;color:var(--muted);margin-bottom:6px">
          <span><i style="display:inline-block;width:10px;height:10px;border-radius:50%;background:#e90052;margin-right:5px"></i>${esc(out.name)} (out)</span>
          <span><i style="display:inline-block;width:10px;height:10px;border-radius:50%;background:#2a78d6;margin-right:5px"></i>${esc(inn.name)} (in)</span>
        </div>
        <div style="position:relative;height:290px"><canvas id="drillChart" role="img" aria-label="Projected points and fixture difficulty per gameweek"></canvas></div>
        <p class="muted" style="margin:4px 0 0">Next ${state.gws.length} GWs (change the Horizon at the top). Chips under each GW = fixture difficulty 1–5 (top: ${esc(out.name)}, bottom: ${esc(inn.name)}).</p>
        <table class="tbl mini" style="margin-top:10px"><thead><tr><th>GW</th><th>${esc(out.name)}</th><th>${esc(inn.name)}</th></tr></thead><tbody>
          ${state.gws.map((g, i) => `<tr><td>GW${g}</td><td><b>${f1(out.xp[i])}</b> ${fx(out, i)}${aroundGw(out, i)}</td><td><b>${f1(inn.xp[i])}</b> ${fx(inn, i)}${aroundGw(inn, i)}</td></tr>`).join("")}
        </tbody></table>
      </div>
      <div>
        <table class="tbl mini"><thead><tr><th></th><th class="num">${esc(out.name)}</th><th class="num">${esc(inn.name)}</th></tr></thead><tbody>
          ${row("Team · price", `${out.team_short} · ${cur()}${(out.sell_price ?? out.price).toFixed(1)}`, `${inn.team_short} · ${cur()}${inn.price.toFixed(1)}`)}
          ${row(`Weighted xP (${state.gws.length} GWs)`, f1(wOut), f1(weighted(inn)), Math.sign(weighted(inn) - wOut))}
          ${cmp(["xp_next", "xP next GW"])}
          ${cmp(["exp_mins", "Expected mins"], f1)}
          ${cmp(["xg90", "xG / 90"])}${cmp(["xa90", "xA / 90"])}
          ${out.pos === "GKP" ? cmp(["saves90", "Saves / 90"]) : cmp(["dc90", "DefCon / 90"])}
          ${cmp(["last4_xgi", "xGI last 4"])}${cmp(["form", "Form"], f1)}
          ${row("Goals − xG", f2(out.g_minus_xg), f2(inn.g_minus_xg))}
          ${row("Ownership · league EO", `${f1(out.own)}% · ${eoTxt(out)}`, `${f1(inn.own)}% · ${eoTxt(inn)}`)}
          ${row("Heavy-load record", loadBadge(out.load_label), loadBadge(inn.load_label))}
          ${row("Injury risk", riskBadge(out.injury_risk), riskBadge(inn.injury_risk))}
          ${row("Recent role", esc(out.workload?.recent_role ?? "–"), esc(inn.workload?.recent_role ?? "–"))}
          ${row("Congested GWs ⚡", out.congested_gws ?? "–", inn.congested_gws ?? "–")}
        </tbody></table>
        ${(inn.flags || []).length ? `<div class="section-h">Notes on ${esc(inn.name)}</div><ul class="flags">${inn.flags.map(f => `<li>${esc(f)}</li>`).join("")}</ul>` : ""}
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px">
          <button class="btn btn-primary" data-drill-lock="${inn.id}">Lock ${esc(inn.name)} &amp; re-optimise</button>
          ${inn.id === rec.id ? `<button class="btn" style="background:#efe7f0;color:var(--purple)" data-drill-ban="${rec.id}">Exclude ${esc(rec.name)} &amp; re-optimise</button>` : ""}
          ${inn.id !== rec.id ? `<button class="btn" style="background:#efe7f0;color:var(--purple)" data-drill-back="${rec.id}">Back to ${esc(rec.name)}</button>` : ""}
        </div>
      </div>
    </div>
    <div class="section-h">All options for this slot (≤ ${cur()}${(budget / 10).toFixed(1)}m, max 3 per club) · click a row to compare</div>
    <div class="scroll"><table class="tbl mini"><thead><tr><th>#</th><th>Player</th><th class="num">£</th><th class="num">Weighted xP</th><th class="num">vs ${esc(out.name)}</th>
      <th class="num">xP next</th><th class="num">Exp mins</th><th>Next 3</th><th>Load</th><th>Injury</th><th class="num">Own%</th><th class="num">League EO</th></tr></thead><tbody>
      ${alts.map((p, k) => `<tr class="clickable ${p.id === inn.id ? "me" : ""}" data-alt="${p.id}">
        <td>${k + 1}</td><td><span class="pname">${esc(p.name)}</span> <span class="muted">${esc(p.team_short)}</span>${p.id === rec.id ? ' <span class="badge v-HOLD">PICK</span>' : ""}</td>
        <td class="num">${p.price.toFixed(1)}</td><td class="num"><b>${f1(weighted(p))}</b></td>
        <td class="num ${weighted(p) >= wOut ? "posv" : "neg"}">${(weighted(p) - wOut >= 0 ? "+" : "") + f1(weighted(p) - wOut)}</td>
        <td class="num">${f2(p.xp_next)}</td><td class="num">${f1(p.exp_mins)}</td>
        <td>${[0, 1, 2].map(i => fx(p, i)).join(" ")}</td><td>${loadBadge(p.load_label)}</td><td>${riskBadge(p.injury_risk)}</td>
        <td class="num">${f1(p.own)}</td><td class="num">${eoTxt(p)}</td></tr>`).join("")}
    </tbody></table></div>`;
  $("#drill").dataset.si = si; $("#drill").dataset.pi = pi;

  // fixture-difficulty chips drawn under each GW's bars (top row = out player, bottom = in player)
  const fdrStrip = {
    id: "fdrStrip",
    afterDraw(chart) {
      const { ctx, scales: { x }, chartArea } = chart;
      const mode = p => (p.pos === "GKP" || p.pos === "DEF" ? "fdr_def" : "fdr_att");
      const w = Math.min(64, x.width / state.gws.length - 8), h = 15;
      state.gws.forEach((g, i) => {
        const cx = x.getPixelForValue(i);
        [out, inn].forEach((p, r) => {
          const f = (p.fixtures[i] || [])[0];
          const y = chartArea.bottom + 24 + r * (h + 3);
          const [bg, fg] = f ? FDR_COLORS[f[mode(p)]] || FDR_COLORS[3] : ["#240028", "#fff"];
          ctx.save();
          ctx.fillStyle = bg;
          ctx.beginPath(); ctx.roundRect(cx - w / 2, y, w, h, 3); ctx.fill();
          ctx.fillStyle = fg; ctx.font = "700 10px Inter, system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
          const n = (p.fixtures[i] || []).length;
          ctx.fillText(f ? `${f.opp.toUpperCase()} (${f.home ? "H" : "A"})${n > 1 ? " +1" : ""}` : "BLANK", cx, y + h / 2 + 0.5);
          ctx.restore();
        });
      });
    },
  };
  if (typeof mk === "function") {
    mk("drillChart", {
      type: "bar",
      plugins: [fdrStrip],
      data: { labels: state.gws.map(g => "GW" + g), datasets: [
        { label: out.name + " (out)", data: out.xp, backgroundColor: "#e90052", barThickness: 14, borderRadius: { topLeft: 4, topRight: 4 }, borderSkipped: "bottom" },
        { label: inn.name + " (in)", data: inn.xp, backgroundColor: "#2a78d6", barThickness: 14, borderRadius: { topLeft: 4, topRight: 4 }, borderSkipped: "bottom" },
      ] },
      options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        layout: { padding: { bottom: 40 } },
        scales: { x: axis("", { grid: { display: false } }), y: axis("Expected points", { beginAtZero: true }) },
        plugins: { tooltip: { callbacks: { label: it => `${it.dataset.label}: ${f2(it.raw)} xP` } } } },
    });
  }
  $("#drill").scrollIntoView({ behavior: "smooth", block: "start" });
}
$("#maxK").addEventListener("change", async () => {
  status(`Optimising every plan up to ${$("#maxK").value || "the default number of"} transfers…`, "load");
  try { await loadTeam(); status(); } catch (err) { status(err.message, "error"); }
});
$("#followMode").addEventListener("change", async e => {
  // the two modes pull in opposite directions, so only one at a time
  if (e.target.checked && $("#diffMode").checked) { $("#diffMode").checked = false; uiSave("diffMode", false); }
  uiSave("followMode", e.target.checked);
  status(e.target.checked ? "Re-optimising towards what proven managers own and are buying…" : "Re-optimising for expected points…", "load");
  try {
    await loadTeam(); status();
    if (state.team?.follow_pending) status("Proven managers are still being screened (first run ~2 min); plans use pure expected points until then.");
  } catch (err) { status(err.message, "error"); }
});
$("#diffMode").addEventListener("change", async e => {
  if (e.target.checked && $("#followMode").checked) { $("#followMode").checked = false; uiSave("followMode", false); }
  uiSave("diffMode", e.target.checked);
  status(e.target.checked ? "Re-optimising for differentials (loads top-1k ownership the first time, up to a minute)…" : "Re-optimising for expected points…", "load");
  try { await loadTeam(); status(); } catch (err) { status(err.message, "error"); }
});
$("#scenarios").addEventListener("click", async e => {
  // UCL: UEFA doesn't expose your team, so after making the moves in their app, record them here in one click
  if (e.target.dataset.madesc != null) {
    const s = state.team.scenarios[+e.target.dataset.madesc];
    const ucl = { ...(state.uclCfg || {}), squad: s.squad, bank: +(s.bank_after / 10).toFixed(1), ft: state.rules?.ft_per_gw ?? 2 };
    await fetch("/api/config", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ucl }) });
    state.uclCfg = ucl;
    status("Saved your new UCL squad — re-analysing…", "load");
    run();
    return;
  }
  const el = e.target.closest(".drillable");
  if (el) openDrill(+el.dataset.si, +el.dataset.pi);
});
$("#drill").addEventListener("click", e => {
  const si = +$("#drill").dataset.si, pi = +$("#drill").dataset.pi;
  const tr = e.target.closest("tr[data-alt]");
  if (tr) return openDrill(si, pi, +tr.dataset.alt);
  const d = e.target.dataset;
  if (d.drillBack) return openDrill(si, pi);
  if (d.drillLock) { state.locks.add(+d.drillLock); state.bans.delete(+d.drillLock); }
  if (d.drillBan) { state.bans.add(+d.drillBan); state.locks.delete(+d.drillBan); }
  if (d.drillLock || d.drillBan) { saveConfig(); renderLockBan(); run(); }
});

function renderLockBan() {
  const chip = (id, kind) => `<span class="chip">${kind === "lock" ? "🔒" : "⛔"} ${esc(state.byId[id]?.name ?? id)} <button data-rm-${kind}="${id}" title="Remove">×</button></span>`;
  $("#lockBan").innerHTML = [...state.locks].map(i => chip(i, "lock")).join("") + [...state.bans].map(i => chip(i, "ban")).join("") ||
    '<span class="muted">None. Use Lock / Ban in the Players tab to force or exclude players from the optimiser.</span>';
}
$("#lockBan").addEventListener("click", e => {
  const l = e.target.dataset.rmLock, b = e.target.dataset.rmBan;
  if (l) state.locks.delete(+l);
  if (b) state.bans.delete(+b);
  if (l || b) { saveConfig(); renderLockBan(); renderPlayers(); }
});

/* ---------------- league */
async function loadLeague() {
  const lid = state.comp === "ucl" ? $("#leagueSel").value : ($("#leagueId").value.trim() || $("#leagueSel").value);
  if (!lid) return;
  const me = $("#teamId").value.trim();
  status("Loading mini-league squads…", "load");
  try {
    state.league = await api(`/api/league/${lid}?${q()}${me ? "&entry=" + me : ""}`);
    state.eo = state.league.eo;
    renderLeague(); renderPlayers(); renderTransfers();
    saveConfig();
    status();
    // the recap belongs to the league on screen: rebuild it for the new one if it's showing
    if (typeof recapData !== "undefined") {
      recapData = null;
      if (!$("#recapBody").hidden && state.comp === "fpl") loadRecap();
    }
  } catch (e) { status(e.message, "error"); }
}
function renderLeague() {
  const L = state.league;
  $("#leagueBody").hidden = false;
  $("#leagueName").textContent = L.league.name;
  $("#strategy").innerHTML = L.strategy ? `<b>Strategy:</b> ${esc(L.strategy)}` : "Enter your Team ID to compare against rivals.";
  const sgn = x => (x > 0 ? "+" : "") + f1(x);
  $("#standings").innerHTML =
    `<thead><tr><th>#</th><th>Team</th><th class="num">Total</th><th class="num">Gap</th><th class="num">GW pts</th><th>Captain</th>
      <th class="num">xP next</th><th class="num">xP ${state.gws.length}GW</th><th class="num">Proj. gap swing</th><th class="num">Shared</th><th>Chips left</th><th class="num">ITB</th></tr></thead><tbody>` +
    [...L.managers].sort((a, b) => b.total - a.total).map(m => `<tr class="${m.is_me ? "me" : "clickable"}" data-entry="${m.entry}">
      <td>${m.rank ?? "–"}</td><td><span class="pname">${esc(m.team)}</span><br><span class="muted">${esc(m.manager)}</span></td>
      <td class="num">${m.total}</td><td class="num ${m.gap > 0 ? "neg" : m.gap < 0 ? "posv" : ""}">${m.is_me ? "–" : sgn(m.gap ?? 0)}</td>
      <td class="num">${m.gw_points}</td><td>${esc(m.captain_name ?? "–")}${m.active_chip ? ` <span class="badge v-WATCH">${esc(m.active_chip)}</span>` : ""}</td>
      <td class="num">${f1(m.xp_next)}</td><td class="num">${f1(m.xp_horizon)}</td>
      <td class="num ${m.proj_gap_horizon > 0 ? "neg" : m.proj_gap_horizon < 0 ? "posv" : ""}">${m.is_me ? "–" : sgn(m.proj_gap_horizon ?? 0)}</td>
      <td class="num">${m.is_me ? "–" : (m.shared ?? "–") + (state.comp === "ucl" ? "/11" : "/15")}</td><td>${(m.chips_left || []).join(" ") || "–"}</td><td class="num">${cur()}${m.bank.toFixed(1)}</td></tr>`).join("") + "</tbody>";
  const tbl = (rows, sign) => `<thead><tr><th>Player</th><th class="num">£</th><th class="num">League EO</th><th class="num">You</th><th class="num">xP next</th><th class="num">Swing next GW</th></tr></thead><tbody>` +
    rows.map(r => `<tr><td><span class="pos">${r.pos}</span> <span class="pname">${esc(r.name)}</span> <span class="muted">${esc(r.team)}</span></td>
      <td class="num">${r.price.toFixed(1)}</td><td class="num">${f1(r.eo)}%</td><td class="num">${r.mine ? "×" + r.mine : "–"}</td>
      <td class="num">${f2(r.xp_next)}</td><td class="num ${sign}">${sgn(r.swing_next)}</td></tr>`).join("") + "</tbody>";
  $("#threats").innerHTML = tbl(L.threats, "neg");
  $("#diffs").innerHTML = tbl(L.differentials, "posv");
  $("#rivalDetail").hidden = true;
}
$("#standings").addEventListener("click", e => {
  const tr = e.target.closest("tr[data-entry]");
  const m = state.league?.managers.find(x => String(x.entry) === tr?.dataset.entry);
  if (!m || m.is_me) return;
  const d = $("#rivalDetail");
  d.hidden = false;
  d.innerHTML = `<div class="card-h"><h3>${esc(m.team)} vs you</h3><span class="muted">${esc(m.manager)}</span></div>
    <div class="grid-2">
      <div><b class="neg">Their players you don't own</b><p>${m.their_unique.map(esc).join(", ") || "None — you're fully covered."}</p></div>
      <div><b class="posv">Your players they don't own</b><p>${m.my_unique.map(esc).join(", ") || "None."}</p></div>
    </div>
    <p class="muted">Captain: ${esc(m.captain_name)} · Projected next GW: ${f1(m.xp_next)} vs your ${f1(state.league.me?.xp_next)} · Chips left: ${(m.chips_left || []).join(", ") || "none"}</p>`;
  d.scrollIntoView({ behavior: "smooth", block: "nearest" });
});
$("#loadLeague").addEventListener("click", loadLeague);
$("#leagueSel").addEventListener("change", () => { $("#leagueId").value = ""; loadLeague(); });

/* ---------------- chips */
async function loadChips() {
  const id = $("#teamId").value.trim();
  if (state.comp !== "ucl" && !id) { status("Enter your Team ID first.", "error"); return; }
  if (state.comp === "ucl" && !state.team) { status("Save your UCL squad on My Team first.", "error"); return; }
  const lid = state.league?.league.id;
  const ft = $("#ftOverride").value;
  status("Simulating every chip in every gameweek of the window (~30s)…", "load");
  try {
    state.chips = await api(`/api/chips/${id}?x=1${lid ? "&league=" + lid : ""}${ft !== "" ? "&ft=" + ft : ""}`);
    renderChips();
    status();
  } catch (e) { status(e.message, "error"); }
}
function renderChips() {
  const c = state.chips; if (!c) return;
  $("#chipsEmpty").hidden = true; $("#chipsBody").hidden = false;
  const nm = id => state.byId[id]?.name ?? id;
  const avail = c.available.length ? c.available.map(x => `<b>${x}</b>`).join(" ") : "none";
  $("#chipsBanner").innerHTML = `<b>Chips available now:</b> ${avail} · current window ends GW${c.window_end}` +
    (c.future_sets.length ? ` · second set (${[...new Set(c.future_sets.map(f => f.chip))].join(", ")}) unlocks GW${c.future_sets[0].start}` : "") +
    (c.has_league ? "" : ` <span class="muted" style="color:#d9c6dc">· load a mini-league to weigh rivals' chips</span>`);
  renderStrategy(c.strategy);
  if (typeof renderProvenChips === "function") renderProvenChips();
  const order = { WC: 0, FH: 1, BB: 2, TC: 3 };
  $("#chipCards").innerHTML = [...c.recommendations].sort((a, b) => (b.available - a.available) || order[a.chip] - order[b.chip]).map(r => `
    <div class="sc chipcard ${r.available ? "best" : "unavailable"}">
      <span class="badge tag ${r.available ? "v-HOLD" : "v-BENCH"}">${r.available ? "AVAILABLE" : "USED"}</span>
      <h4>${esc(r.name)}</h4>
      <div class="gain">GW${r.best_gw} <small>+${f1(r.gain)} xP${c.has_league ? ` · edge ${f1(r.edge)}` : ""}</small></div>
      <p style="margin:6px 0">${esc(r.advice)}</p>
      <div class="muted">Next best: ${r.alternatives.map(a => `GW${a.gw} (+${f1(a.gain)})`).join(", ")}</div>
      ${r.rivals_holding != null ? `<div class="muted">${r.rivals_holding}% of rivals still hold this chip</div>` : ""}
    </div>`).join("");

  const maxOf = k => Math.max(...c.weeks.map(w => w[k].value), 0.01);
  const best = Object.fromEntries(c.recommendations.map(r => [r.chip.toLowerCase(), r.best_gw]));
  const cell = (w, k) => {
    const v = w[k].value, a = Math.max(0, v) / maxOf(k);
    const bg = `rgba(0, 255, 133, ${0.12 + a * 0.75})`;
    return `<td class="heat ${best[k] === w.gw ? "best" : ""}" style="background:${bg}" title="${c.has_league ? "edge " + f1(w[k].edge) : ""}">+${f1(v)}</td>`;
  };
  // the chip set depends on the game (FPL: WC/FH/BB/TC; UCL: Wildcard/Limitless)
  const keys = c.chip_keys || [["wc", "Wildcard"], ["fh", "Free Hit"], ["bb", "Bench Boost"], ["tc", "Triple Captain"]];
  const U = state.comp === "ucl" ? "MD" : "GW";
  const hasTc = keys.some(k => k[0] === "tc");
  $("#chipGrid").innerHTML = `<thead><tr><th>${U}</th>${state.comp === "ucl" ? "" : '<th class="num">Doubles</th><th class="num">Blanks</th>'}${keys.map(k => `<th>${k[1]}</th>`).join("")}${hasTc ? "<th>TC pick</th>" : ""}</tr></thead><tbody>` +
    c.weeks.map(w => `<tr><td><b>${U}${w.gw}</b></td>${state.comp === "ucl" ? "" : `<td class="num">${w.dgw_teams || "–"}</td><td class="num">${w.bgw_teams || "–"}</td>`}
      ${keys.map(k => cell(w, k[0])).join("")}
      ${hasTc ? `<td>${esc(nm(w.tc.player))}${w.tc.eo != null ? ` <span class="muted">${f1(w.tc.eo)}% EO</span>` : ""}</td>` : ""}</tr>`).join("") + "</tbody>";
  $("#chipsNote").textContent = "xP gained by playing the chip that week · outlined = recommended · later weeks lean on fixture strength, re-check weekly";

  const oneWeek = keys.some(k => k[0] === "fh") ? "fh" : "lim";  // Free Hit (FPL) or Limitless (UCL)
  const fhWeek = c.weeks.find(w => w.gw === best[oneWeek]);
  if (fhWeek && fhWeek[oneWeek].xi.length) {
    $("#fhTitle").textContent = `${oneWeek === "fh" ? "Free Hit" : "Limitless"} squad · ${U}${fhWeek.gw}`;
    const mine = new Set((state.team?.squad || []).map(p => p.id));
    $("#fhPitch").innerHTML = pitch(fhWeek[oneWeek].xi.map(i => state.byId[i]), fhWeek[oneWeek].bench.map(i => state.byId[i]), {
      captain: fhWeek[oneWeek].captain, xpFor: p => `${f1(fhWeek[oneWeek].xp[p.id])} xP ${U}${fhWeek.gw}`,
      verdictFor: p => (mine.has(p.id) ? null : "IN"),
    });
  }
  const wcWeek = c.weeks.find(w => w.gw === best.wc);
  if (wcWeek) {
    $("#wcTitle").textContent = `Wildcard moves · ${U}${wcWeek.gw} (+${f1(wcWeek.wc.gain ?? wcWeek.wc.value)} over ${wcWeek.wc.span} ${U}s)`;
    const outs = wcWeek.wc.out.map(i => state.byId[i]).sort((a, b) => a.pos_id - b.pos_id);
    const ins = wcWeek.wc.in.map(i => state.byId[i]).sort((a, b) => a.pos_id - b.pos_id);
    $("#wcMoves").innerHTML = `<div class="moves">${outs.map((o, i) => `<div><span class="neg">${esc(o.name)} <span class="muted">${o.team_short}</span></span><span>→</span>
      <span class="posv" style="text-align:right">${esc(ins[i]?.name ?? "")} <span class="muted">${ins[i]?.team_short ?? ""} · ${cur()}${ins[i]?.price.toFixed(1) ?? ""}</span></span></div>`).join("")}</div>`;
  }
}
/* joint chip strategy: every chip placed together, valued against the squad you'd own that week */
const CHIP_NAME = { WC: "Wildcard", FH: "Free Hit", BB: "Bench Boost", TC: "Triple Captain" };
function renderStrategy(S) {
  const card = $("#stratCard");
  if (!S || !S.plans?.length) { card.hidden = true; return; }
  card.hidden = false;
  const nm = id => esc(state.byId[id]?.name ?? `#${id}`);
  const iso = Object.entries(S.isolated_best_gw || {});
  const moved = iso.filter(([k, gw]) => S.plans[0].chips[k] !== gw);
  $("#stratNote").textContent = `Total expected points over GW${S.weeks[0]}–${S.weeks[S.weeks.length - 1]}, transfers and hits simulated week by week`;
  $("#stratBody").innerHTML = S.plans.map((p, pi) => `
    <div class="strat ${pi === 0 ? "best" : ""}">
      <div class="strat-h"><b>${pi === 0 ? "Recommended" : "Alternative " + pi}</b>
        <span class="gain-sm">+${f1(p.gain_vs_no_chips)} xP vs playing no chips</span>
        <span class="muted">${f1(p.total)} total xP</span></div>
      <div class="strat-sum">${esc(p.summary)}</div>
      <div class="scroll"><table class="tbl strat-tl"><thead><tr><th>GW</th><th>Chip</th><th class="num">Team xP</th><th>Moves</th></tr></thead><tbody>
        ${p.timeline.map(r => `<tr class="${r.chip ? "chiprow" : ""}"><td><b>GW${r.gw}</b></td>
          <td>${r.chip ? `<span class="badge v-HOLD">${CHIP_NAME[r.chip]}</span>${r.chip_gain != null ? ` +${f1(r.chip_gain)}` : ""}${r.chip === "TC" ? ` · ${nm(r.chip_player)}${r.tc_buy ? " <span class='muted'>(buy)</span>" : ""}` : ""}` : ""}</td>
          <td class="num">${f1(r.xp)}</td>
          <td>${r.moves.length ? r.moves.map(m => `${nm(m.out)} → ${nm(m.in)}`).join(", ") + (r.hits ? ` <span class="neg">(−${r.hits * 4})</span>` : "") : '<span class="muted">—</span>'}</td></tr>`).join("")}
      </tbody></table></div>
    </div>`).join("") +
    (moved.length ? `<p class="muted" style="margin-top:8px">Planned together, ${moved.map(([k, gw]) => `${CHIP_NAME[k]} moves from GW${gw} to GW${S.plans[0].chips[k]}`).join("; ")} compared with judging each chip alone. Triple Captain can target a player you'd buy for it (costed as a −${S.tc_buy_cost} hit).</p>` : "") +
    `<p class="muted">Later gameweeks rest on fixture strength and change as news arrives; re-run weekly. Moves listed are the optimiser's normal transfers in a simulated season, not an instruction.</p>`;
}
$("#planChips").addEventListener("click", loadChips);
$$('.tabs button[data-tab="chips"]').forEach(b => b.addEventListener("click", () => {
  if (!state.chips && (state.comp === "ucl" ? state.team : $("#teamId").value.trim())) loadChips();
}));

/* ---------------- data freshness ("last refreshed") */
function ago(ts, now) {
  if (!ts) return "not yet";
  const m = Math.round((now - ts) / 60);
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} days ago`;
}
async function showFreshness() {
  try {
    const j = await api("/api/status");
    const s = j.sources, now = j.now;
    const clock = ts => ts ? new Date(ts * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "–";
    const stats = Math.min(...["Player histories", "Understat xG", "FotMob match logs"].map(k => s[k] || Infinity));
    $("#lastRefresh").innerHTML = `Prices &amp; news: <b>${ago(s["FPL prices & news"], now)}</b> · stats: <b>${ago(isFinite(stats) ? stats : null, now)}</b>`;
    $("#lastRefresh").title = Object.entries(s).map(([k, v]) => `${k}: ${clock(v)} (${ago(v, now)})`).join("\n") +
      "\n\nEach source re-downloads by itself once stale (prices 30 min, stats 6–12 h). Refresh data forces it now.";
  } catch (e) { /* non-critical */ }
}

/* ---------------- main */
async function run() {
  saveConfig();
  if (typeof insightData !== "undefined") insightData = null;
  if (typeof newsData !== "undefined") { newsData = null; bestData = null; }
  status(state.comp === "ucl" ? "Crunching UCL projections (first run downloads 36 squads and ~1,000 player logs, a few minutes)…"
    : "Crunching projections (first run downloads every player's history, ~30s)…", "load");
  try {
    await loadPlayers();
    await loadFixtures();
    if (state.comp === "ucl") {
      status("Optimising your UCL squad…", "load");
      await loadTeam();
      // UCL mini-leagues come from your connected UEFA account (never the FPL league id)
      const sel = $("#leagueSel");
      if (state.team && sel.options.length > 1) {
        if (!sel.value) sel.value = sel.options[1].value;
        await loadLeague();
      }
    } else if ($("#teamId").value.trim()) {
      status("Optimising your transfers…", "load");
      await loadTeam();
      const lid = $("#leagueId").value.trim() || $("#leagueSel").value;
      if (lid) await loadLeague();
    }
    status();
    showFreshness();
    if (state.comp === "fpl" && typeof fetchProven === "function" && !provenData) fetchProven();
    // reopen the tab this user was last on
    if (UI.state.tab && !run.restored) {
      run.restored = true;
      $(`.tabs button[data-tab="${UI.state.tab}"]`)?.click();
    }
    if (state.comp === "ucl" && UI.state["view:fixtures"] === "pred") showSubView("fixtures", "pred");
    if (state.comp === "fpl" && !run.subRestored) {
      run.subRestored = true;
      if (UI.state["view:players"] === "similar") showSubView("players", "similar");
      if (UI.state["view:league"] === "recap" && state.league) showSubView("league", "recap");
      if (["pred", "cups"].includes(UI.state["view:fixtures"])) showSubView("fixtures", UI.state["view:fixtures"]);
    }
    if (!$("#tab-insights").hidden && typeof loadInsights === "function") loadInsights();
  } catch (e) { status(e.message, "error"); }
}
$("#controls").addEventListener("submit", e => { e.preventDefault(); run(); });
$("#refresh").addEventListener("click", async () => {
  status("Re-downloading prices, news, stats and match logs (about a minute; historical data is kept)…", "load");
  await fetch("/api/refresh", { method: "POST" });
  state.chips = null;
  if (typeof mgrData !== "undefined") mgrData = null;
  if (typeof insightData !== "undefined") insightData = null;
  if (typeof eliteData !== "undefined") { eliteData = null; newsData = null; bestData = null; liveData = null; }
  if (typeof PL !== "undefined") PL.loaded = false;
  run();
});

async function showUser() {
  try {
    const me = await api("/api/auth/me");
    $("#userBox").innerHTML = `Signed in as <b>${esc(me.username || me.email)}</b> <button id="signOut" type="button">Sign out</button>`;
    $("#usersTab").hidden = !me.admin;
    $("#signOut").addEventListener("click", async () => { await fetch("/api/auth/logout", { method: "POST" }); location.href = "/login"; });
  } catch (e) { /* redirected to /login */ }
}
showUser();
loadConfig().then(() => (state.comp === "f1" ? f1Load() : state.comp === "cricket" ? ckLoad() : state.comp === "intl" ? inLoad() : run()));
