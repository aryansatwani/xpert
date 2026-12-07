/* XPERT · Intl Football: tournament and qualifier simulations, match predictor, power rankings, track record. */
const IN = { ov: null, rank: null, teams: null, rec: null, retry: null };
const inPct = x => (x == null ? "–" : `${Math.round(x)}%`);
const inP = x => (x == null ? "–" : `${Math.round(x * 100)}%`);
const inFlag = (url, cls = "in-flag") => (url ? `<img class="${cls}" src="${esc(url)}" alt="" loading="lazy" onerror="this.remove()">` : "");
const inMoney = v => (!v ? "–" : v >= 1e9 ? `€${(v / 1e9).toFixed(2)}bn` : `€${Math.round(v / 1e6)}m`);

function inStatus(msg, kind) {
  const el = $("#inStatus");
  if (!msg) { el.hidden = true; return; }
  el.hidden = false;
  el.className = "status" + (kind === "error" ? " error" : "");
  el.innerHTML = (kind === "load" ? '<span class="spin"></span>' : "") + esc(msg);
}
async function inApi(path) {
  const r = await fetch(path);
  if (r.status === 401) { location.href = "/login"; throw new Error("Please sign in."); }
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
/* the model builds in the background the first time: show a message and retry */
function inWaiting(j, again) {
  if (j.ready !== false) return false;
  inStatus(j.message || "Building the model…", "load");
  clearTimeout(IN.retry);
  IN.retry = setTimeout(again, 20000);
  return true;
}

function inLoad() {
  const tab = UI.state.intab || "tournaments";
  $(`#inTabs button[data-intab="${tab}"]`)?.click();
}
$$("#inTabs button").forEach(b => b.addEventListener("click", () => {
  $$("#inTabs button").forEach(x => x.classList.toggle("active", x === b));
  $$(".intab").forEach(s => (s.hidden = s.id !== "in-" + b.dataset.intab));
  uiSave("intab", b.dataset.intab);
  const t = b.dataset.intab;
  if (t === "tournaments" || t === "groups") inLoadOverview();
  if (t === "predict") inPredictor();
  if (t === "rankings") inLoadRankings();
  if (t === "record") inLoadRecord();
  if (t === "history") inLoadHistory();
}));

function inBar(p, names) {
  const w = x => Math.max(0, Math.round(x * 100));
  return `<div class="in-bar"><span class="h" style="width:${w(p.p_home)}%">${w(p.p_home) >= 15 ? (names ? esc(names[0]) + " " : "") + w(p.p_home) + "%" : ""}</span>
    <span class="d" style="width:${w(p.p_draw)}%">${w(p.p_draw) >= 12 ? "Draw " + w(p.p_draw) + "%" : ""}</span>
    <span class="a" style="width:${w(p.p_away)}%">${w(p.p_away) >= 15 ? (names ? esc(names[1]) + " " : "") + w(p.p_away) + "%" : ""}</span></div>`;
}
const inWhen = d => (d ? new Date(d).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "");
const inHeat = v => `background:rgba(232,180,34,${Math.min(0.85, 0.06 + (v || 0) / 110)})`;

/* ------------------------------------------------------------------ tournaments + groups */
async function inLoadOverview() {
  if (!IN.ov) inStatus("Simulating every upcoming international tournament 10,000 times…", "load");
  try {
    const j = await inApi("/api/intl/overview");
    if (inWaiting(j, inLoadOverview)) return;
    IN.ov = j; inStatus(); inRenderTournaments(); inRenderGroups();
  } catch (e) { inStatus(e.message, "error"); }
}
function inMatches(ms, limit = 60) {
  if (!ms.length) return "";
  return `<details ${ms.length <= 12 ? "open" : ""}><summary class="muted">Match predictions (${ms.length})</summary><div class="scroll"><table class="tbl"><thead><tr><th>Date</th><th>Match</th><th>XPERT</th><th>Likely score</th><th class="num">xG</th><th>Result</th></tr></thead><tbody>
    ${ms.slice(0, limit).map(m => { const p = m.prediction;
      return `<tr><td>${inWhen(m.date)}</td><td>${m.home_logo ? `<img class="in-flag" src="${esc(m.home_logo)}" alt="">` : ""}<b>${esc(m.home_display)}</b> v ${m.away_logo ? `<img class="in-flag" src="${esc(m.away_logo)}" alt="">` : ""}<b>${esc(m.away_display)}</b></td>
        <td>${inBar(p)}<span class="muted">${inP(p.p_home)} · ${inP(p.p_draw)} · ${inP(p.p_away)}</span></td><td><b>${esc(p.score)}</b></td><td class="num">${p.xg_home} – ${p.xg_away}</td>
        <td>${m.state === "post" ? `<b>${m.hs}-${m.as}</b>` : m.postponed ? '<span class="muted">postponed</span>' : ""}</td></tr>`; }).join("")}
    </tbody></table></div></details>`;
}
/* squads and form come from FotMob, which can be unavailable: say how old they are */
function inSquadNote() {
  const o = IN.ov || {};
  if (!o.squads) return "<b>Squad values and player form are unavailable right now, so these odds use match results only.</b>";
  const old = o.squads_to && (Date.now() - new Date(o.squads_to)) / 864e5 > 10;
  return `Squad values and player form to ${esc(o.squads_to || "–")}${old ? " (the source is unavailable, so later games and call-ups aren't included)" : ""}.`;
}
function inRenderTournaments() {
  const comps = (IN.ov?.competitions || []).filter(c => c.kind === "tournament");
  const head = `<div class="banner"><b>Upcoming international tournaments, simulated 10,000 times.</b> <b>Click a team</b> to see why it's rated where it is. Built on the SJC Consultancy model: a weighted Poisson regression of every international since 2018 (World Cup matches count most, friendlies least, recent games more), plus each squad's market value and its players' recent form for club and country. Results to ${esc(IN.ov?.data_to || "")}. ${inSquadNote()}</div>`;
  if (!comps.length) { $("#in-tournaments").innerHTML = head + `<div class="empty"><h2>No international tournament is scheduled on ESPN right now</h2><p>Qualifiers and leagues are under <b>Groups &amp; qualifiers</b>.</p></div>`; return; }
  $("#in-tournaments").innerHTML = head + comps.map(c => `
    <div class="card"><div class="card-h"><h3>${inFlag(c.logo, "in-logo")}${esc(c.name)}</h3><span class="muted">${esc(c.format_note)}${c.host ? " · hosts " + esc(c.host) + " (home advantage)" : ""} · ${c.sims.toLocaleString()} simulations</span></div>
      <h4 style="margin:4px 0">Title favourites</h4>
      <div class="in-fav">${c.favourites.map(f => `<div><span>${inFlag(c.flags?.[f.team])}${esc(f.team)}</span><b>${inPct(f.title)}</b></div>`).join("")}</div>
      <div class="in-grp wide">${Object.entries(c.groups).map(([g, rows]) => `<div><h4 style="margin:12px 0 6px">${esc(g)}</h4>
        <div class="scroll"><table class="tbl"><thead><tr><th>Team</th><th class="num">1st</th><th class="num">2nd</th><th class="num">Last 16</th><th class="num">QF</th><th class="num">SF</th><th class="num">Final</th><th class="num">Win</th></tr></thead><tbody>
        ${rows.map(r => `${inRowOpen(c, r)}<td>${inChev(c, r)}${inFlag(c.flags?.[r.team])}<b>${esc(r.team)}</b>${r.tbd ? ' <span class="muted">(playoff winner)</span>' : ""}</td>
          <td class="num in-heat" style="${inHeat(r.first)}">${inPct(r.first)}</td><td class="num">${inPct(r.second)}</td><td class="num">${inPct(r.ko)}</td>
          <td class="num">${inPct(r.qf)}</td><td class="num">${inPct(r.sf)}</td><td class="num">${inPct(r.final)}</td><td class="num in-heat" style="${inHeat(r.title * 3)}"><b>${inPct(r.title)}</b></td></tr>${inInsRow(c, r, 8)}`).join("")}
        </tbody></table></div></div>`).join("")}</div>
      ${c.bracket?.rounds?.length ? inBracket(c.bracket) : ""}
      ${inMatches(c.matches)}
      <p class="muted">Knockouts: extra time, then penalties using each team's historical shootout record (shrunk towards 50/50). Group ties: points, goal difference, goals scored.</p>
    </div>`).join("");
}
function inRenderGroups() {
  const comps = (IN.ov?.competitions || []).filter(c => c.kind === "groups");
  if (!comps.length) { $("#in-groups").innerHTML = `<div class="empty"><h2>No qualifiers or league phases running right now</h2></div>`; return; }
  $("#in-groups").innerHTML = `<div class="banner"><b>Qualifiers and league phases.</b> Points so far come from the official standings; the remaining group games are simulated 10,000 times. <b>Click a team</b> for the breakdown.</div>` +
    comps.map(c => `<div class="card"><div class="card-h"><h3>${inFlag(c.logo, "in-logo")}${esc(c.name)}</h3><span class="muted">${c.remaining} group games left · ${c.sims.toLocaleString()} simulations</span></div>
      <div class="in-grp">${Object.entries(c.groups).map(([g, rows]) => `<div><h4 style="margin:10px 0 6px">${esc(g)}</h4>
        <div class="scroll"><table class="tbl"><thead><tr><th>Team</th><th class="num">P</th><th class="num">Pts</th><th class="num">GD</th><th class="num">1st</th><th class="num">Top 2</th><th class="num">Last</th></tr></thead><tbody>
        ${rows.map(r => `${inRowOpen(c, r)}<td>${inChev(c, r)}${inFlag(c.flags?.[r.team])}<b>${esc(r.team)}</b></td><td class="num">${r.p}</td><td class="num"><b>${r.pts}</b></td><td class="num">${r.gd > 0 ? "+" : ""}${r.gd}</td>
          <td class="num in-heat" style="${inHeat(r.first)}">${inPct(r.first)}</td><td class="num">${inPct(r.top2)}</td><td class="num">${inPct(r.last)}</td></tr>${inInsRow(c, r, 7)}`).join("")}
        </tbody></table></div></div>`).join("")}</div>
      ${inMatches(c.matches, 40)}</div>`).join("");
}

/* ---- "why" panels (insBars / insSgn / insTone live in cricket.js) */
const inRowOpen = (c, r) => (c.insights?.[r.team] ? `<tr class="ck-row" title="Why? Click for the breakdown">` : "<tr>");
const inChev = (c, r) => (c.insights?.[r.team] ? '<span class="ck-chev">▸</span>' : "");
const inInsRow = (c, r, cols) => (c.insights?.[r.team] ? `<tr class="ck-ins" hidden><td colspan="${cols}">${inInsight(c.insights[r.team], c)}</td></tr>` : "");
["#in-tournaments", "#in-groups"].forEach(sel => $(sel)?.addEventListener("click", e => {
  const row = e.target.closest("tr.ck-row");
  const ins = row?.nextElementSibling;
  if (!ins?.classList.contains("ck-ins")) return;
  ins.hidden = !ins.hidden;
  row.classList.toggle("open", !ins.hidden);
}));
function inInsight(x, c) {
  const e = x.edge_pp;
  const z = v => (v > 0.3 ? "above" : v < -0.3 ? "below" : "about") + " average";
  const money = v => (v >= 1e9 ? "€" + (v / 1e9).toFixed(2) + "bn" : v >= 1e6 ? "€" + Math.round(v / 1e6) + "m" : v ? "€" + Math.round(v / 1e3) + "k" : "–");
  const rows = [["Scoring record", e.attack, "results model, attack"], ["Defensive record", e.defence, "results model, defence"],
    ["Squad market value", e.value, `${money(x.squad_value)} · ${z(x.value_z)}`], ["Players' club form", e.form, x.form ? `avg rating ${x.form} · ${z(x.form_z)}` : "no ratings found"]];
  if (c.host) rows.push([x.host ? "Home advantage" : "Distance to host", e.venue, x.host ? "hosts" : `closeness ${Math.round((x.near || 0) * 100)}%`]);
  const rec = (x.recent || []).map(r => `<span class="ins-res ${r.won === true ? "w" : r.won === false ? "l" : "n"}" title="${esc(r.date)} · ${esc(r.score)} vs ${esc(r.opp)} (${esc(r.tournament)})">${r.won === true ? "W" : r.won === false ? "L" : "D"}</span>`).join("");
  const P = x.path || {};
  const path = P.title != null ? `<div class="ins-kv"><span>Reach last 16 → QF → SF → final → win</span><b>${[P.ko, P.qf, P.sf, P.final, P.title].map(v => v == null ? "–" : Math.round(v) + "%").join(" → ")}</b></div>` : "";
  return `<div class="ins">
    <p class="ins-sum">${esc(x.summary)}</p>
    <div class="ins-grid">
      <div><h4>Edge over the average side here <span class="muted">(win chance, one game, neutral)</span></h4>${insBars(rows, x.edge_total_pp)}</div>
      <div><h4>In-form players</h4>
        ${x.in_form?.length ? x.in_form.map(p => `<div class="ins-kv"><span>${esc(p.name)} <i class="muted">${esc(p.club || "")}</i></span><b>${p.rating} <span class="muted">· ${p.matches} apps${p.goals ? " · " + p.goals + "G" : ""}${p.assists ? " " + p.assists + "A" : ""}</span></b></div>`).join("")
          : '<p class="muted">No FotMob ratings for this squad.</p>'}
        <p class="muted" style="margin-top:4px">FotMob match ratings over the last year, club and country.</p>
      </div>
      <div><h4>Draw &amp; record</h4>
        <div class="ins-kv"><span>Strength rank in ${esc(x.group)}</span><b>${x.group_rank} of ${x.group_size}</b></div>
        ${x.group_vs_field != null ? `<div class="ins-kv"><span>Group opponents vs field</span><b class="${insTone(-x.group_vs_field * 10)}">${x.group_vs_field > 0.15 ? "tougher" : x.group_vs_field < -0.15 ? "easier" : "about average"}</b></div>` : ""}
        ${path}
        <div class="ins-kv"><span>Penalty shootouts</span><b>${x.shootouts.won} won of ${x.shootouts.played}</b></div>
        <div class="ins-ppl"><span class="muted">Last ${(x.recent || []).length} internationals, newest first</span>${rec}</div>
      </div>
    </div></div>`;
}

/* ------------------------------------------------------------------ match predictor */
async function inPredictor() {
  if (!IN.teams) {
    try {
      const j = await inApi("/api/intl/teams");
      if (inWaiting(j, inPredictor)) return;
      IN.teams = j.teams; inStatus();
    } catch (e) { inStatus(e.message, "error"); return; }
  }
  if (!$("#inForm")) {
    $("#in-predict").innerHTML = `
      <div class="card"><form id="inForm" class="ck-form" onsubmit="return false">
        <label>Home / first team<input id="inHome" list="inTeams" placeholder="e.g. Japan"></label>
        <label>Away / second team<input id="inAway" list="inTeams" placeholder="e.g. South Korea"></label>
        <label>Venue<select id="inNeutral"><option value="1">Neutral</option><option value="0">At the first team's home</option></select></label>
        <label>Neutral venue country<input id="inVenue" list="inTeams" placeholder="optional, e.g. Saudi Arabia"></label>
        <button class="btn btn-primary" id="inGo" type="button">Predict</button>
        <datalist id="inTeams"></datalist></form></div><div id="inOut"></div>`;
    $("#inGo").addEventListener("click", inPredict);
  }
  $("#inTeams").innerHTML = IN.teams.map(t => `<option value="${esc(t)}">`).join("");
}
async function inPredict() {
  const h = $("#inHome").value.trim(), a = $("#inAway").value.trim();
  inStatus("Predicting…", "load");
  try {
    const j = await inApi(`/api/intl/predict?home=${encodeURIComponent(h)}&away=${encodeURIComponent(a)}&neutral=${$("#inNeutral").value}&venue=${encodeURIComponent($("#inVenue").value.trim())}`);
    inStatus();
    const p = j.prediction;
    const side = s => `<div class="card"><div class="card-h"><h3>${inFlag(s.flag)}${esc(s.team)}</h3><span class="muted">squad ${inMoney(s.squad_value)} · form ${s.form ? f2(s.form) : "–"}</span></div>
      <div class="tiles">${tile("Attack", f2(s.attack))}${tile("Defence", f2(s.defence))}${tile("Squad & form adj.", (s.squad_adj >= 0 ? "+" : "") + f2(s.squad_adj))}</div>
      <div class="scroll"><table class="tbl in-pl"><thead><tr><th>In form</th><th>Club</th><th class="num">Rating</th><th class="num">Apps</th><th class="num">G</th><th class="num">A</th><th>Last 5</th></tr></thead><tbody>
      ${s.in_form.map(x => `<tr><td><b>${esc(x.name)}</b></td><td>${esc(x.club || "")}</td><td class="num"><b>${f2(x.rating)}</b></td><td class="num">${x.matches}</td><td class="num">${x.goals}</td><td class="num">${x.assists}</td><td class="muted">${(x.last5 || []).map(v => v.toFixed(1)).join(" ")}</td></tr>`).join("") || '<tr><td colspan="7" class="muted">No squad data from FotMob</td></tr>'}
      </tbody></table></div></div>`;
    $("#inOut").innerHTML = `
      <div class="card"><div class="in-vs"><div>${inFlag(j.home.flag, "in-bigflag")}<h2>${esc(p.home)}</h2><div class="muted">xG ${p.xg_home}</div></div>
        <div class="mid"><b>${esc(p.score)}</b><span class="muted">most likely score</span></div>
        <div style="text-align:right">${inFlag(j.away.flag, "in-bigflag")}<h2>${esc(p.away)}</h2><div class="muted">xG ${p.xg_away}</div></div></div>
        <div style="margin-top:12px">${inBar(p, [p.home, p.away])}</div>
        <div class="ck-meta" style="font-size:13px;margin-top:8px"><span>${esc(p.home)} ${inP(p.p_home)} · draw ${inP(p.p_draw)} · ${esc(p.away)} ${inP(p.p_away)}</span>
          <span>Over 2.5: ${inP(p.over25)} · both score: ${inP(p.btts)}</span><span>${p.neutral ? "Neutral venue" : "Home advantage for " + esc(p.home)}</span></div>
        <p class="muted">Likeliest scores: ${p.top_scores.map(s => `${s.score} (${inP(s.p)})`).join(", ")}</p>
        <div class="in-ko"><h4>If it's a knockout tie</h4>
          <div class="tiles">${tile("Goes to extra time", inP(p.knockout.extra_time))}${tile("Goes to penalties", inP(p.knockout.penalties))}
            ${tile(esc(p.home) + " win a shootout", inP(p.knockout.pen_home))}${tile(esc(p.home) + " go through", inP(p.knockout.advance_home), "accent")}${tile(esc(p.away) + " go through", inP(p.knockout.advance_away))}</div>
          <p class="muted">Shootout records since 1872: ${esc(p.home)} ${p.knockout.record_home.won}/${p.knockout.record_home.played} won, ${esc(p.away)} ${p.knockout.record_away.won}/${p.knockout.record_away.played} won (shrunk towards 50/50; shootouts are close to a coin flip).</p></div>
        ${j.h2h.length ? `<details><summary class="muted">Recent meetings</summary><table class="tbl"><tbody>${j.h2h.map(m => `<tr><td>${m.date}</td><td>${esc(m.home)} ${m.score} ${esc(m.away)}</td><td class="muted">${esc(m.tournament)}</td></tr>`).join("")}</tbody></table></details>` : ""}
      </div><div class="grid-2">${side(j.home)}${side(j.away)}</div>`;
  } catch (e) { inStatus(e.message, "error"); }
}

/* ------------------------------------------------------------------ power rankings */
async function inLoadRankings() {
  if (!IN.rank) inStatus("Ranking every national team…", "load");
  try {
    const j = await inApi("/api/intl/rankings");
    if (inWaiting(j, inLoadRankings)) return;
    IN.rank = j; inStatus();
    IN.rs = IN.rs || { key: "rank", asc: true, q: "", confed: "" };
    const confeds = [...new Set(j.rankings.map(r => r.confed))].sort();
    $("#in-rankings").innerHTML = `<div class="banner"><b>Power rankings: all ${j.rankings.length} FIFA nations.</b> Rating = attack + defence from the results model (log goals vs an average side) plus the squad-value and player-form adjustment. FotMob ratings: 6.0 poor, 7.0 good, 8.0 outstanding.</div>
      <div class="filters card">
        <input id="inRkQ" placeholder="Search a country" value="${esc(IN.rs.q)}">
        <select id="inRkConf"><option value="">All confederations</option>${confeds.map(c => `<option ${IN.rs.confed === c ? "selected" : ""}>${esc(c)}</option>`).join("")}</select>
        <span class="muted" id="inRkCount"></span><span class="muted">Click a column to sort</span>
      </div>
      <div class="card"><div class="scroll"><table class="tbl sortable" id="inRkTbl"></table></div></div>`;
    $("#inRkQ").addEventListener("input", e => { IN.rs.q = e.target.value; inRenderRankings(); });
    $("#inRkConf").addEventListener("change", e => { IN.rs.confed = e.target.value; inRenderRankings(); });
    $("#inRkTbl").addEventListener("click", e => {
      const th = e.target.closest("th[data-k]"); if (!th) return;
      const k = th.dataset.k;
      IN.rs.asc = IN.rs.key === k ? !IN.rs.asc : ["rank", "confed_rank", "team", "confed"].includes(k);
      IN.rs.key = k; inRenderRankings();
    });
    inRenderRankings();
  } catch (e) { inStatus(e.message, "error"); }
}
function inRenderRankings() {
  const S = IN.rs, q = S.q.trim().toLowerCase();
  const val = (r, k) => k === "shootouts" ? (r.shootouts.played ? r.shootouts.won / r.shootouts.played : -1) : k === "squad_value" ? (r.squad_value || 0) : k === "form" ? (r.form || 0) : r[k];
  const rows = IN.rank.rankings.filter(r => (!S.confed || r.confed === S.confed) && (!q || r.team.toLowerCase().includes(q)))
    .sort((a, b) => { const x = val(a, S.key), y = val(b, S.key); const c = typeof x === "string" ? x.localeCompare(y) : x - y; return S.asc ? c : -c; });
  const cols = [["rank", "#"], ["team", "Team"], ["confed", "Confed."], ["confed_rank", "Confed. #"], ["net", "Rating"], ["attack", "Attack"], ["defence", "Defence"],
    ["squad_adj", "Squad & form"], ["squad_value", "Squad value"], ["form", "Form"], ["shootouts", "Shootouts"]];
  $("#inRkCount").textContent = `${rows.length} of ${IN.rank.rankings.length} nations`;
  $("#inRkTbl").innerHTML = `<thead><tr>${cols.map(([k, l]) => `<th data-k="${k}" class="${["team", "confed"].includes(k) ? "" : "num"} ${S.key === k ? (S.asc ? "asc" : "desc") : ""}" style="cursor:pointer">${esc(l)}${S.key === k ? (S.asc ? " ▲" : " ▼") : ""}</th>`).join("")}<th>Most in-form players</th></tr></thead><tbody>
    ${rows.map(r => `<tr><td>${r.rank}</td><td>${inFlag(r.flag)}<b>${esc(r.team)}</b></td><td><span class="ck-pill blue">${esc(r.confed)}</span></td><td class="num">${r.confed_rank}</td>
      <td class="num"><b>${f2(r.net)}</b></td><td class="num">${f2(r.attack)}</td><td class="num">${f2(r.defence)}</td>
      <td class="num">${r.squad_adj >= 0 ? "+" : ""}${f2(r.squad_adj)}</td><td class="num">${inMoney(r.squad_value)}</td><td class="num">${r.form ? f2(r.form) : "–"}</td>
      <td class="num">${r.shootouts.played ? `${r.shootouts.won}/${r.shootouts.played}` : "–"}</td>
      <td class="muted" style="white-space:normal">${r.in_form.slice(0, 3).map(p => `${esc(p.name)} ${f1(p.rating)}`).join(" · ")}</td></tr>`).join("") || '<tr><td colspan="12" class="muted">No nation matches</td></tr>'}
    </tbody>`;
}

/* ------------------------------------------------------------------ track record */
async function inLoadRecord() {
  inStatus("Loading the track record…", "load");
  try {
    const j = await inApi("/api/intl/record");
    inStatus();
    const B = j.backtest || {}, L = j.live || {};
    const v = B.variants || {};
    $("#in-record").innerHTML = `
      <div class="card"><div class="card-h"><h3>Live predictions</h3><span class="muted">saved before kickoff, scored at full time</span></div>
        ${L.n ? `<div class="tiles">${tile("Matches scored", L.n)}${tile("Result called", inP(L.accuracy), "accent")}${tile("Log-loss", f2(L.logloss))}${tile("Exact scores", L.exact)}</div>
          <table class="tbl"><tbody>${L.recent.map(r => { const call = ["home", "draw", "away"][r.p.indexOf(Math.max(...r.p))]; const res = r.result[0] > r.result[1] ? "home" : r.result[0] === r.result[1] ? "draw" : "away";
            return `<tr><td>${esc(r.date.slice(0, 10))}</td><td>${esc(r.home)} ${r.result[0]}-${r.result[1]} ${esc(r.away)}</td><td class="muted">${esc(r.competition)}</td><td>predicted ${esc(r.score)}</td><td class="${call === res ? "hit" : "miss"}">${call === res ? "✓" : "✗"}</td></tr>`; }).join("")}</tbody></table>`
        : `<p class="muted">${L.pending || 0} predictions saved so far; they're scored as the matches are played.</p>`}</div>
      <div class="card"><div class="card-h"><h3>Honest backtest</h3><span class="muted">results model fitted before ${esc(B.holdout_from || "")}; squad &amp; form weights learned ${esc(B.holdout_from || "")} → ${esc(B.test_from || "")} (${B.holdout_matches || 0} matches); scored on ${B.test_matches || 0} matches since</span></div>
        <div class="scroll"><table class="tbl"><thead><tr><th>Model</th><th class="num">Result called</th><th class="num">Log-loss</th><th class="num">Brier</th><th class="num">Goals fit</th></tr></thead><tbody>
        ${Object.entries(v).map(([k, m]) => `<tr><td><b>${esc(k)}</b></td><td class="num">${inP(m.accuracy)}</td><td class="num">${f2(m.logloss)}</td><td class="num">${f2(m.brier)}</td><td class="num">${f2(m.goals_nll)}</td></tr>`).join("")}
        </tbody></table></div>
        <p class="muted">Lower log-loss / Brier / goals-fit are better. Weights in use: squad value ${f2(B.params?.value)}, player form ${f2(B.params?.form)}, draw correction ${f2(B.params?.rho)}. Player form for this test only uses matches before ${esc(B.holdout_from || "")}, so it can't see the results it's judged on. ${B.test_with_squads ?? 0} of the test matches had squad data for both sides.</p>
      </div>`;
  } catch (e) { inStatus(e.message, "error"); }
}

/* ------------------------------------------------------------------ past tournaments, replayed */
async function inLoadHistory() {
  inStatus("Replaying past tournaments with the same method…", "load");
  try {
    const j = await inApi("/api/intl/history");
    inStatus();
    const S = j.summary;
    IN.hist = j.tournaments;
    $("#in-history").innerHTML = `
      <div class="banner"><b>How this method would have called past tournaments.</b> For each one the model is fitted only on matches before its first game, every match is predicted, and the tournament is simulated 4,000 times from its real groups. Results model only (the SJC method with recency weighting and the learned near-the-venue boost): old squads' player form can't be rebuilt.</div>
      <div class="tiles">${tile("Tournaments", S.tournaments)}${tile("Matches predicted", S.matches)}${tile("Results called", inP(S.accuracy), "accent")}
        ${tile("Log-loss", f2(S.logloss) + ` <small>coin flip ${f2(Math.log(3))}</small>`)}${tile("Winner in top 3 favourites", `${S.winner_top3}/${S.tournaments}`)}
        ${tile("Group winners called", `${S.group_hits}/${S.groups}`)}</div>
      <div class="in-hgrid">${IN.hist.map((r, i) => `
        <button type="button" class="in-hcard" data-hist="${i}" style="--tp:${r.theme.primary};--ta:${r.theme.accent}">
          <div class="in-hcard-top">${inFlag(r.logo, "in-logo")}<b>${esc(r.label)}</b></div>
          <div class="in-hcard-win">${inFlag(r.winner_flag)}${esc(r.winner || "–")} <span>${r.winner_title_pct ?? "–"}% · ranked #${r.winner_rank ?? "–"}</span></div>
          <div class="in-hcard-meta">Results called ${inP(r.accuracy)} · groups ${r.group_hits}/${r.groups.length}</div>
        </button>`).join("")}</div>
      <div id="inHistDetail"></div>`;
    $$("#in-history .in-hcard").forEach(b => b.addEventListener("click", () => {
      $$("#in-history .in-hcard").forEach(x => x.classList.toggle("on", x === b));
      inHistDetail(IN.hist[+b.dataset.hist]);
      $("#inHistDetail").scrollIntoView({ behavior: "smooth", block: "start" });
    }));
    $("#in-history .in-hcard")?.classList.add("on");
    inHistDetail(IN.hist[0]);
  } catch (e) { inStatus(e.message, "error"); }
}
function inHistDetail(r) {
  const flagOf = t => {
    for (const g of r.group_detail) for (const x of g.teams) if (x.team === t) return x.flag;
    return r.favourites_flags?.[t];
  };
  const mark = (pred, act) => pred === act ? '<span class="hit">✓</span>' : `<span class="miss">${act < pred ? "▲" : "▼"}</span>`;
  const groups = r.group_detail.map((g, gi) => `
    <div class="in-hgroup"><h4>${esc(g.name || "Group " + String.fromCharCode(65 + gi))}</h4>
      <div class="scroll"><table class="tbl"><thead><tr><th>Team</th><th class="num">Pred.</th><th class="num">Exp. pts</th><th class="num">Win grp</th><th class="num">Through</th><th class="num">Actual</th><th class="num">Pts</th><th class="num">GD</th><th>Went out</th></tr></thead><tbody>
      ${g.teams.map(t => `<tr><td>${inFlag(t.flag)}<b>${esc(t.team)}</b></td><td class="num">${t.pred_pos}</td><td class="num">${t.exp_pts}</td>
        <td class="num">${t.p_first}%</td><td class="num">${t.p_ko}%</td><td class="num"><b>${t.pos}</b> ${mark(t.pred_pos, t.pos)}</td>
        <td class="num">${t.pts}</td><td class="num">${t.gd > 0 ? "+" : ""}${t.gd}</td><td class="${t.reached === "Winner" ? "in-champ" : "muted"}">${esc(t.reached)}</td></tr>`).join("")}
      </tbody></table></div>
      <div class="in-hmatches">${g.matches.map(m => `<span>${esc(m.home)} <b>${esc(m.score)}</b> ${esc(m.away)}</span>`).join("")}</div>
    </div>`).join("");
  const path = `<div class="scroll"><table class="tbl"><thead><tr><th>Team</th>${r.stage_names.map(n => `<th class="num">${esc(n)}</th>`).join("")}<th>Actually reached</th></tr></thead><tbody>
    ${r.path.map(p => `<tr><td>${inFlag(p.flag)}<b>${esc(p.team)}</b></td>${p.odds.map((o, k) => `<td class="num ${r.stage_names[k] === p.reached ? "in-reached" : ""}">${o}%</td>`).join("")}
      <td class="${p.reached === "Winner" ? "in-champ" : ""}">${esc(p.reached)}</td></tr>`).join("")}
    </tbody></table></div>`;
  $("#inHistDetail").innerHTML = `
    <div class="in-theme" style="--tp:${r.theme.primary};--ta:${r.theme.accent}">
      <div class="in-theme-hero">${inFlag(r.logo, "in-logo-big")}<div><div class="in-theme-k">model fitted on matches before ${esc(r.start)} · hosts ${esc(r.host || "")}</div>
        <h2>${esc(r.label)}</h2><div class="in-theme-k">Winner ${inFlag(r.winner_flag)}<b>${esc(r.winner || "–")}</b> · given ${r.winner_title_pct}% before kick-off (#${r.winner_rank})</div></div></div>
      <div class="in-theme-body">
        <h3>Pre-tournament favourites</h3>
        <div class="in-fav">${r.favourites.map(f => `<div class="${f.team === r.winner ? "won" : ""}"><span>${inFlag(r.favourites_flags?.[f.team])}${esc(f.team)}${f.team === r.winner ? " 🏆" : ""}</span><b>${f.pct}%</b></div>`).join("")}</div>
        <div class="tiles">${tile("Results called", inP(r.accuracy))}${tile("Log-loss", f2(r.logloss))}${tile("Exact scores", `${r.exact}/${r.matches}`)}${tile("Group winners", `${r.group_hits}/${r.groups.length}`)}</div>
        <h3>Groups: predicted vs what happened</h3>
        <p class="muted">Pred. = predicted finishing position · Actual ✓ = called right, ▲/▼ = finished higher/lower than predicted.</p>
        <div class="in-grp wide">${groups}</div>
        <h3>The road to the final: pre-tournament odds of reaching each round</h3>
        ${path}
        <h3>Biggest upsets</h3>
        <table class="tbl"><tbody>${r.upsets.map(u => `<tr><td>${esc(u.date)}</td><td>${inFlag(flagOf(u.home))}${esc(u.home)} <b>${esc(u.score)}</b> ${esc(u.away)}${inFlag(flagOf(u.away))}</td><td class="muted">result given ${inP(u.p_actual)}</td></tr>`).join("") || '<tr><td class="muted">No result below 25% chance</td></tr>'}</tbody></table>
        <details><summary class="muted">Every match (${r.matches})</summary><div class="scroll"><table class="tbl"><thead><tr><th>Date</th><th>Match</th><th>Score</th><th>Predicted</th><th>Home / draw / away</th></tr></thead><tbody>
          ${r.match_rows.map(m => `<tr><td>${esc(m.date)}</td><td>${inFlag(flagOf(m.home))}${esc(m.home)} v ${esc(m.away)}${inFlag(flagOf(m.away))}</td><td><b>${esc(m.score)}</b></td><td>${esc(m.predicted)}</td><td>${inP(m.p[0])} · ${inP(m.p[1])} · ${inP(m.p[2])}</td></tr>`).join("")}
        </tbody></table></div></details>
      </div></div>`;
}

/* ------------------------------------------------------------------ predicted knockout bracket */
function inBracket(B) {
  const side = list => list.length ? `<div class="br-side"><span>${inFlag(list[0].flag)}<b>${esc(list[0].team)}</b></span><em>${list[0].p}%</em></div>
    <div class="br-alt">${list.slice(1).map(x => `${esc(x.team)} ${x.p}%`).join(" · ")}</div>` : `<div class="br-side muted">–</div>`;
  const col = r => `<div class="br-col"><h5>${esc(r.name)}</h5>${r.matches.map(m => `
    <div class="br-match">
      ${m.slot ? `<div class="br-slot">${esc(m.slot)}</div>` : ""}
      ${side(m.side_a)}${side(m.side_b)}
      <div class="br-win">Likeliest winner: ${m.winner[0] ? `${inFlag(m.winner[0].flag)}<b>${esc(m.winner[0].team)}</b> ${m.winner[0].p}%` : "–"}
        ${m.likely ? `<span class="muted"> · if ${esc(m.likely.home)} v ${esc(m.likely.away)}: ${Math.round(m.likely.advance_home * 100)}% / ${Math.round((1 - m.likely.advance_home) * 100)}% to go through, pens ${Math.round(m.likely.penalties * 100)}%</span>` : ""}</div>
    </div>`).join("")}</div>`;
  const champ = B.champion.length ? `<div class="br-col br-champ"><h5>Champion</h5>${B.champion.map((x, i) => `<div class="br-champ-row ${i ? "" : "top"}">${inFlag(x.flag)}<b>${esc(x.team)}</b><em>${x.p}%</em></div>`).join("")}</div>` : "";
  return `<h4 style="margin:16px 0 6px">Predicted knockout bracket</h4>
    <p class="muted">Each slot shows the team that fills it most often across the simulations (and the next contenders). Percentages are each team's chance of being in that slot.</p>
    <div class="br-wrap scroll"><div class="br">${B.rounds.map(col).join("")}${champ}</div></div>`;
}
