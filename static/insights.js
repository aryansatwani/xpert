/* Insights tab: charts with auto-generated takeaways.
   Palette validated with the dataviz validator against the white card surface:
   2-series charts use blue #2a78d6 + PL magenta #e90052 (all-pairs CVD dE 21);
   the 3-line recovery chart uses blue / orange / aqua (all-pairs CVD dE 9.2) with direct end labels
   and a table view because aqua is below 3:1 contrast. */
const C = { s1: "#2a78d6", s2: "#e90052", s3: "#1baf7a", or: "#eb6834", grid: "#ece6ee", axis: "#c9bccb", ref: "#b9a9bc", ink: "#37003c", muted: "#76627a" };
const charts = {};
let insightData = null;
let recoveryPick = null;   // player shown in the recovery-profile chart
let highlightId = null;    // player ringed on every scatter (from the search box)

function fillInsightFilters() {
  const sel = $("#iTeam");
  if (sel.options.length <= 1 && state.teams) {
    sel.innerHTML = '<option value="">All teams</option>' + Object.values(state.teams)
      .sort((a, b) => a.name.localeCompare(b.name)).map(t => `<option value="${esc(t.short)}">${esc(t.name)}</option>`).join("");
    restoreValue("iTeam");
  }
  const dl = $("#iPlayers");
  if (!dl.options.length) {
    dl.innerHTML = state.players.filter(p => p.minutes > 0 || p.injury?.n_returns)
      .map(p => `<option value="${esc(p.name)} (${esc(p.team_short)})"></option>`).join("");
  }
}
function pickedPlayer() {
  const v = $("#iSearch").value.trim().toLowerCase();
  if (!v) { highlightId = null; return null; }
  const p = state.players.find(x => `${x.name} (${x.team_short})`.toLowerCase() === v) ||
    state.players.find(x => x.name.toLowerCase() === v) ||
    state.players.find(x => x.name.toLowerCase().startsWith(v) && x.minutes > 0);
  highlightId = p ? p.id : null;
  return p || null;
}

if (window.Chart) {
  Chart.defaults.font.family = "Inter, system-ui, -apple-system, 'Segoe UI', sans-serif";
  Chart.defaults.font.size = 12;
  Chart.defaults.color = C.muted;
  Chart.defaults.plugins.legend.display = false;
  Object.assign(Chart.defaults.plugins.tooltip, {
    backgroundColor: "#240028", titleColor: "#fff", bodyColor: "#fff", padding: 10, cornerRadius: 6,
    displayColors: true, boxPadding: 4,
  });
}
const axis = (title, extra = {}) => ({
  grid: { color: C.grid, lineWidth: 1 }, border: { color: C.axis },
  title: { display: !!title, text: title, color: C.muted }, ...extra,
});
function mk(id, cfg) {
  charts[id]?.destroy();
  const el = document.getElementById(id);
  if (el) charts[id] = new Chart(el, cfg);
}
// direct end-labels for line charts (text in ink, never the series colour)
const endLabels = {
  id: "endLabels",
  afterDatasetsDraw(chart) {
    const { ctx } = chart;
    chart.data.datasets.forEach((ds, i) => {
      if (!ds.endLabel) return;
      const meta = chart.getDatasetMeta(i);
      const pt = meta.data[meta.data.length - 1];
      if (!pt) return;
      ctx.save();
      ctx.font = "600 12px Inter, system-ui, sans-serif";
      ctx.fillStyle = C.ink;
      ctx.textBaseline = "middle";
      ctx.fillText(ds.endLabel, pt.x + 8, pt.y);
      ctx.restore();
    });
  },
};

function cardHtml(o) {
  return `<div class="ichart">
    <h3>${o.title}</h3><div class="sub">${o.sub}</div>
    ${o.legend ? `<div class="legend">${o.legend.map(([c, l]) => `<span><i style="background:${c}"></i>${l}</span>`).join("")}</div>` : ""}
    <div class="plot ${o.tall ? "tall" : ""}"><canvas id="${o.id}" role="img" aria-label="${esc(o.title)}"></canvas></div>
    <div class="take">${o.take}</div>
    <button class="mini-btn tv-btn" data-tv="${o.id}">Show data</button>
    <div class="tv" id="tv-${o.id}" hidden>${o.table}</div>
  </div>`;
}
function tableHtml(cols, rows) {
  return `<table class="tbl mini"><thead><tr>${cols.map(c => `<th>${c}</th>`).join("")}</tr></thead><tbody>` +
    rows.map(r => `<tr>${r.map(v => `<td>${v ?? "–"}</td>`).join("")}</tr>`).join("") + "</tbody></table>";
}
document.addEventListener("click", e => {
  const id = e.target.dataset?.tv;
  if (!id) return;
  const d = document.getElementById("tv-" + id);
  d.hidden = !d.hidden;
  e.target.textContent = d.hidden ? "Show data" : "Hide data";
});

const mineSet = () => new Set((state.team?.squad || []).map(p => p.id));
const nextGwFixture = short => {
  const row = state.fixtures?.teams.find(t => t.team === short);
  return row ? row.gws[0] || [] : [];
};
const list = items => `<ul>${items.map(i => `<li>${i}</li>`).join("")}</ul>`;
const sgn = x => (x > 0 ? "+" : "") + f2(x);
const pctDelta = r => { const v = (r - 1) * 100; return (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(1) + "%"; };

/* ---------- charts */
function dumbbell(id, rows, homeKey, awayKey, xTitle) {
  mk(id, {
    data: {
      labels: rows.map(r => r.name),
      datasets: [
        { type: "bar", data: rows.map(r => [Math.min(r[homeKey], r[awayKey]), Math.max(r[homeKey], r[awayKey])]),
          backgroundColor: C.ref, barThickness: 2, order: 3 },
        { type: "line", label: "Home", data: rows.map(r => r[homeKey]), showLine: false, pointRadius: 6, pointHoverRadius: 8,
          pointBackgroundColor: C.s1, pointBorderColor: "#fff", pointBorderWidth: 2, order: 1 },
        { type: "line", label: "Away", data: rows.map(r => r[awayKey]), showLine: false, pointRadius: 6, pointHoverRadius: 8,
          pointBackgroundColor: C.s2, pointBorderColor: "#fff", pointBorderWidth: 2, order: 2 },
      ],
    },
    options: {
      indexAxis: "y", maintainAspectRatio: false,
      interaction: { mode: "index", axis: "y", intersect: false },
      scales: { x: axis(xTitle, { beginAtZero: true }), y: axis("", { grid: { display: false } }) },
      plugins: { tooltip: { filter: it => it.datasetIndex > 0, callbacks: { label: it => `${it.dataset.label}: ${f2(it.raw)}` } } },
    },
  });
}

function scatter(id, sets, xTitle, yTitle, diag, tip) {
  const all = sets.flatMap(s => s.data);
  const max = Math.max(0.1, ...all.flatMap(p => [p.x, p.y])) * 1.05;
  // the searched player is ringed in ink and enlarged (size + ring, not a new hue)
  const hl = c => c.raw && c.raw.p && c.raw.p.id === highlightId;
  const datasets = sets.map(s => ({
    type: "scatter", label: s.label, data: s.data, pointHitRadius: 10,
    pointRadius: c => (hl(c) ? 10 : s.r), pointHoverRadius: c => (hl(c) ? 12 : s.r + 3),
    pointBackgroundColor: s.color, pointBorderColor: c => (hl(c) ? C.ink : "#fff"), pointBorderWidth: c => (hl(c) ? 3 : 2),
    order: s.order ?? 1,
  }));
  if (diag) datasets.push({ type: "line", data: diag === "xy" ? [{ x: 0, y: 0 }, { x: max, y: max }] : diag,
    borderColor: C.ref, borderWidth: 1, pointRadius: 0, order: 9, tooltip: false });
  mk(id, {
    data: { datasets },
    options: {
      maintainAspectRatio: false,
      scales: { x: axis(xTitle, { type: "linear", beginAtZero: diag === "xy", max: diag === "xy" ? max : undefined }),
                y: axis(yTitle, { beginAtZero: diag === "xy", max: diag === "xy" ? max : undefined }) },
      plugins: { tooltip: { filter: it => it.dataset.type !== "line", callbacks: { label: it => tip(it.raw) } } },
    },
  });
}

/* ---------- main render */
async function loadInsights() {
  if (!state.players.length) return;
  try {
    insightData = await api(`/api/insights?${q()}`);
  } catch (e) { status(e.message, "error"); return; }
  renderInsights();
}

function renderInsights() {
  const D = insightData; if (!D) return;
  const mine = mineSet();
  fillInsightFilters();
  const pos = $("#iPos").value, maxP = parseFloat($("#iPrice").value) || 99, team = $("#iTeam").value;
  const minMins = parseInt($("#iMins").value) || 0, scope = $("#iScope").value;
  const picked = pickedPlayer();
  // base filter shared by every player chart/table (outfield-only charts add their own GK exclusion)
  const pfAll = p => (!pos || p.pos === pos) && p.price <= maxP && (!team || p.team_short === team)
    && p.minutes >= minMins && (scope !== "mine" || mine.has(p.id));
  const pf = p => pfAll(p) && p.pos !== "GKP";
  if (picked && !recoveryPick) recoveryPick = picked.id;
  const splits = (D.team_splits || []).filter(s => s.home_xg != null && s.away_xg != null);
  const cards = [];

  // ---- stat tiles: what fatigue & injury cost on average
  const lp = D.load_priors || {}, im = D.injury_model || {};
  const curves = im.curves || {};
  $("#insightTiles").innerHTML = [
    ["Start rate after ≤3 days' rest", lp.start_ratio != null ? pctDelta(lp.start_ratio) : "–"],
    ["G+A per 90 when congested", lp.ga_ratio != null ? pctDelta(lp.ga_ratio) : "–"],
    ["Minutes in 1st match back (3–8 wk absence)", curves.medium ? Math.round(curves.medium[0] * 100) + "%" : "–"],
    ["Chance a regular misses time (next 14 days)", im.risk_model ? (im.risk_model.base_14d * 100).toFixed(1) + "%" : "–"],
  ].map(([k, v]) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("");

  // ---- A. home vs away attack (league team data; not available for UCL)
  const att = [...splits].sort((a, b) => (b.home_xg - b.away_xg) - (a.home_xg - a.away_xg));
  const def = [...splits].sort((a, b) => (b.away_xga - b.home_xga) - (a.away_xga - a.home_xga));
  if (splits.length) {
  const homeNow = att.filter(s => nextGwFixture(s.team).some(f => f.home)).slice(0, 3);
  cards.push(cardHtml({
    id: "chHomeAtt", tall: true, title: "Home vs away attack",
    sub: `xG per match, each team's last ${att[0]?.n_home ?? 19} home and away league games (spans last season). Sorted by home boost.`,
    legend: [[C.s1, "Home"], [C.s2, "Away"]],
    take: `<b>What it tells you</b>` + list([
      `Biggest home boost: ${att.slice(0, 3).map(s => `<b>${esc(s.name)}</b> (${sgn(s.home_xg - s.away_xg)} xG)`).join(", ")} — their attackers are worth more in home gameweeks.`,
      `Better on the road: ${att.slice(-2).reverse().map(s => `<b>${esc(s.name)}</b> (${sgn(s.home_xg - s.away_xg)})`).join(", ")}.`,
      homeNow.length ? `Home-boost sides at home in GW${D.gws[0]}: ${homeNow.map(s => `<b>${esc(s.name)}</b>`).join(", ")}.` : `None of the top home-boost sides are at home in GW${D.gws[0]}.`,
    ]),
    table: tableHtml(["Team", "Home xG", "Away xG", "Gap", "Home pts", "Away pts"],
      att.map(s => [esc(s.name), f2(s.home_xg), f2(s.away_xg), sgn(s.home_xg - s.away_xg), f2(s.home_pts), f2(s.away_pts)])),
  }));

  // ---- B. home vs away defence
  const leakyAwayNow = def.filter(s => nextGwFixture(s.team).some(f => !f.home)).slice(0, 3);
  const fortressHome = [...splits].sort((a, b) => a.home_xga - b.home_xga).filter(s => nextGwFixture(s.team).some(f => f.home)).slice(0, 3);
  cards.push(cardHtml({
    id: "chHomeDef", tall: true, title: "Home vs away defence",
    sub: "xG conceded per match, home vs away. Sorted by how much more a team leaks on the road.",
    legend: [[C.s1, "Home"], [C.s2, "Away"]],
    take: `<b>What it tells you</b>` + list([
      `Leak most away from home: ${def.slice(0, 3).map(s => `<b>${esc(s.name)}</b> (+${f2(s.away_xga - s.home_xga)} xGA)`).join(", ")}.`,
      leakyAwayNow.length ? `Away next GW and road-leaky: ${leakyAwayNow.map(s => `<b>${esc(s.name)}</b>`).join(", ")} — target the opponents' attackers.` : "",
      fortressHome.length ? `Clean-sheet picks at home in GW${D.gws[0]}: ${fortressHome.map(s => `<b>${esc(s.name)}</b> (${f2(s.home_xga)} xGA at home)`).join(", ")}.` : "",
    ].filter(Boolean)),
    table: tableHtml(["Team", "Home xGA", "Away xGA", "Gap"], def.map(s => [esc(s.name), f2(s.home_xga), f2(s.away_xga), sgn(s.away_xga - s.home_xga)])),
  }));
  }

  // ---- C. player home / away split
  const ha = state.players.filter(p => pf(p) && p.home_away && p.home_away.home.ga90 != null && p.home_away.away.ga90 != null
    && p.home_away.home.matches >= 10 && p.home_away.away.matches >= 10 && p.home_away.home.mins >= 600 && p.home_away.away.mins >= 600
    && (p.home_away.home.ga90 + p.home_away.away.ga90) > 0.1);
  const pt = p => ({ x: p.home_away.away.ga90, y: p.home_away.home.ga90, p });
  const homeSpec = [...ha].sort((a, b) => (b.home_away.home.ga90 - b.home_away.away.ga90) - (a.home_away.home.ga90 - a.home_away.away.ga90));
  const roadSpec = [...homeSpec].reverse();
  cards.push(cardHtml({
    id: "chPlayerHA", title: "Player home vs away output",
    sub: "Goals + assists per 90 in club matches over 12 months (10+ games and 600+ mins each side). Above the line = better at home.",
    legend: [[C.s1, "Other players"], [C.s2, "Your squad"]],
    take: `<b>What it tells you</b>` + list([
      `Home specialists: ${homeSpec.slice(0, 3).map(p => `<b>${esc(p.name)}</b> (${f2(p.home_away.home.ga90)} vs ${f2(p.home_away.away.ga90)})${p.next_home ? " — home next GW" : ""}`).join(", ")}.`,
      `Road warriors: ${roadSpec.slice(0, 3).map(p => `<b>${esc(p.name)}</b> (${f2(p.home_away.away.ga90)} away vs ${f2(p.home_away.home.ga90)} home)${p.next_home === false ? " — away next GW" : ""}`).join(", ")}.`,
      "Splits are noisy over one season — use them to break ties between similar options, not on their own.",
    ]),
    table: tableHtml(["Player", "Team", "Home G+A/90", "Away G+A/90", "Home rating", "Away rating", "Next GW"],
      homeSpec.map(p => [esc(p.name), p.team_short, f2(p.home_away.home.ga90), f2(p.home_away.away.ga90),
        f2(p.home_away.home.rating), f2(p.home_away.away.rating), p.next_home ? "Home" : "Away"])),
  }));

  // ---- D. value map
  const vm = state.players.filter(p => pfAll(p) && p.minutes > 0).sort((a, b) => b.xp_total - a.xp_total).slice(0, 220);
  const n = vm.length, mx = vm.reduce((s, p) => s + p.price, 0) / n, my = vm.reduce((s, p) => s + p.xp_total, 0) / n;
  const b = vm.reduce((s, p) => s + (p.price - mx) * (p.xp_total - my), 0) / (vm.reduce((s, p) => s + (p.price - mx) ** 2, 0) || 1);
  const a0 = my - b * mx;
  vm.forEach(p => (p._resid = p.xp_total - (a0 + b * p.price)));
  const bestVal = [...vm].sort((x, y) => y._resid - x._resid);
  const myWorst = vm.filter(p => mine.has(p.id)).sort((x, y) => x._resid - y._resid);
  const pmin = Math.min(...vm.map(p => p.price)), pmax = Math.max(...vm.map(p => p.price));
  cards.push(cardHtml({
    id: "chValue", title: "Value map: price vs projected points",
    sub: `xP over the next ${state.gws.length} GWs. The line is the going rate for points at each price — above it is value.`,
    legend: [[C.s1, "Other players"], [C.s2, "Your squad"]],
    take: `<b>What it tells you</b>` + list([
      `Best value vs price: ${bestVal.slice(0, 4).map(p => `<b>${esc(p.name)}</b> (${cur()}${p.price.toFixed(1)}, ${sgn(p._resid)} xP above the line)`).join(", ")}.`,
      myWorst.length ? `Weakest value in your squad: ${myWorst.slice(0, 2).map(p => `<b>${esc(p.name)}</b> (${sgn(p._resid)})`).join(", ")} — first candidates to move on.` : "Load your team to see your squad highlighted.",
      `Each extra £1m buys about ${f2(b)} xP over this horizon on average.`,
    ]),
    table: tableHtml(["Player", "Pos", "£", "xP", "vs line"], bestVal.slice(0, 60).map(p => [esc(p.name), p.pos, p.price.toFixed(1), f1(p.xp_total), sgn(p._resid)])),
  }));

  // ---- E. finishing luck
  const lk = state.players.filter(p => pf(p) && p.xg >= 0.8);
  const under = [...lk].sort((x, y) => x.g_minus_xg - y.g_minus_xg), over = [...under].reverse();
  cards.push(cardHtml({
    id: "chLuck", title: "Finishing luck: goals vs xG",
    sub: "This season. Below the line = scoring less than chances deserve (often bounces back); above = running hot.",
    legend: [[C.s1, "Other players"], [C.s2, "Your squad"]],
    take: `<b>What it tells you</b>` + list([
      `Due a goal (buy-low): ${under.slice(0, 4).map(p => `<b>${esc(p.name)}</b> (${p.goals} G from ${f2(p.xg)} xG)`).join(", ")}.`,
      `Running hot (sell-high risk): ${over.slice(0, 4).map(p => `<b>${esc(p.name)}</b> (${p.goals} G from ${f2(p.xg)} xG)`).join(", ")}.`,
      "The projections already use xG, not goals — this shows where the crowd may be misreading form.",
    ]),
    table: tableHtml(["Player", "Team", "Goals", "xG", "G − xG"], under.map(p => [esc(p.name), p.team_short, p.goals, f2(p.xg), sgn(p.g_minus_xg)])),
  }));

  // ---- F. team form trend
  const tr = [...splits].sort((x, y) => y.trend - x.trend);
  if (splits.length) cards.push(cardHtml({
    id: "chTrend", tall: true, title: "Team form: who's improving?",
    sub: "Non-penalty xG difference per match: last 5 league games minus the 15 before. Right = trending up.",
    legend: [[C.s1, "Improving"], [C.s2, "Declining"]],
    take: `<b>What it tells you</b>` + list([
      `Trending up: ${tr.slice(0, 3).map(s => `<b>${esc(s.name)}</b> (${sgn(s.trend)})`).join(", ")} — their assets may be underpriced by season-long numbers.`,
      `Trending down: ${tr.slice(-3).reverse().map(s => `<b>${esc(s.name)}</b> (${sgn(s.trend)})`).join(", ")}.`,
      "Five games is a small window — treat this as an early signal; the model's team ratings already blend it with longer history.",
    ]),
    table: tableHtml(["Team", "xGD last 5", "xGD previous 15", "Change"], tr.map(s => [esc(s.name), f2(s.xgd_recent), f2(s.xgd_before), sgn(s.trend)])),
  }));

  // ---- G. return-to-form curves
  const samples = im.curve_samples || {};
  const returning = (state.team?.squad || []).filter(p => p.injury && p.injury.state);
  cards.push(cardHtml({
    id: "chRecovery", title: "How fast players get back up to speed",
    sub: "Average share of normal minutes in each match back after an absence (12 months, all PL squads).",
    legend: [[C.s1, `Short ≤3 wks (n=${samples.short ?? 0})`], [C.or, `Medium 3–8 wks (n=${samples.medium ?? 0})`], [C.s3, `Long 8+ wks (n=${samples.long ?? 0})`]],
    take: `<b>What it tells you</b>` + list([
      curves.short ? `After a short absence, players are at ~${Math.round(curves.short[0] * 100)}% of normal minutes straight away.` : "",
      curves.medium ? `After 3–8 weeks out: ${Math.round(curves.medium[0] * 100)}% in match 1, ${Math.round(curves.medium[2] * 100)}% by match 3 — usually wait one game before buying.` : "",
      curves.long ? `After 8+ weeks: only ${Math.round(curves.long[0] * 100)}% in match 1 and ${Math.round(curves.long[4] * 100)}% by match 5 — budget for a slow build.` : "",
      returning.length ? `Your squad: ${returning.map(p => `<b>${esc(p.name)}</b> (${p.injury.state === "out" ? "out" : "match " + p.injury.k_next + " back"}, ${esc(p.injury.speed_label.toLowerCase())})`).join(", ")}.` : "No one in your squad is currently on a return ramp.",
      "Individual players are scaled faster or slower than these curves using their own past returns.",
    ].filter(Boolean)),
    table: tableHtml(["Match back", "Short", "Medium", "Long"], [0, 1, 2, 3, 4].map(k => [k + 1,
      ...["short", "medium", "long"].map(bk => curves[bk] ? Math.round(curves[bk][k] * 100) + "%" : "–")])),
  }));

  // ---- H. recovery ranking (player-level) + I. selected player's own curve
  const rec = state.players.filter(p => pfAll(p) && p.injury && p.injury.n_returns >= 1);
  // players with 2+ returns first (reliable), then single-return players (weak signal)
  const recSorted = [...rec].sort((a, b) => (b.injury.n_returns >= 2) - (a.injury.n_returns >= 2) || b.injury.speed - a.injury.speed);
  const reliable = recSorted.filter(p => p.injury.n_returns >= 2);
  if (!recoveryPick || !state.byId[recoveryPick]?.injury?.n_returns) {
    recoveryPick = (rec.find(p => mine.has(p.id)) || recSorted[0])?.id ?? null;
  }
  const rp = recoveryPick ? state.byId[recoveryPick] : null;
  const stateTxt = i => i.state === "out" ? "Out now" : i.state === "returning" ? `Match ${i.k_next} back` : "Fit";
  cards.push(`<div class="ichart">
    <h3>Who gets back up to speed fastest?</h3>
    <div class="sub">Each player's past returns from absences (12 months): minutes in the first matches back vs the league curve for the same absence length. Speed 1.00 = league average; 1.20 = 20% quicker. Players with 2+ returns are listed first; faded rows have only one past absence. "Mins in 1st match back" is relative to their pre-absence average, so over 100% means they played more than before. Click a row to see that player's curve.</div>
    <div class="take"><b>What it tells you</b>${list([
      reliable.length ? `Fastest (2+ returns): ${reliable.slice(0, 3).map(p => `<b>${esc(p.name)}</b> (${f2(p.injury.speed)})`).join(", ")} — safe to back straight after a lay-off.` : "Not enough players with 2+ returns under these filters.",
      reliable.length ? `Slowest: ${reliable.slice(-3).reverse().map(p => `<b>${esc(p.name)}</b> (${f2(p.injury.speed)})`).join(", ")} — give them 2–3 games before buying.` : "",
      "One past absence is a weak signal (shrunk heavily towards average); 2+ returns are worth acting on.",
    ].filter(Boolean))}</div>
    <div class="tv" style="max-height:360px;margin-top:10px"><table class="tbl mini sortable" id="recTable">
      <thead><tr><th>Player</th><th>Pos</th><th class="num">£</th><th class="num">Returns</th><th class="num">Mins in 1st match back</th><th class="num">Speed</th><th>Profile</th><th>Now</th></tr></thead>
      <tbody>${recSorted.map(p => `<tr class="clickable ${p.id === recoveryPick ? "me" : ""}" data-rec="${p.id}" ${p.injury.n_returns < 2 ? 'style="opacity:.6" title="Only one past absence — low confidence"' : ""}>
        <td><span class="pname">${esc(p.name)}</span> <span class="muted">${esc(p.team_short)}</span>${mine.has(p.id) ? ' <span class="badge v-IN">YOURS</span>' : ""}</td>
        <td>${p.pos}</td><td class="num">${p.price.toFixed(1)}</td><td class="num">${p.injury.n_returns}</td>
        <td class="num">${p.injury.first_back != null ? Math.round(p.injury.first_back * 100) + "%" : "–"}</td>
        <td class="num"><b>${f2(p.injury.speed)}</b></td><td>${esc(p.injury.speed_label)}</td><td>${stateTxt(p.injury)}</td></tr>`).join("") ||
        '<tr><td colspan="8" class="muted">No players with past absences match these filters.</td></tr>'}</tbody></table></div>
  </div>`);
  if (rp && rp.injury) {
    const i = rp.injury;
    const bucketMain = (() => { const c = {}; i.returns.forEach(r => (c[r.bucket] = (c[r.bucket] || 0) + 1)); return Object.entries(c).sort((a, b) => b[1] - a[1])[0]?.[0] || "medium"; })();
    cards.push(cardHtml({
      id: "chPlayerRec", title: `Recovery profile: ${esc(rp.name)}`,
      sub: `${esc(rp.team_short)} · ${rp.pos} · ${i.n_returns} past return(s) · ${esc(i.speed_label)}. Line = this player's average share of normal minutes in each match back; compared with the league curve for ${bucketMain} absences.`,
      legend: [[C.s1, esc(rp.name)], [C.s2, `League average (${bucketMain})`]],
      take: `<b>What it tells you</b>` + list([
        i.n_returns < 2
          ? `Only one past absence to judge (speed ${f2(i.speed)}, already pulled towards the league average) — a weak signal; the league curve does most of the work.`
          : `Speed ${f2(i.speed)} vs league 1.00 across ${i.n_returns} returns — ${i.speed >= 1.08 ? "comes back quicker than most; fine to buy right after an absence" : i.speed <= 0.92 ? "takes longer than most to get full minutes; wait a game or two" : "recovers at about the league-average pace"}.`,
        i.state === "out" ? `Currently out — the projections ramp minutes up over the first ${5} matches back using this profile.` :
          i.state === "returning" ? `Currently match ${i.k_next} back — still on the ramp.` : "Currently fit — this matters next time they pick up a knock.",
        `Workload ratio ${i.acwr != null ? f2(i.acwr) : "–"} · injury risk ${esc(i.risk_label.toLowerCase())} (x${f2(i.risk_rr)} league average).`,
      ]),
      table: tableHtml(["Absence", "Days out", "Length", "Match 1", "Match 2", "Match 3", "Match 4", "Match 5"],
        i.returns.map(r => [`${esc(r.from)} → ${esc(r.to)}`, r.days, r.bucket,
          ...[0, 1, 2, 3, 4].map(k => r.games[k] ? `${r.games[k].start ? "" : "sub "}${r.games[k].mins}' (${Math.round((r.mins[k] ?? 0) * 100)}%)` : "–")])),
    }));
  }

  $("#insightGrid").innerHTML = cards.join("");
  // the selected player's own recovery curve vs the league curve
  if (rp && rp.injury && document.getElementById("chPlayerRec")) {
    const i = rp.injury;
    const avgK = k => { const v = i.returns.map(r => r.mins[k]).filter(x => x != null); return v.length ? Math.round(v.reduce((s, x) => s + x, 0) / v.length * 100) : null; };
    const bucketMain = (() => { const c = {}; i.returns.forEach(r => (c[r.bucket] = (c[r.bucket] || 0) + 1)); return Object.entries(c).sort((a, b) => b[1] - a[1])[0]?.[0] || "medium"; })();
    mk("chPlayerRec", {
      data: { labels: ["1st", "2nd", "3rd", "4th", "5th"].map(s => s + " match back"), datasets: [
        { type: "line", label: rp.name, data: [0, 1, 2, 3, 4].map(avgK), borderColor: C.s1, backgroundColor: C.s1, borderWidth: 2,
          pointRadius: 5, pointHoverRadius: 7, pointBorderColor: "#fff", pointBorderWidth: 2, tension: 0.25, spanGaps: true, endLabel: rp.name },
        { type: "line", label: "League average", data: (curves[bucketMain] || []).map(v => Math.round(v * 100)), borderColor: C.s2, backgroundColor: C.s2,
          borderWidth: 2, pointRadius: 4, pointBorderColor: "#fff", pointBorderWidth: 2, tension: 0.25, endLabel: "League" },
      ] },
      options: { maintainAspectRatio: false, layout: { padding: { right: 70 } }, interaction: { mode: "index", intersect: false },
        scales: { x: axis(""), y: axis("% of normal minutes", { min: 0, max: 150 }) },
        plugins: { tooltip: { callbacks: { label: it => `${it.dataset.label}: ${it.raw ?? "–"}% of normal minutes` } } } },
      plugins: [endLabels],
    });
  }

  // draw after the DOM exists
  dumbbell("chHomeAtt", att, "home_xg", "away_xg", "xG per match");
  dumbbell("chHomeDef", def, "home_xga", "away_xga", "xG conceded per match");
  scatter("chPlayerHA", [
    { label: "Other players", data: ha.filter(p => !mine.has(p.id)).map(pt), color: C.s1, r: 4 },
    { label: "Your squad", data: ha.filter(p => mine.has(p.id)).map(pt), color: C.s2, r: 6, order: 0 },
  ], "Away G+A per 90", "Home G+A per 90", "xy",
    r => `${r.p.name} (${r.p.team_short}) · home ${f2(r.y)} · away ${f2(r.x)}`);
  scatter("chValue", [
    { label: "Other players", data: vm.filter(p => !mine.has(p.id)).map(p => ({ x: p.price, y: p.xp_total, p })), color: C.s1, r: 4 },
    { label: "Your squad", data: vm.filter(p => mine.has(p.id)).map(p => ({ x: p.price, y: p.xp_total, p })), color: C.s2, r: 6, order: 0 },
  ], "Price (" + cur() + "m)", `xP next ${state.gws.length} GWs`, [{ x: pmin, y: a0 + b * pmin }, { x: pmax, y: a0 + b * pmax }],
    r => `${r.p.name} (${r.p.team_short}, ${r.p.pos}) · ${cur()}${r.x.toFixed(1)} · ${f1(r.y)} xP`);
  scatter("chLuck", [
    { label: "Other players", data: lk.filter(p => !mine.has(p.id)).map(p => ({ x: p.xg, y: p.goals, p })), color: C.s1, r: 4 },
    { label: "Your squad", data: lk.filter(p => mine.has(p.id)).map(p => ({ x: p.xg, y: p.goals, p })), color: C.s2, r: 6, order: 0 },
  ], "xG", "Goals", "xy", r => `${r.p.name} (${r.p.team_short}) · ${r.y} G from ${f2(r.x)} xG`);
  mk("chTrend", {
    type: "bar",
    data: { labels: tr.map(s => s.name), datasets: [{ data: tr.map(s => s.trend), backgroundColor: tr.map(s => (s.trend >= 0 ? C.s1 : C.s2)),
      barThickness: 14, borderRadius: { topRight: 4, bottomRight: 4, topLeft: 4, bottomLeft: 4 }, borderSkipped: false }] },
    options: { indexAxis: "y", maintainAspectRatio: false,
      scales: { x: axis("Change in xG difference per match"), y: axis("", { grid: { display: false } }) },
      plugins: { tooltip: { callbacks: { label: it => { const s = tr[it.dataIndex]; return `Last 5: ${f2(s.xgd_recent)} · previous 15: ${f2(s.xgd_before)} · change ${sgn(s.trend)}`; } } } } },
  });
  const lineDs = (key, color, label) => ({
    type: "line", label, data: (curves[key] || []).map(v => Math.round(v * 100)), borderColor: color, backgroundColor: color,
    borderWidth: 2, pointRadius: 4, pointHoverRadius: 6, pointBorderColor: "#fff", pointBorderWidth: 2, tension: 0.25, endLabel: label.split(" ")[0],
  });
  mk("chRecovery", {
    data: { labels: ["1st", "2nd", "3rd", "4th", "5th"].map(s => s + " match back"),
      datasets: [lineDs("short", C.s1, "Short"), lineDs("medium", C.or, "Medium"), lineDs("long", C.s3, "Long")] },
    options: { maintainAspectRatio: false, layout: { padding: { right: 60 } },
      interaction: { mode: "index", intersect: false },
      scales: { x: axis(""), y: axis("% of normal minutes", { min: 30, max: 100 }) },
      plugins: { tooltip: { callbacks: { label: it => `${it.dataset.label}: ${it.raw}% of normal minutes` } } } },
    plugins: [endLabels],
  });
}

$$('.tabs button[data-tab="insights"]').forEach(b => b.addEventListener("click", () => {
  if (!insightData) loadInsights(); else renderInsights();
}));
["#iScope", "#iPos", "#iTeam", "#iPrice", "#iMins"].forEach(s => ["change"].forEach(ev => $(s).addEventListener(ev, renderInsights)));
["#iPrice", "#iMins"].forEach(s => $(s).addEventListener("input", renderInsights));
$("#iSearch").addEventListener("change", () => {
  const p = pickedPlayer();
  if (p) recoveryPick = p.id;
  renderInsights();
});
$("#iReset").addEventListener("click", () => {
  $("#iScope").value = ""; $("#iPos").value = ""; $("#iTeam").value = "";
  $("#iPrice").value = 16; $("#iMins").value = 0; $("#iSearch").value = "";
  recoveryPick = null; highlightId = null;
  renderInsights();
});
document.addEventListener("click", e => {
  const tr = e.target.closest("#recTable tr[data-rec]");
  if (!tr) return;
  recoveryPick = +tr.dataset.rec;
  const keep = window.scrollY;
  renderInsights();
  window.scrollTo(0, keep);
  document.getElementById("chPlayerRec")?.closest(".ichart")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
});
