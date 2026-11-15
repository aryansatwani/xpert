/* XPERT · Cricket: live scorecards with automatic predictions, match centre, tournaments & series, what-if,
   track record. Server polls ESPN every minute; this page refreshes itself every 30 seconds on live views. */
const CK = { matches: null, match: null, sel: null, tour: null, rec: null, teams: {}, timer: null, chart: null };
const ckPct = x => (x == null ? "–" : Math.round(x * 100) + "%");
const ckFmt = f => (f === "T20" ? "T20" : f || "");
const ckLogo = (url, cls = "ck-logo") => (url ? `<img class="${cls}" src="${esc(url)}" alt="" loading="lazy" onerror="this.remove()">` : "");

function ckStatus(msg, kind) {
  const el = $("#ckStatus");
  if (!msg) { el.hidden = true; return; }
  el.hidden = false;
  el.className = "status" + (kind === "error" ? " error" : "");
  el.innerHTML = (kind === "load" ? '<span class="spin"></span>' : "") + esc(msg);
}
async function ckApi(path, opts) {
  const r = await fetch(path, opts);
  if (r.status === 401) { location.href = "/login"; throw new Error("Please sign in."); }
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

/* ------------------------------------------------------------------ loading + tabs */
async function ckLoad() {
  const tab = UI.state.cktab || "live";
  if (UI.state.ckSel) CK.sel = UI.state.ckSel;
  $(`#ckTabs button[data-cktab="${tab}"]`)?.click();
  ckTick();
}
$$("#ckTabs button").forEach(b => b.addEventListener("click", () => {
  $$("#ckTabs button").forEach(x => x.classList.toggle("active", x === b));
  $$(".cktab").forEach(s => (s.hidden = s.id !== "ck-" + b.dataset.cktab));
  uiSave("cktab", b.dataset.cktab);
  ckShow(b.dataset.cktab);
}));
function ckShow(tab, quiet) {
  if (tab === "live") return ckLoadMatches(quiet);
  if (tab === "match") return ckLoadMatch(quiet);
  if (tab === "tournaments") return ckLoadTournaments();
  if (tab === "whatif") return ckWhatIf();
  if (tab === "record") return ckLoadRecord();
}
function ckTick() {   // auto-refresh live views while the cricket section is open
  clearInterval(CK.timer);
  CK.timer = setInterval(() => {
    if (state.comp !== "cricket" || document.hidden) return;
    const tab = $("#ckTabs button.active")?.dataset.cktab;
    if (tab === "live") ckLoadMatches(true);
    if (tab === "match" && CK.match?.card?.state !== "post") ckLoadMatch(true);
  }, 30000);
}

/* ------------------------------------------------------------------ probabilities in display order */
function ckProbs(m) {
  // returns [{name, p}] for the two listed teams (+ draw) from the latest in-play or pre-match prediction
  const names = m.teams.map(t => t.name);
  const pr = m.prediction, pm = m.pre_match?.pre_match ? m.pre_match : null;
  const src = pr && pr.team1_win != null ? { t1: pr.team1, p1: pr.team1_win, d: pr.draw || 0, kind: "live" }
    : pm ? { t1: pm.team1, p1: pm.pre_match.team1, d: pm.pre_match.draw || 0, kind: "pre-match" } : null;
  if (!src) return null;
  const firstIsT1 = ckSame(names[0], src.t1);
  const pA = firstIsT1 ? src.p1 : Math.max(0, 1 - src.p1 - src.d);
  return { a: pA, b: Math.max(0, 1 - pA - src.d), d: src.d, kind: src.kind };
}
function ckSame(a, b) { a = (a || "").toLowerCase(); b = (b || "").toLowerCase(); return a === b || a.includes(b) || b.includes(a); }
function ckBar(p, names) {
  const w = x => Math.max(0, Math.round(x * 100));
  return `<div class="ck-bar"><span class="t1" style="width:${w(p.a)}%">${w(p.a) >= 14 ? esc(names[0]) + " " + w(p.a) + "%" : ""}</span>
    ${p.d > 0.005 ? `<span class="dr" style="width:${w(p.d)}%">${w(p.d) >= 10 ? "Draw " + w(p.d) + "%" : ""}</span>` : ""}
    <span class="t2" style="width:${w(p.b)}%">${w(p.b) >= 14 ? esc(names[1]) + " " + w(p.b) + "%" : ""}</span></div>`;
}

/* ------------------------------------------------------------------ live & upcoming */
async function ckLoadMatches(quiet) {
  if (!quiet) ckStatus("Fetching live scores and predictions…", "load");
  try { CK.matches = await ckApi("/api/cricket/matches"); ckStatus(); ckRenderMatches(); }
  catch (e) { ckStatus(e.message, "error"); }
}
function ckCard(m) {
  const p = ckProbs(m);
  const short = m.teams.map(t => t.abbr || t.name);
  const when = m.date ? new Date(m.date).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
  const proj = m.prediction?.projected;
  return `<div class="ck-card" data-ck="${esc(m.league_id)}|${esc(m.event_id)}">
    <div class="ck-h"><span><b>${esc(m.league_short || "")}</b> ${esc(m.description || "")} · ${esc(ckFmt(m.fmt))}</span>
      <span>${m.state === "in" ? '<span class="ck-live">LIVE</span>' : m.state === "pre" ? esc(when) : "Result"}</span></div>
    <div class="ck-body">
      ${m.teams.map(t => `<div class="ck-team ${m.state === "post" && t.winner ? "won" : ""}">
        ${t.logo ? `<img src="${esc(t.logo)}" alt="" loading="lazy">` : "<span></span>"}<span>${esc(t.name)}</span><span class="ck-sc">${esc(t.score || "")}</span></div>`).join("")}
      <div class="ck-sum">${esc(m.summary || m.status || "")}</div>
      ${p ? ckBar(p, short) : '<div class="muted">Prediction appears once the model has run</div>'}
      <div class="ck-meta"><span>${p ? (p.kind === "live" ? "XPERT live win chance" : "XPERT pre-match") : ""}</span>
        <span>${proj ? `Projected ${proj.median} (${proj.low}–${proj.high})` : m.prediction?.required_rate ? `Req. rate ${m.prediction.required_rate}` : ""}</span></div>
    </div></div>`;
}
function ckRenderMatches() {
  const M = CK.matches; if (!M) return;
  const group = st => M.matches.filter(m => m.state === st);
  const sec = (title, list, note) => list.length ? `<h3 style="margin:16px 0 8px">${title} <span class="muted">${note || ""}</span></h3><div class="ck-grid">${list.map(ckCard).join("")}</div>` : "";
  const st = M.status || {};
  $("#ck-live").innerHTML =
    `<div class="banner"><b>Live cricket, predicted automatically.</b> Men's Tests, ODIs and T20Is plus the main T20 leagues. Every over is saved with a fresh prediction; finished matches update team ratings straight away and feed the next retrain.
      <div class="muted" style="color:#c8d0ea;margin-top:4px">${st.last_poll ? "Last update " + new Date(st.last_poll * 1000).toLocaleTimeString() : "Waiting for the first update"}${st.model_ready ? "" : " · model still training on the server"}${st.error ? " · " + esc(st.error) : ""} · refreshes every 30s</div></div>` +
    (M.matches.length ? sec("Live now", group("in")) + sec("Upcoming", group("pre")) + sec("Recent results", group("post"))
      : `<div class="empty"><h2>No matches in scope right now</h2><p>Nothing from men's internationals or the main T20 leagues is on ESPN's current schedule.</p></div>`);
}
document.addEventListener("click", e => {
  const c = e.target.closest(".ck-card[data-ck]");
  if (!c) return;
  CK.sel = c.dataset.ck; uiSave("ckSel", CK.sel);
  $('#ckTabs button[data-cktab="match"]').click();
});

/* ------------------------------------------------------------------ match centre */
async function ckLoadMatch(quiet) {
  if (!CK.matches) { try { CK.matches = await ckApi("/api/cricket/matches"); } catch (e) { /* picker just stays empty */ } }
  if (!CK.sel && CK.matches?.matches?.length) CK.sel = `${CK.matches.matches[0].league_id}|${CK.matches.matches[0].event_id}`;
  if (!CK.sel) {
    $("#ck-match").innerHTML = `<div class="empty"><h2>Match centre</h2><p>Pick a match on <b>Live &amp; upcoming</b>.</p></div>`;
    return;
  }
  const [lid, eid] = CK.sel.split("|");
  if (!quiet) ckStatus("Loading the scorecard and prediction history…", "load");
  try { CK.match = await ckApi(`/api/cricket/match/${lid}/${eid}`); ckStatus(); ckRenderMatch(); }
  catch (e) { ckStatus(e.message, "error"); }
}
function ckPicker() {
  const ms = CK.matches?.matches || [];
  if (!ms.length) return "";
  const lab = { in: "Live", pre: "Upcoming", post: "Recent" };
  const groups = ["in", "pre", "post"].map(st => [st, ms.filter(m => m.state === st)]).filter(([, l]) => l.length);
  return `<div class="filters card"><label>Match <select id="ckPick">${groups.map(([st, l]) => `<optgroup label="${lab[st]}">${l.map(m =>
    `<option value="${esc(m.league_id)}|${esc(m.event_id)}" ${CK.sel === `${m.league_id}|${m.event_id}` ? "selected" : ""}>${esc(m.league_short || "")} · ${esc(m.name)}${m.state === "pre" && m.date ? " · " + new Date(m.date).toLocaleDateString([], { day: "numeric", month: "short" }) : ""}</option>`).join("")}</optgroup>`).join("")}</select></label></div>`;
}
document.addEventListener("change", e => {
  if (e.target.id !== "ckPick") return;
  CK.sel = e.target.value; uiSave("ckSel", CK.sel); ckLoadMatch();
});
function ckRenderMatch() {
  const M = CK.match, card = M.card, now = M.now || {};
  const names = card.teams.map(t => t.name), keys = card.teams.map(t => t.key);
  let p = null;
  if (now.batting) {
    const t1p = now.batting === M.team1 ? now.batting_win : now.bowling_win;
    const a = ckSame(keys[0], M.team1) ? t1p : Math.max(0, 1 - t1p - (now.draw || 0));
    p = { a, b: Math.max(0, 1 - a - (now.draw || 0)), d: now.draw || 0 };
  } else if (now.pre_match) {
    const a = ckSame(keys[0], now.team1) ? now.pre_match.team1 : now.pre_match.team2;
    p = { a, b: Math.max(0, 1 - a - (now.pre_match.draw || 0)), d: now.pre_match.draw || 0 };
  }
  const logoOf = name => card.teams.find(t => t.key === name || t.name === name)?.logo;
  const inns = card.innings.map(i => `<div class="ck-team">${ckLogo(logoOf(i.team), "ck-hero-logo")}<span>${esc(i.team)} <span class="muted">${i.period > 2 ? "(2nd inns)" : ""}</span></span>
    <span class="ck-sc">${i.runs}/${i.wickets} <small style="font-size:13px;color:#c8d0ea">(${esc(i.overs)} ov)</small></span></div>`).join("");
  const proj = now.projected;
  const facts = [];
  if (now.elo) facts.push(`Team ratings: ${Object.entries(now.elo).map(([k, v]) => `${esc(k)} ${v}`).join(" · ")}`);
  if (now.venue_par) facts.push(`Venue par score ${now.venue_par}`);
  if (now.xi?.xi_edge != null) facts.push(`XI form edge to ${esc(now.batting)}: ${now.xi.xi_edge >= 0 ? "+" : ""}${f2(now.xi.xi_edge)}`);
  $("#ck-match").innerHTML = ckPicker() + `
    <div class="ck-hero">
      <div class="muted">${esc(card.description || "")}</div>
      <h2>${card.teams.map(t => ckLogo(t.logo, "ck-hero-logo")).join("")} ${esc(names.join(" v "))}</h2>
      <div class="muted">${esc(card.venue || "")}${card.toss ? " · Toss: " + esc(card.toss) : ""}</div>
      <div style="margin:12px 0">${inns || '<div class="muted">Not started</div>'}</div>
      <div style="font-weight:700">${card.state === "in" ? '<span class="ck-live">LIVE</span> ' : ""}${esc(card.summary || card.status || "")}</div>
      ${p ? `<div style="margin-top:12px">${ckBar(p, names)}</div>` : ""}
      <div class="ck-proj">
        ${p ? `<div><small>${esc(names[0])} win</small><b>${ckPct(p.a)}</b></div>${p.d > 0.005 ? `<div><small>Draw</small><b>${ckPct(p.d)}</b></div>` : ""}<div><small>${esc(names[1])} win</small><b>${ckPct(p.b)}</b></div>` : ""}
        ${proj ? `<div><small>Projected total</small><b>${proj.median}</b> <span class="muted">80% range ${proj.low}–${proj.high}</span></div>` : ""}
        ${now.required_rate ? `<div><small>Required rate</small><b>${now.required_rate}</b></div>` : ""}
      </div>
      ${facts.length ? `<div class="muted" style="margin-top:10px">${facts.join(" · ")}</div>` : ""}
    </div>
    <div class="card"><div class="card-h"><h3>Win probability worm</h3><span class="muted">${M.history.length} saved predictions · ${esc(names[0])}'s chance, every change of over</span></div>
      ${M.history.length >= 2 ? `<canvas id="ckWorm" height="110"></canvas>` : `<p class="muted">The worm fills in as the match goes on (XPERT saves a prediction every over).</p>`}
      ${M.pre_match?.pre_match ? `<p class="muted">Before the start XPERT gave ${esc(M.pre_match.team1)} ${ckPct(M.pre_match.pre_match.team1)}${M.pre_match.pre_match.draw ? `, draw ${ckPct(M.pre_match.pre_match.draw)}` : ""}.</p>` : ""}
    </div>
    ${ckScorecards(card)}`;
  if (M.history.length >= 2 && typeof Chart !== "undefined") {
    if (CK.chart) CK.chart.destroy();
    const flip = !ckSame(keys[0], M.team1);
    const pts = M.history.map(h => (h.team1_win == null ? null : (flip ? 1 - h.team1_win - (h.draw || 0) : h.team1_win) * 100));
    CK.chart = new Chart($("#ckWorm"), {
      type: "line",
      data: { labels: M.history.map(h => `Inn ${h.innings} · ${h.overs}`), datasets: [{ label: `${names[0]} win %`, data: pts, borderColor: "#17307a",
        backgroundColor: "rgba(23,48,122,.12)", fill: true, tension: .25, pointRadius: 0 }] },
      options: { scales: { y: { min: 0, max: 100, ticks: { callback: v => v + "%" } }, x: { ticks: { maxTicksLimit: 12 } } },
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => `${names[0]} ${Math.round(c.parsed.y)}%` } } } },
    });
  }
}
function ckScorecards(card) {
  const cards = card.matchcards.filter(m => m.kind === "Batting" || m.kind === "Bowling");
  if (!cards.length) return "";
  const byInn = {};
  cards.forEach(m => (byInn[m.innings] = byInn[m.innings] || []).push(m));
  return Object.entries(byInn).map(([inn, ms]) => {
    const bat = ms.find(m => m.kind === "Batting"), bowl = ms.find(m => m.kind === "Bowling");
    return `<div class="card"><div class="card-h"><h3>${esc(bat?.team || "")} · innings ${inn}</h3><span class="muted">${esc(bat?.total || "")}${bat?.extras ? " · extras " + esc(bat.extras) : ""}</span></div>
      <div class="grid-2">
        ${bat ? `<div class="scroll"><table class="tbl"><thead><tr><th>Batter</th><th></th><th class="num">R</th><th class="num">B</th><th class="num">4s</th><th class="num">6s</th></tr></thead><tbody>
          ${bat.players.map(p => `<tr><td><b>${esc(p.playerName)}</b></td><td class="muted">${esc(p.dismissal || "")}</td><td class="num">${esc(p.runs ?? "")}</td><td class="num">${esc(p.ballsFaced ?? "")}</td><td class="num">${esc(p.fours ?? "")}</td><td class="num">${esc(p.sixes ?? "")}</td></tr>`).join("")}
        </tbody></table></div>` : ""}
        ${bowl ? `<div class="scroll"><table class="tbl"><thead><tr><th>Bowler</th><th class="num">O</th><th class="num">M</th><th class="num">R</th><th class="num">W</th><th class="num">Econ</th></tr></thead><tbody>
          ${bowl.players.map(p => `<tr><td><b>${esc(p.playerName)}</b></td><td class="num">${esc(p.overs ?? "")}</td><td class="num">${esc(p.maidens ?? "")}</td><td class="num">${esc(p.conceded ?? "")}</td><td class="num">${esc(p.wickets ?? "")}</td><td class="num">${esc(p.economyRate ?? "")}</td></tr>`).join("")}
        </tbody></table></div>` : ""}
      </div></div>`;
  }).join("");
}

/* ------------------------------------------------------------------ tournaments & series */
async function ckLoadTournaments() {
  if (!CK.tour) ckStatus("Simulating every ongoing tournament and series 5,000 times…", "load");
  try { CK.tour = await ckApi("/api/cricket/tournaments"); ckStatus(); ckRenderTournaments(); }
  catch (e) { ckStatus(e.message, "error"); }
}
function ckRenderTournaments() {
  const all = (CK.tour?.competitions || []).filter(c => !c.error);
  const off = all.filter(c => c.off_season);
  const comps = all.filter(c => !c.off_season);
  if (!comps.length) { $("#ck-tournaments").innerHTML = `<div class="empty"><h2>No tournaments in scope right now</h2></div>`; return; }
  const when = d => d ? new Date(d).toLocaleDateString([], { day: "numeric", month: "short" }) : "";
  const block = c => {
    let body = "";
    if (c.kind === "series") {
      const [a, b] = c.series.teams;
      body = `<div style="margin:6px 0;display:flex;align-items:center;gap:8px">${ckLogo(c.logos?.[a])}<div style="flex:1">${ckBar({ a: c.series[a] / 100, b: c.series[b] / 100, d: c.series.drawn / 100 }, [a, b])}</div>${ckLogo(c.logos?.[b])}</div>
        <div class="ck-meta"><span>${esc(a)} ${c.series[a]}% · ${c.series.drawn ? "drawn " + c.series.drawn + "% · " : ""}${esc(b)} ${c.series[b]}%</span>
        <span>Likeliest final score: ${c.series.likely_scores.map(s => `${s.score} (${s.p}%)`).join(", ")}</span></div>`;
    } else {
      const league = c.kind === "league";
      body = `<div class="scroll"><table class="tbl"><thead><tr><th>Team</th><th class="num">P</th><th class="num">W</th><th class="num">L</th><th class="num">Pts</th><th class="num">Exp. pts</th>
        ${league ? '<th class="num">Playoffs</th><th class="num">Final</th><th class="num">Title</th>' : '<th class="num">1st</th><th class="num">Top 2</th><th class="num">Top 4</th>'}</tr></thead><tbody>
        ${c.table.map(r => `<tr class="${c.insights ? "ck-row" : ""}" ${c.insights ? `title="Why? Click for the breakdown"` : ""}><td>${c.insights ? '<span class="ck-chev">▸</span>' : ""}${ckLogo(c.logos?.[r.team])}<b>${esc(r.team)}</b>${r.limited_history ? ' <span class="ck-warn" title="Little or no history in the data: rating starts neutral and builds from live results">· limited history</span>' : ""}</td>
          <td class="num">${r.p}</td><td class="num">${r.w}</td><td class="num">${r.l}</td><td class="num"><b>${r.pts}</b></td><td class="num">${r.exp_points}</td>
          ${league ? `<td class="num">${r.playoffs}%</td><td class="num">${r.final}%</td><td class="num"><b>${r.title}%</b></td>` : `<td class="num"><b>${r.first}%</b></td><td class="num">${r.top2}%</td><td class="num">${r.top4}%</td>`}</tr>
          ${c.insights?.[r.team] ? `<tr class="ck-ins" hidden><td colspan="9">${ckInsight(c.insights[r.team], c)}</td></tr>` : ""}`).join("")}
        </tbody></table></div>`;
    }
    const up = c.upcoming.length ? `<details style="margin-top:8px"><summary class="muted">Next fixtures (${c.remaining} left)</summary><table class="tbl"><tbody>
      ${c.upcoming.map(f => `<tr><td>${when(f.date)}</td><td>${esc(f.description || "")}</td><td><b>${esc(f.teams[0])}</b>${f.home === f.teams[0] ? ' <span class="ck-home" title="Home ground">H</span>' : ""} ${ckPct(f.p)}</td><td>${f.draw ? "draw " + ckPct(f.draw) : ""}</td><td><b>${esc(f.teams[1])}</b>${f.home === f.teams[1] ? ' <span class="ck-home" title="Home ground">H</span>' : ""} ${ckPct(Math.max(0, 1 - f.p - f.draw))}</td><td class="muted">${esc(f.venue || "")}</td>
        <td>${f.state === "in" ? '<span class="ck-live">LIVE</span>' : ""}</td></tr>`).join("")}</tbody></table></details>` : `<p class="muted">All fixtures played.</p>`;
    return `<div class="card"><div class="card-h"><h3>${ckLogo(c.league_logo)}${esc(c.name)}</h3><span class="muted">${c.played} played · ${c.remaining} to play · ${c.sims.toLocaleString()} simulations
      ${c.kind === "league" ? " · playoffs: top 4, IPL style" : ""}</span></div>${body}${up}</div>`;
  };
  $("#ck-tournaments").innerHTML = `<div class="banner"><b>Every competition in scope that's on now.</b> Remaining matches are played out 5,000 times with the pre-match model (team history, home advantage, and for T20 the player form of each side's latest XI); a match in progress uses its live win chance. Net run rate isn't available, so level points are split by team rating. <b>Click a team</b> to see why it's rated where it is.</div>` +
    comps.map(block).join("") +
    (off.length ? `<div class="card"><div class="card-h"><h3>Off-season</h3><span class="muted">simulated as soon as their fixtures are published</span></div>
      <table class="tbl"><tbody>${off.map(o => `<tr><td><b>${esc(o.name)}</b></td><td class="muted">${o.next_start && o.next_start >= new Date().toISOString().slice(0, 10) ? "next season starts " + esc(o.next_start) : "next season not scheduled yet"}</td></tr>`).join("")}</tbody></table></div>` : "");
}

$("#ck-tournaments").addEventListener("click", e => {
  const row = e.target.closest("tr.ck-row");
  if (!row) return;
  const ins = row.nextElementSibling;
  if (!ins?.classList.contains("ck-ins")) return;
  ins.hidden = !ins.hidden;
  row.classList.toggle("open", !ins.hidden);
});

/* a player's national side, plus his latest franchise in T20 (form counts both) */
function ckTeams(p, fmt) {
  const t = [p.national, fmt === "T20" ? p.club : null].filter(Boolean);
  return esc((t.length ? t : [p.team || ""]).join(" · "));
}

/* the "why" panel: shared by cricket and international football */
const insSgn = v => (v > 0 ? "+" : v < 0 ? "−" : "±") + Math.abs(v);
const insTone = v => (v >= 1 ? "pos" : v <= -1 ? "neg" : "");
function insBars(rows, total, unit = "pts") {
  const max = Math.max(8, ...rows.map(r => Math.abs(r[1])), Math.abs(total ?? 0));
  const bar = ([label, v, note]) => `<div class="ins-f"><span class="ins-l">${label}${note ? ` <i class="muted">${note}</i>` : ""}</span>
    <span class="ins-track"><span class="ins-mid"></span><span class="ins-v ${v >= 0 ? "pos" : "neg"}" style="${v >= 0 ? "left:50%" : "right:50%"};width:${(50 * Math.abs(v) / max).toFixed(1)}%"></span></span>
    <b class="${insTone(v)}">${insSgn(v)} ${unit}</b></div>`;
  return rows.map(bar).join("") + (total != null ? `<div class="ins-f ins-tot"><span class="ins-l">Overall</span><span></span><b class="${insTone(total)}">${insSgn(total)} ${unit}</b></div>` : "");
}

function ckInsight(x, c) {
  const pct = v => `<b class="${insTone(v)}">${insSgn(v)}%</b>`;
  const ppl = (arr, kind) => arr.map(p => `<span class="ins-chip" title="${kind} form ${p.rating}× the format average">${esc(p.name)} <b>${p.rating >= 1 ? "+" : "−"}${Math.abs(Math.round((p.rating - 1) * 100))}%</b></span>`).join("");
  const rec = (x.recent || []).map(r => `<span class="ins-res ${r.won === true ? "w" : r.won === false ? "l" : "n"}" title="${esc(r.date)} vs ${esc(r.opp)}">${r.won === true ? "W" : r.won === false ? "L" : "–"}</span>`).join("");
  return `<div class="ins">
    <p class="ins-sum">${esc(x.summary)}</p>
    <div class="ins-grid">
      <div><h4>Edge over the average side here <span class="muted">(win chance, one game)</span></h4>
        ${insBars([["Team rating", x.edge_pp.rating, `rank ${x.rating_rank} of ${x.field}`],
                   ["Player form", x.edge_pp.form, x.form_used ? "" : "not used for " + c.fmt + " (didn't help backtests)"],
                   ["Home / away", x.edge_pp.home, !x.home_used ? "not used for " + c.fmt + " (didn't help backtests)"
                     : x.remaining ? `${x.home} home · ${x.away} away · ${x.neutral} neutral; each home game ${insSgn(x.home_game_pp)} pts, each away game ${insSgn(-x.home_game_pp)}, so they net out to this over the run-in` : "no games left"]],
                  x.edge_total_pp)}
      </div>
      <div><h4>Squad</h4>
        ${x.has_xi ? `<div class="ins-kv"><span>Batting vs field</span>${pct(x.batting_vs_field)}</div><div class="ins-kv"><span>Bowling vs field</span>${pct(x.bowling_vs_field)}</div>
        <div class="ins-ppl"><span class="muted">In-form batters</span>${ppl(x.key_batters, "Batting")}</div>
        <div class="ins-ppl"><span class="muted">In-form bowlers</span>${ppl(x.key_bowlers, "Bowling")}</div>
        <p class="muted" style="margin-top:4px">From the latest XI they fielded in ${esc(c.fmt === "T20" ? "T20s" : c.fmt + "s")}; % = recency-weighted form vs the format average.</p>`
        : `<p class="muted">No XI in the data yet, so the squad counts as average.</p>`}
      </div>
      <div><h4>Run-in</h4>
        <div class="ins-kv"><span>Games left</span><b>${x.remaining}</b></div>
        ${x.schedule_vs_field != null ? `<div class="ins-kv"><span>Opponents' rating vs field</span><b class="${insTone(-x.schedule_vs_field / 10)}">${insSgn(x.schedule_vs_field)}</b></div>` : ""}
        ${x.exp_win_rate != null ? `<div class="ins-kv"><span>Expected win rate</span><b>${Math.round(x.exp_win_rate * 100)}%</b></div>` : ""}
        <div class="ins-kv"><span>Team rating</span><b>${x.rating} <span class="muted">(${insSgn(x.rating_vs_field)} vs field)</span></b></div>
        <div class="ins-ppl"><span class="muted">Last ${(x.recent || []).length} ${esc(c.fmt)}s, newest first</span>${rec || '<span class="muted">none in the data</span>'}</div>
      </div>
    </div></div>`;
}

/* ------------------------------------------------------------------ what-if (the original Streamlit tool, upgraded) */
async function ckWhatIf() {
  const fmt = $("#wiFmt")?.value || "T20";
  if (!CK.teams[fmt]) {
    try { CK.teams[fmt] = await ckApi(`/api/cricket/teams?fmt=${fmt}`); } catch (e) { ckStatus(e.message, "error"); return; }
  }
  if (!$("#wiForm")) {
    $("#ck-whatif").innerHTML = `
      <div class="banner"><b>What-if:</b> any score, any teams. Leave overs at 0 for a pre-match prediction.</div>
      <div class="card"><form id="wiForm" class="ck-form" onsubmit="return false">
        <label>Format<select id="wiFmt"><option>T20</option><option>ODI</option><option>Test</option></select></label>
        <label>Batting team<input id="wiBat" list="wiTeams" placeholder="e.g. India"></label>
        <label>Bowling team<input id="wiBowl" list="wiTeams" placeholder="e.g. Australia"></label>
        <label>Venue<input id="wiVenue" list="wiVenues" placeholder="optional"></label>
        <label>Innings<select id="wiInn"><option value="1">1st</option><option value="2">2nd</option><option value="3">3rd (Test)</option><option value="4">4th (Test)</option></select></label>
        <label>Runs<input id="wiRuns" type="number" min="0" value="0"></label>
        <label>Wickets down<input id="wiWk" type="number" min="0" max="10" value="0"></label>
        <label>Overs (e.g. 12.3)<input id="wiOv" type="number" min="0" step="0.1" value="0"></label>
        <label class="wi-lo">Target (2nd innings)<input id="wiTgt" type="number" min="0"></label>
        <label class="wi-test">Lead (+) / deficit (−)<input id="wiLead" type="number" value="0"></label>
        <label class="wi-test">Overs bowled in the match<input id="wiMatchOv" type="number" min="0" step="0.1"></label>
        <button class="btn btn-primary" id="wiGo" type="button">Predict</button>
        <datalist id="wiTeams"></datalist><datalist id="wiVenues"></datalist>
      </form><div id="wiOut" style="margin-top:14px"></div></div>`;
    $("#wiFmt").addEventListener("change", () => { ckWiFields(); ckWhatIf(); });
    $("#wiGo").addEventListener("click", ckWiRun);
  }
  const T = CK.teams[fmt];
  $("#wiTeams").innerHTML = T.teams.map(t => `<option value="${esc(t)}">`).join("");
  $("#wiVenues").innerHTML = T.venues.map(v => `<option value="${esc(v)}">`).join("");
  ckWiFields();
}
function ckWiFields() {
  const test = $("#wiFmt").value === "Test";
  $$(".wi-test").forEach(e => (e.hidden = !test));
  $$(".wi-lo").forEach(e => (e.hidden = test));
}
async function ckWiRun() {
  const body = { fmt: $("#wiFmt").value, batting: $("#wiBat").value.trim(), bowling: $("#wiBowl").value.trim(), venue: $("#wiVenue").value.trim(),
    innings: $("#wiInn").value, runs: $("#wiRuns").value, wickets: $("#wiWk").value, overs: $("#wiOv").value, target: $("#wiTgt").value,
    lead: $("#wiLead").value, match_overs: $("#wiMatchOv").value };
  try {
    const j = await ckApi("/api/cricket/whatif", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (j.pre_match) {
      const p = j.pre_match;
      $("#wiOut").innerHTML = `<h3>Pre-match</h3>${ckBar({ a: p.team1, b: p.team2, d: p.draw }, [body.batting, body.bowling])}`;
    } else {
      const r = j.in_play;
      $("#wiOut").innerHTML = `<h3>${esc(r.batting)} batting</h3>${ckBar({ a: r.batting_win, b: r.bowling_win, d: r.draw || 0 }, [r.batting, r.bowling])}
        <div class="ck-meta" style="font-size:13px;margin-top:8px">
          ${r.projected ? `<span>Projected total <b>${r.projected.median}</b> (80% range ${r.projected.low}–${r.projected.high})</span>` : ""}
          ${r.required_rate ? `<span>Required rate <b>${r.required_rate}</b></span>` : ""}
          ${r.venue_par ? `<span>Venue par ${r.venue_par}</span>` : ""}
          <span>Ratings: ${Object.entries(r.elo).map(([k, v]) => `${esc(k)} ${v}`).join(" · ")}</span></div>`;
    }
  } catch (e) { $("#wiOut").innerHTML = `<p class="neg">${esc(e.message)}</p>`; }
}

/* ------------------------------------------------------------------ track record */
async function ckLoadRecord() {
  ckStatus("Loading the track record…", "load");
  try { CK.rec = await ckApi("/api/cricket/record"); ckStatus(); ckRenderRecord(); }
  catch (e) { ckStatus(e.message, "error"); }
}
function ckRenderRecord() {
  const R = CK.rec, B = R.backtest || {}, M = B.metrics || {};
  const live = R.live || { table: [] };
  const fmtRow = f => {
    const m = M[f]; if (!m) return "";
    const w = m.win || m.outcome || {};
    return `<tr><td><b>${f === "T20" ? "T20 (T20I + leagues)" : f}</b></td><td>${esc(m.chosen || "")}</td><td class="num">${w.n?.toLocaleString() ?? "–"}</td>
      <td class="num">${ckPct(w.accuracy)}</td><td class="num">${f2(w.logloss)}</td><td class="num">${w.brier != null ? f2(w.brier) : "–"}</td>
      <td class="num">${m.total ? "±" + m.total.mae + " runs" : "–"}</td><td class="num">${m.total ? ckPct(m.total.range_coverage) : "–"}</td></tr>`;
  };
  const calib = f => (M[f]?.win?.calibration || []).map(c => `<tr><td>${c.bin}</td><td class="num">${ckPct(c.predicted)}</td><td class="num">${ckPct(c.actual)}</td><td class="num">${c.n.toLocaleString()}</td></tr>`).join("");
  const stage = f => Object.entries(M[f]?.win?.by_stage || {}).map(([k, v]) => `<span class="ck-pill blue">${esc(k)}: ${ckPct(v.accuracy)}</span>`).join(" ");
  const teams = R.teams || {}, players = R.players || {};
  $("#ck-record").innerHTML = `
    <div class="card"><div class="card-h"><h3>Live predictions so far</h3><span class="muted">every saved prediction on settled matches · ${live.matches} matches</span></div>
      ${live.table.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>Format</th><th>Stage</th><th class="num">Predictions</th><th class="num">Result called</th><th class="num">Log-loss</th><th class="num">Brier</th></tr></thead><tbody>
        ${live.table.map(r => `<tr><td>${esc(r.fmt)}</td><td>${esc(r.stage)}</td><td class="num">${r.n}</td><td class="num">${ckPct(r.accuracy)}</td><td class="num">${f2(r.logloss)}</td><td class="num">${f2(r.brier)}</td></tr>`).join("")}
      </tbody></table></div>` : `<p class="muted">Starts filling in as live matches finish: XPERT scores every prediction it made on them.</p>`}
    </div>
    <div class="card"><div class="card-h"><h3>Honest backtest</h3><span class="muted">trained on matches before ${esc(B.test_from || "")}, scored on everything since · ${(B.matches || 0).toLocaleString()} matches in the history · retrains weekly</span></div>
      <div class="scroll"><table class="tbl"><thead><tr><th>Format</th><th>Signals used (picked by the test)</th><th class="num">States</th><th class="num">Result called</th><th class="num">Log-loss</th><th class="num">Brier</th><th class="num">Projected total error</th><th class="num">Range coverage</th></tr></thead>
      <tbody>${["T20", "ODI", "Test"].map(fmtRow).join("")}</tbody></table></div>
      <p class="muted">Lower log-loss and Brier are better. "Range coverage" should be near 80%: the share of innings that ended inside the projected 80% range.</p>
      <p>${["T20", "ODI"].map(f => `<b>${f}</b> by stage: ${stage(f)}`).join("<br>")}</p>
      <p class="muted">Pre-match: ${Object.entries(M.prematch || {}).map(([f, v]) => `${f} ${ckPct(v.accuracy)} of ${v.n} (${esc(v.chosen)})`).join(" · ")}</p>
      <details><summary class="muted">Calibration (T20): when XPERT says X%, how often it happens</summary><table class="tbl"><thead><tr><th>Said</th><th class="num">Avg said</th><th class="num">Happened</th><th class="num">States</th></tr></thead><tbody>${calib("T20")}</tbody></table></details>
      <details><summary class="muted">Calibration (ODI)</summary><table class="tbl"><thead><tr><th>Said</th><th class="num">Avg said</th><th class="num">Happened</th><th class="num">States</th></tr></thead><tbody>${calib("ODI")}</tbody></table></details>
    </div>
    <div class="grid-2">${["T20I", "T20 leagues", "ODI", "Test"].map(f => `<div class="card"><div class="card-h"><h3>Team ratings · ${f}</h3><span class="muted">${f === "T20 leagues" ? "franchise sides, Elo from every result" : "full members, Elo from every result"}</span></div>
      <table class="tbl"><tbody>${(teams[f] || []).map((t, i) => `<tr><td>${i + 1}</td><td>${ckLogo(R.logos?.[t.team])}<b>${esc(t.team)}</b></td><td class="num">${Math.round(t.rating)}</td><td class="num muted">${t.matches} matches</td></tr>`).join("")}</tbody></table></div>`).join("")}</div>
    <div class="grid-2">${["T20", "ODI", "Test"].map(f => `<div class="card"><div class="card-h"><h3>In-form players · ${f}</h3><span class="muted">full members &amp; main leagues · 1.00 = format average</span></div>
      <div class="ck-pl"><table class="tbl"><thead><tr><th>Batting</th><th class="num">Form</th></tr></thead><tbody>${(players[f]?.bat || []).map(p => `<tr><td>${ckLogo(R.logos?.[p.national || p.team])}${esc(p.name)}<span class="muted ck-tm">${ckTeams(p, f)}</span></td><td class="num">${f2(p.bat)}</td></tr>`).join("")}</tbody></table>
      <table class="tbl"><thead><tr><th>Bowling</th><th class="num">Form</th></tr></thead><tbody>${(players[f]?.bowl || []).map(p => `<tr><td>${ckLogo(R.logos?.[p.national || p.team])}${esc(p.name)}<span class="muted ck-tm">${ckTeams(p, f)}</span></td><td class="num">${f2(p.bowl)}</td></tr>`).join("")}</tbody></table></div></div>`).join("")}</div>`;
}
