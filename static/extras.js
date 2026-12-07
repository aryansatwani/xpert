/* Live, Prices, Top 10k, Team News (predicted line-ups, injuries, suspensions, articles), Best XI,
   and the captaincy card on My Team. Chart palette: blue/magenta validated pair. */
let eliteData = null, newsData = null, bestData = null, liveData = null;
const leagueIdNow = () => state.league?.league.id || $("#leagueId").value.trim() || $("#leagueSel").value || "";
const mineIds = () => new Set((state.team?.squad || []).map(p => p.id));
const tile = (k, v, cls = "") => `<div class="tile ${cls}"><div class="k">${k}</div><div class="v">${v}</div></div>`;
const POSN = { 1: "GKP", 2: "DEF", 3: "MID", 4: "FWD" };

/* =============================== LIVE */
async function loadLive() {
  const id = $("#teamId").value.trim();
  status("Fetching live scores…", "load");
  try {
    liveData = await api(`/api/live?x=1${id ? "&entry=" + id : ""}${leagueIdNow() ? "&league=" + leagueIdNow() : ""}`);
    status(); renderLive();
  } catch (e) { status(e.message, "error"); }
}
function renderLive() {
  const L = liveData; if (!L) return;
  const me = L.me;
  const fx = L.fixtures.map(f => `<span class="chip">${esc(f.h)} ${f.started ? `${f.hs ?? 0}–${f.as ?? 0}` : "v"} ${esc(f.a)} <span class="muted">${f.finished ? "FT" : f.started ? f.minutes + "'" : ""}${f.started && !f.bonus_confirmed ? " · bonus prov." : ""}</span></span>`).join(" ");
  $("#liveBody").innerHTML = `
    <div class="tiles">
      ${me ? tile(`GW${L.gw} live points`, me.live_points, "accent") + tile("Official so far", me.official_points) + tile("Live total", me.total_before + me.live_points) : ""}
      ${tile("GW average", L.average ?? "–")}
      ${me?.chip ? tile("Chip", esc(me.chip)) : ""}
    </div>
    <div class="card"><div class="card-h"><h3>Fixtures</h3></div><div class="chips">${fx}</div></div>
    ${me ? `<div class="card"><div class="card-h"><h3>Your team live</h3><span class="muted">Auto-subs applied once a starter's match is over with 0 minutes</span></div>
      <div class="scroll"><table class="tbl"><thead><tr><th>Player</th><th>Status</th><th class="num">Mins</th><th class="num">Pts</th><th class="num">Bonus</th><th class="num">BPS</th><th class="num">DefCon</th><th class="num">xGI</th><th class="num">Counted</th></tr></thead><tbody>
      ${me.players.sort((a, b) => a.slot - b.slot).map(p => `<tr class="${p.counted ? "" : "muted"}">
        <td><span class="pos">${POSN[p.pos] || ""}</span> <span class="pname">${esc(p.name)}</span> <span class="muted">${esc(p.team)}</span>${p.is_captain ? ' <span class="badge v-HOLD">C</span>' : ""}${p.subbed_in ? ' <span class="badge v-IN">SUB IN</span>' : ""}</td>
        <td>${esc(p.status)}</td><td class="num">${p.minutes}</td><td class="num"><b>${p.live_points}</b></td>
        <td class="num">${p.bonus ? p.bonus : p.prov_bonus ? `<span title="provisional">${p.prov_bonus}*</span>` : "–"}</td><td class="num">${p.bps}</td>
        <td class="num ${p.dc_hit ? "posv" : ""}">${p.dc_threshold ? `${p.dc}/${p.dc_threshold}` : "–"}</td><td class="num">${f2(p.xgi)}</td>
        <td class="num">${p.counted ? "×" + p.multiplier : "bench"}</td></tr>`).join("")}</tbody></table></div>
      <p class="muted">* provisional bonus from live BPS. DefCon shows contributions vs the 2-point threshold (green = reached).</p></div>` : `<p class="muted">${esc(L.me_error || "Enter your Team ID to see your live points.")}</p>`}
    ${L.league ? `<div class="card"><div class="card-h"><h3>Live mini-league · ${esc(L.league.name)}</h3><span class="muted">Ranked by live total</span></div>
      <div class="scroll"><table class="tbl"><thead><tr><th>#</th><th>Move</th><th>Team</th><th class="num">GW live</th><th class="num">Live total</th><th>Captain</th><th>Chip</th><th class="num">Played</th></tr></thead><tbody>
      ${L.league.table.map(t => `<tr class="${t.is_me ? "me" : ""}"><td>${t.live_rank}</td><td class="${t.move > 0 ? "posv" : t.move < 0 ? "neg" : "muted"}">${t.move > 0 ? "▲" + t.move : t.move < 0 ? "▼" + -t.move : "–"}</td>
        <td><span class="pname">${esc(t.team)}</span><br><span class="muted">${esc(t.manager)}</span></td><td class="num"><b>${t.live_gw}</b></td><td class="num">${t.live_total}</td>
        <td>${esc(t.captain ?? "–")}</td><td>${t.chip ? `<span class="badge v-WATCH">${esc(t.chip)}</span>` : ""}</td><td class="num">${t.played}/11</td></tr>`).join("")}</tbody></table></div></div>` : ""}
    <div class="grid-2">
      <div class="card"><div class="card-h"><h3>Bonus race (top BPS)</h3></div><table class="tbl mini"><thead><tr><th>Player</th><th class="num">BPS</th><th class="num">Bonus</th></tr></thead><tbody>
        ${L.top_bps.map(p => `<tr><td>${esc(p.name)} <span class="muted">${esc(p.team)}</span></td><td class="num">${p.bps}</td><td class="num">${p.bonus || (p.prov_bonus ? p.prov_bonus + "*" : "–")}</td></tr>`).join("")}</tbody></table></div>
      <div class="card"><div class="card-h"><h3>Defensive contributions reached</h3></div><table class="tbl mini"><thead><tr><th>Player</th><th class="num">DefCon</th><th class="num">Needed</th></tr></thead><tbody>
        ${L.dc_hits.map(p => `<tr><td>${esc(p.name)} <span class="muted">${esc(p.team)}</span></td><td class="num">${p.dc}</td><td class="num">${p.dc_threshold}</td></tr>`).join("") || '<tr><td colspan="3" class="muted">None yet</td></tr>'}</tbody></table></div>
    </div>`;
}
$("#liveRefresh").addEventListener("click", loadLive);

/* =============================== PRICES */
function renderPrices() {
  if (!state.players.length) return;
  const mine = mineIds();
  const recs = new Set((state.team?.scenarios || []).flatMap(s => s.in));
  const scope = $("#prScope").value, pos = $("#prPos").value;
  const ps = state.players.filter(p => p.price_trend && (!pos || p.pos === pos)
    && (scope !== "mine" || mine.has(p.id)) && (scope !== "recs" || recs.has(p.id)));
  const risers = ps.filter(p => p.price_trend.pct > 0).sort((a, b) => b.price_trend.pct - a.price_trend.pct);
  const fallers = ps.filter(p => p.price_trend.pct < 0).sort((a, b) => a.price_trend.pct - b.price_trend.pct);
  const soon = d => ps.filter(p => p.price_trend.direction === d && p.price_trend.eta != null && p.price_trend.eta <= 1);
  const myFall = state.players.filter(p => mine.has(p.id) && p.price_trend?.direction === "fall");
  const recRise = state.players.filter(p => recs.has(p.id) && p.price_trend?.direction === "rise");
  const chartRows = [...risers.slice(0, 12), ...fallers.slice(0, 12).reverse()];
  const bar = v => `<div class="bar-track"><div class="bar-fill" style="${v >= 0 ? `left:50%;width:${Math.min(50, v / 2)}%;background:#2a78d6` : `right:50%;width:${Math.min(50, -v / 2)}%;background:#e90052`}"></div><div style="position:absolute;left:50%;top:-2px;bottom:-2px;width:1px;background:#c9bccb"></div></div>`;
  $("#pricesBody").innerHTML = `
    <div class="tiles">${tile("Rising by tomorrow", soon("rise").length)}${tile("Falling by tomorrow", soon("fall").length, soon("fall").length ? "accent" : "")}
      ${tile("Your players at risk of a drop", myFall.length, myFall.length ? "accent" : "")}${tile("Your targets about to rise", recRise.length)}</div>
    <div class="banner"><b>What to do:</b> ${[
      myFall.length ? `If you plan to sell ${myFall.map(p => `<b style="color:#fff">${esc(p.name)}</b> (${esc(p.price_trend.label.toLowerCase())})`).join(", ")}, do it before the drop to keep £0.1m.` : "None of your players is close to a price drop.",
      recRise.length ? `Recommended targets rising: ${recRise.map(p => `<b style="color:#fff">${esc(p.name)}</b> (${esc(p.price_trend.label.toLowerCase())})`).join(", ")}. Buying early locks in the lower price, but only if you'd make the move anyway.` : "",
      "Don't chase rises alone: £0.1m is rarely worth a worse transfer.",
    ].filter(Boolean).join(" ")}</div>
    <div class="ichart" style="margin-bottom:16px"><h3>Closest to a price change</h3><div class="sub">Progress to the next change: right = rise (blue), left = fall (magenta); ±100% = change due.</div>
        <div class="legend"><span><i style="background:#2a78d6"></i>Rising</span><span><i style="background:#e90052"></i>Falling</span></div>
        <div class="plot tall"><canvas id="chPrices" role="img" aria-label="Price change progress"></canvas></div></div>
    <div>
      <div class="card"><div class="card-h"><h3>Price watch</h3><span class="muted">${ps.length} players · sorted by how close they are to a change</span></div>
        <div class="scroll" style="max-height:620px;overflow:auto"><table class="tbl mini"><thead><tr><th>Player</th><th class="num">£</th><th class="num">Own%</th><th>Progress</th><th class="num">%</th><th>Next 3 updates</th><th>Forecast</th><th class="num">Net transfers GW</th></tr></thead><tbody>
        ${[...ps].sort((a, b) => Math.abs(b.price_trend.pct) - Math.abs(a.price_trend.pct)).slice(0, 120).map(p => `<tr>
          <td><span class="pname">${esc(p.name)}</span> <span class="muted">${esc(p.team_short)}</span>${mine.has(p.id) ? ' <span class="badge v-IN">YOURS</span>' : ""}</td>
          <td class="num">${p.price.toFixed(1)}</td><td class="num">${f1(p.own)}</td><td>${bar(p.price_trend.pct)}</td><td class="num">${f1(p.price_trend.pct)}</td>
          <td class="muted">${p.price_trend.projections.map(x => f1(x.pct)).join(" → ")}</td>
          <td><span class="badge ${p.price_trend.direction === "rise" ? "v-IN" : p.price_trend.direction === "fall" ? "v-SELL" : "v-BENCH"}">${esc(p.price_trend.label)}</span></td>
          <td class="num">${p.price_trend.net_transfers_gw.toLocaleString()}</td></tr>`).join("")}</tbody></table></div></div>
    </div>`;
  mk("chPrices", {
    type: "bar",
    data: { labels: chartRows.map(p => `${p.name} (${p.team_short})`), datasets: [{ data: chartRows.map(p => p.price_trend.pct),
      backgroundColor: chartRows.map(p => (p.price_trend.pct >= 0 ? "#2a78d6" : "#e90052")), barThickness: 12, borderRadius: 4, borderSkipped: false }] },
    options: { indexAxis: "y", maintainAspectRatio: false, scales: { x: axis("Progress to next price change (%)", { min: -100, max: 100 }), y: axis("", { grid: { display: false } }) },
      plugins: { tooltip: { callbacks: { label: it => { const p = chartRows[it.dataIndex]; return `${f1(p.price_trend.pct)}% · ${p.price_trend.label} · next: ${p.price_trend.projections.map(x => f1(x.pct)).join(" → ")}`; } } } } },
  });
}
["#prScope", "#prPos"].forEach(s => $(s).addEventListener("change", renderPrices));
$$('.tabs button[data-tab="prices"]').forEach(b => b.addEventListener("click", renderPrices));

/* =============================== TOP 10K & EXPERTS */
async function loadElite() {
  status("Sampling the top 10k (first run fetches ~2,000 team sheets, about a minute)…", "load");
  try {
    eliteData = await api("/api/elite");
    if (typeof provenData !== "undefined" && provenData?.summary) eliteData.proven = provenData.summary;
    status(); renderElite();
  } catch (e) { status(e.message, "error"); }
}
function renderElite() {
  const E = eliteData; if (!E) return;
  if (E.error) { $("#eliteBody").innerHTML = `<p class="muted">${esc(E.error)}</p>`; return; }
  const ucl = E.comp === "ucl";
  const seg = $("#elSeg")?.value || (ucl ? "top1k" : "top10k");
  const S = E[seg] || E.top10k;
  const mine = mineIds();
  const nm = id => state.byId[id]?.name ?? id;
  const threats = S.eo.filter(r => !mine.has(r.id) && r.eo >= 25).slice(0, 8);
  const diffs = [...mine].map(id => ({ id, eo: S.eo_map[id] || 0 })).filter(x => x.eo < 10).sort((a, b) => a.eo - b.eo);
  const tbl = (rows, k = "pct") => `<table class="tbl mini"><tbody>${rows.map(r => `<tr><td>${esc(r.name)}${mine.has(r.id) ? ' <span class="badge v-IN">YOURS</span>' : ""}</td><td class="num"><b>${r[k]}%</b></td></tr>`).join("")}</tbody></table>`;
  const tx = S.template_xi.map(i => state.byId[i]).filter(Boolean);
  const tb = S.template_squad.filter(i => !S.template_xi.includes(i)).map(i => state.byId[i]).filter(Boolean);
  const cfgExperts = E.experts || [];
  $("#eliteBody").innerHTML = `
    <div class="filters card">
      <select id="elSeg">${ucl ? "" : `<option value="proven" ${seg === "proven" ? "selected" : ""} ${E.proven ? "" : "disabled"}>Proven managers (${E.proven ? E.proven.managers : "screening…"})</option><option value="top10k" ${seg === "top10k" ? "selected" : ""}>Top 10k (sample of ${E.top10k?.managers ?? 0})</option>`}<option value="top1k" ${seg === "top1k" ? "selected" : ""}>Top 1k (all ${E.top1k?.managers ?? 0})</option><option value="top100" ${seg === "top100" ? "selected" : ""}>Top 100</option></select>
      <span class="muted">${esc(E.sample_note)}</span>
    </div>
    <div class="tiles">${tile(ucl ? "Avg total points" : "Avg GW points", S.avg_points ?? "–")}${ucl ? "" : tile("Avg team value", cur() + S.avg_value + "m") + tile("Avg in the bank", cur() + S.avg_bank + "m")}
      ${ucl ? "" : tile("Avg transfers", S.avg_transfers ?? "–") + tile("Took a hit", (S.hit_takers_pct ?? "–") + "%") + tile("Rolled transfer", (S.rolled_pct ?? "–") + "%")}</div>
    ${seg === "proven" ? `<p class="muted">Proven = in the top 10k sample now and ${esc(provenData?.rule || "a repeat record")}: managers who've done it before, not just had a lucky start.</p>` : ""}
    <div class="banner"><b>Your exposure vs ${{ top100: "the top 100", top1k: "the top 1k", proven: "proven managers" }[seg] || "the top 10k"}:</b> ${threats.length ? `you don't own ${threats.map(t => `<b style="color:#fff">${esc(t.name)}</b> (${t.eo}% EO)`).join(", ")}. Every point they score is ground you lose.` : "you own all their big picks."}
      ${diffs.length ? ` Your differentials: ${diffs.slice(0, 5).map(d => `${esc(nm(d.id))} (${d.eo}%)`).join(", ")}.` : ""}</div>
    ${(() => {
      // differentials: strong projections that the selected top group mostly doesn't own
      const pool = state.players.filter(p => p.status === "a" && (p.p_start ?? 1) >= 0.6 && (S.own_map[p.id] ?? 0) < 10)
        .sort((a, b) => b.xp_weighted - a.xp_weighted);
      const byPos = pos => pool.filter(p => p.pos === pos).slice(0, pos === "GKP" ? 2 : 4);
      const pick = ["GKP", "DEF", "MID", "FWD"].flatMap(byPos);
      const grp = { top100: "top 100", top1k: "top 1k", proven: "proven managers" }[seg] || "top 10k";
      return `<div class="card"><div class="card-h"><h3>Differentials vs the ${grp}</h3>
        <span class="muted">Best projected players over the next ${state.gws.length} ${state.comp === "ucl" ? "matchdays" : "gameweeks"} that fewer than 10% of the ${grp} own. If they haul, you gain on almost everyone above you.</span></div>
        <div class="scroll"><table class="tbl mini"><thead><tr><th>Player</th><th class="num">${cur()}</th><th class="num">xP next</th><th class="num">xP horizon</th><th class="num">Owned by ${grp}</th><th class="num">Owned overall</th><th>Next 3</th></tr></thead><tbody>
        ${pick.map(p => `<tr class="${mine.has(p.id) ? "me" : ""}"><td><span class="pos">${p.pos}</span> <span class="pname">${esc(p.name)}</span> <span class="muted">${esc(p.team_short)}</span>${mine.has(p.id) ? ' <span class="badge v-IN">YOURS</span>' : ""}</td>
          <td class="num">${p.price.toFixed(1)}</td><td class="num">${f2(p.xp_next)}</td><td class="num"><b>${f1(p.xp_total)}</b></td>
          <td class="num">${f1(S.own_map[p.id] ?? 0)}%</td><td class="num">${f1(p.own)}%</td>
          <td>${[0, 1, 2].map(i => gwFixtures(p, i, p.pos === "GKP" || p.pos === "DEF" ? "def" : "att")).join(" ")}</td></tr>`).join("")}
        </tbody></table></div></div>`;
    })()}
    <div class="grid-2">
      <div class="ichart"><h3>Captaincy</h3><div class="sub">Share of managers captaining each player at the GW${E.gw} deadline.</div>
        <div class="plot"><canvas id="chEliteCap" role="img" aria-label="Captaincy shares"></canvas></div></div>
      <div class="card"><div class="card-h"><h3>Template team</h3><span class="muted">Most-owned XI (bench below)</span></div><div class="pitch">${pitch(tx, tb, { xpFor: p => `${S.own_map[p.id] ?? 0}% owned` })}</div></div>
    </div>
    <div class="grid-2">
      ${ucl ? `<div class="card"><div class="card-h"><h3>Most owned</h3><span class="muted">% of top managers starting each player</span></div>${tbl(S.ownership.slice(0, 15))}</div><div class="card"><div class="card-h"><h3>Transfers</h3></div><p class="muted">UEFA doesn't publish other managers' individual transfers, so this view shows ownership instead.</p></div>`
      : `<div class="card"><div class="card-h"><h3>Transfers in</h3><span class="muted">% of managers who made the move</span></div>${tbl(S.transfers_in)}</div>
      <div class="card"><div class="card-h"><h3>Transfers out</h3></div>${tbl(S.transfers_out)}</div>`}
    </div>
    <div class="grid-2">
      <div class="card"><div class="card-h"><h3>Effective ownership</h3><span class="muted">Captain counts double</span></div>${tbl(S.eo.slice(0, 25), "eo")}</div>
      <div class="card"><div class="card-h"><h3>Chips played in GW${E.gw}</h3></div>
        <table class="tbl mini"><tbody>${Object.entries(S.chips).map(([k, v]) => `<tr><td>${esc({ wildcard: "Wildcard", freehit: "Free Hit", bboost: "Bench Boost", "3xc": "Triple Captain" }[k] || k)}</td><td class="num"><b>${v}%</b></td></tr>`).join("") || '<tr><td class="muted">No chips</td></tr>'}</tbody></table>
        ${ucl ? "" : `<div class="section-h">Everyone (all FPL managers)</div>
        <p class="muted">Average ${E.overall.average} · highest ${E.overall.highest} · most captained ${esc(E.overall.most_captained ?? "–")} · most transferred in ${esc(E.overall.most_transferred_in ?? "–")}<br>
        Chips played: ${Object.entries(E.overall.chip_plays || {}).map(([k, v]) => `${k} ${v.toLocaleString()}`).join(" · ")}</p>`}</div>
    </div>
    <div class="card" ${ucl ? "hidden" : ""}><div class="card-h"><h3>Experts</h3><span class="muted">Add any FPL team IDs you want to follow (content creators, friends, rivals)</span></div>
      ${cfgExperts.length ? `<div class="scroll"><table class="tbl mini"><thead><tr><th>Name</th><th class="num">Overall rank</th><th class="num">GW pts</th><th>Captain</th><th>Chip</th><th>In</th><th>Out</th><th class="num">Hit</th><th></th></tr></thead><tbody>
        ${cfgExperts.map(x => x.error ? `<tr><td>${esc(x.name)}</td><td colspan="8" class="muted">ID ${x.id} not found</td></tr>` : `<tr><td class="pname">${esc(x.name)}</td><td class="num">${x.overall_rank?.toLocaleString() ?? "–"}</td><td class="num">${x.gw_points}</td>
          <td>${esc(x.captain ?? "–")}</td><td>${x.chip ? `<span class="badge v-WATCH">${esc(x.chip)}</span>` : ""}</td><td class="posv">${esc(x.in.join(", ") || "–")}</td><td class="neg">${esc(x.out.join(", ") || "–")}</td>
          <td class="num">${x.hit ? "−" + x.hit : ""}</td><td><button class="mini-btn" data-rmexpert="${x.id}">Remove</button></td></tr>`).join("")}</tbody></table></div>` : '<p class="muted">No experts added yet.</p>'}
      <div class="filters" style="margin-top:8px"><input id="exName" placeholder="Name (e.g. FPL Focal)"><input id="exId" placeholder="FPL team ID" inputmode="numeric"><button class="mini-btn on lock" id="exAdd">Add expert</button>
        <span class="muted">Find a team ID in the URL of their FPL points page.</span></div>
    </div>`;
  mk("chEliteCap", {
    type: "bar",
    data: { labels: S.captaincy.map(c => c.name), datasets: [{ data: S.captaincy.map(c => c.pct), backgroundColor: "#2a78d6", barThickness: 14, borderRadius: 4, borderSkipped: false }] },
    options: { indexAxis: "y", maintainAspectRatio: false, scales: { x: axis("% of managers", { beginAtZero: true }), y: axis("", { grid: { display: false } }) },
      plugins: { tooltip: { callbacks: { label: it => `${it.raw}% captained` } } } },
  });
}
document.addEventListener("change", e => { if (e.target.id === "elSeg") renderElite(); });
document.addEventListener("click", async e => {
  if (e.target.id === "exAdd") {
    const name = $("#exName").value.trim(), id = $("#exId").value.trim();
    if (!/^\d+$/.test(id)) return status("Expert team ID must be a number.", "error");
    const cfg = await fetch("/api/config").then(r => r.json()).catch(() => ({}));
    const experts = (cfg.experts || []).filter(x => String(x.id) !== id).concat([{ name: name || `Team ${id}`, id: +id }]);
    await fetch("/api/config", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ experts }) });
    loadElite();
  }
  if (e.target.dataset?.rmexpert) {
    const cfg = await fetch("/api/config").then(r => r.json()).catch(() => ({}));
    const experts = (cfg.experts || []).filter(x => String(x.id) !== e.target.dataset.rmexpert);
    await fetch("/api/config", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ experts }) });
    loadElite();
  }
});

/* =============================== TEAM NEWS: predicted line-ups, injuries, suspensions, articles */
async function loadNews() {
  status("Gathering team news…", "load");
  try { newsData = await api(`/api/news?${q()}`); status(); renderNews(); } catch (e) { status(e.message, "error"); }
}
function renderNews() {
  const N = newsData; if (!N) return;
  const mine = mineIds();
  const teamSel = $("#nwTeam")?.value || (state.team?.squad?.[0]?.team_short ?? Object.values(state.teams)[0]?.short);
  const scope = $("#nwScope")?.value || "owned";
  const inj = N.injuries.filter(i => scope === "all" || (scope === "mine" ? mine.has(i.id) : i.own >= 2 || mine.has(i.id)));
  // predicted XI: likeliest starters by position from start probability (availability included)
  const squad = state.players.filter(p => p.team_short === teamSel);
  const byP = pos => squad.filter(p => p.pos === pos).sort((a, b) => b.p_start - a.p_start);
  const gk = byP("GKP").slice(0, 1);
  const out = [...byP("DEF"), ...byP("MID"), ...byP("FWD")].sort((a, b) => b.p_start - a.p_start);
  const need = [...byP("DEF").slice(0, 3), ...byP("MID").slice(0, 2), ...byP("FWD").slice(0, 1)];
  const xi = [...gk, ...need];
  for (const p of out) { if (xi.length >= 11) break; if (!xi.includes(p)) xi.push(p); }
  const doubts = squad.filter(p => !xi.includes(p) && (p.p_start >= 0.15 || p.status !== "a")).sort((a, b) => b.p_start - a.p_start);
  const nf = (squad[0]?.fixtures || [])[0] || [];
  const rotation = xi.filter(p => (p.fixtures[0] || []).some(f => f.min_mult != null && f.min_mult < 0.9));
  $("#newsBody").innerHTML = `
    <div class="filters card">
      <label>Club <select id="nwTeam">${Object.values(state.teams).sort((a, b) => a.name.localeCompare(b.name)).map(t => `<option value="${t.short}" ${t.short === teamSel ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select></label>
      <label>Injury list <select id="nwScope"><option value="owned" ${scope === "owned" ? "selected" : ""}>Owned by 2%+ or mine</option><option value="mine" ${scope === "mine" ? "selected" : ""}>My squad</option><option value="all" ${scope === "all" ? "selected" : ""}>Everyone</option></select></label>
      <span class="muted">Sources: official FPL news, FotMob injury list, ${Object.entries(N.sources).map(([k, v]) => `${k} (${v} articles)`).join(", ")}. Reddit blocks automated access, so it isn't used.</span>
    </div>
    <div class="grid-2">
      <div class="card"><div class="card-h"><h3>Predicted line-up · ${esc(state.teams[Object.keys(state.teams).find(k => state.teams[k].short === teamSel)]?.name ?? teamSel)}</h3>
        <span class="muted">Next: ${nf.map(f => `${esc(f.opp.toUpperCase())} (${f.home ? "H" : "A"})`).join(", ") || "blank"}</span></div>
        <div class="pitch">${pitch(xi, doubts.slice(0, 5), { xpFor: p => `${Math.round(p.p_start * 100)}% start · ${f1(p.exp_mins)}'` })}</div>
        <p class="muted">Start % = recent starts weighted to the latest games × FPL availability. Bench row = next most likely / doubts.
        ${rotation.length ? `<br><b>Rotation risk:</b> ${rotation.map(p => esc(p.name)).join(", ")} (midweek game or heavy load around this fixture).` : ""}</p></div>
      <div class="card"><div class="card-h"><h3>Suspension watch</h3><span class="muted">Yellow-card bans</span></div>
        ${N.suspensions.length ? `<table class="tbl mini"><thead><tr><th>Player</th><th class="num">Yellows</th><th>Status</th><th>Ban</th></tr></thead><tbody>${N.suspensions.map(s => `<tr class="${mine.has(s.id) ? "me" : ""}"><td>${esc(s.name)} <span class="muted">${esc(s.team)}</span></td><td class="num">${s.yellows}</td><td>${esc(s.state)}</td><td class="muted">${s.ban_games} match(es) at ${s.limit} before GW${s.deadline_gw}</td></tr>`).join("")}</tbody></table>`
          : '<p class="muted">Nobody is within one booking of a ban. Thresholds: 5 yellows before GW19 → 1 match; 10 before GW32 → 2; 15 → 3.</p>'}
        <div class="section-h">Latest injury &amp; team-news articles</div>
        <div class="tv" style="max-height:330px">${N.articles.map(a => `<div class="news-item"><a href="${esc(a.link)}" target="_blank" rel="noopener">${esc(a.title)}</a><br><span class="muted">${esc(a.source)} · ${esc(a.when ?? "")}</span></div>`).join("") || '<p class="muted">No recent articles.</p>'}</div></div>
    </div>
    <div class="card"><div class="card-h"><h3>Injury &amp; availability tracker</h3><span class="muted">${inj.length} players</span></div>
      <div class="scroll"><table class="tbl mini"><thead><tr><th>Player</th><th>Status</th><th class="num">Chance next GW</th><th>Official news</th><th>Updated</th><th>FotMob return</th><th>Sources</th><th class="num">Own%</th></tr></thead><tbody>
      ${inj.map(i => `<tr class="${mine.has(i.id) ? "me" : ""}"><td><span class="pname">${esc(i.name)}</span> <span class="muted">${esc(i.team)}</span></td>
        <td><span class="badge ${i.status === "Available" ? "v-HOLD" : i.status === "Doubtful" ? "v-WATCH" : "v-SELL"}">${esc(i.status)}</span></td>
        <td class="num">${i.chance_next ?? "–"}${i.chance_next != null ? "%" : ""}</td><td style="white-space:normal;max-width:320px">${esc(i.news || "–")}</td>
        <td class="muted">${esc(i.news_added ?? "")}</td><td>${esc(i.fotmob_return ?? "–")}</td>
        <td style="white-space:normal">${i.articles.map(a => `<a href="${esc(a.link)}" target="_blank" rel="noopener" title="${esc(a.title)}">${esc(a.source)}</a>`).join(", ") || "–"}</td>
        <td class="num">${f1(i.own)}</td></tr>`).join("")}</tbody></table></div></div>`;
}
document.addEventListener("change", e => { if (e.target.id === "nwTeam" || e.target.id === "nwScope") renderNews(); });

/* =============================== BEST XI */
async function loadBest() {
  status("Solving the best possible XI for each upcoming gameweek…", "load");
  try { bestData = await api(`/api/bestxi?${q()}`); status(); renderBest(); } catch (e) { status(e.message, "error"); }
}
function renderBest() {
  const B = bestData; if (!B) return;
  const gw = +($("#bxGw")?.value || B.projected[0]?.gw);
  const w = B.projected.find(x => x.gw === gw) || B.projected[0];
  const P = id => state.byId[id];
  const lastDream = [...B.dream].reverse();
  $("#bestxiBody").innerHTML = `
    <div class="filters card"><label>Gameweek <select id="bxGw">${B.projected.map(x => `<option value="${x.gw}" ${x.gw === gw ? "selected" : ""}>GW${x.gw}</option>`).join("")}</select></label>
      <span class="muted">Best possible squad on a £100m budget for that single week (any players, 3 per club), by projected points. Useful as a Free Hit or wildcard reference.</span></div>
    <div class="grid-2">
      <div class="card"><div class="card-h"><h3>Projected best XI · GW${w.gw}</h3><span class="muted">${f1(w.xp)} xP incl. captain · squad ${cur()}${w.cost}m</span></div>
        <div class="pitch">${pitch(w.xi.map(P).filter(Boolean), w.bench.map(P).filter(Boolean), { captain: w.captain, xpFor: p => `${f1(w.xp_by_id[p.id])} xP` })}</div></div>
      <div class="card"><div class="card-h"><h3>Dream Teams (actual)</h3><span class="muted">Official FPL team of the week</span></div>
        <div class="tv" style="max-height:620px">${lastDream.map(d => `<div class="section-h">GW${d.gw} · ${d.points} pts</div><p style="margin:2px 0">${d.team.map(x => `${esc(P(x.element)?.name ?? x.element)} <b>${x.points}</b>`).join(" · ")}</p>`).join("") || '<p class="muted">No finished gameweeks.</p>'}</div></div>
    </div>`;
}
document.addEventListener("change", e => { if (e.target.id === "bxGw") renderBest(); });

/* =============================== captaincy card on My Team */
function renderCaptains() {
  const t = state.team; if (!t || !$("#teamBody")) return;
  let box = $("#capCard");
  if (!box) { box = document.createElement("div"); box.id = "capCard"; box.className = "card"; $("#teamBody").insertBefore(box, $("#teamBody").children[1]); }
  const eo10 = eliteData?.top10k?.eo_map || {};
  const opts = [...t.squad].filter(p => p.slot <= 11).sort((a, b) => b.xp_next - a.xp_next).slice(0, 5);
  box.innerHTML = `<div class="card-h"><h3>Captain picks · GW${state.gws[0]}</h3><span class="muted">Highest xP in the line-up below. Use the Planner to try your own transfers and see captaincy change.</span></div>
    <table class="tbl mini"><thead><tr><th>#</th><th>Player</th><th>Fixture</th><th class="num">xP</th><th class="num">Start %</th><th class="num">League EO</th><th class="num">Top-10k EO</th><th>Note</th></tr></thead><tbody>
    ${opts.map((p, k) => `<tr class="${k === 0 ? "me" : ""}"><td>${k + 1}</td><td class="pname">${esc(p.name)} <span class="muted">${esc(p.team_short)}</span></td>
      <td>${gwFixtures(p, 0, "att")}</td><td class="num"><b>${f2(p.xp_next)}</b></td><td class="num">${Math.round((p.p_start ?? 0) * 100)}%</td>
      <td class="num">${state.eo[p.id] != null ? state.eo[p.id] + "%" : "–"}</td><td class="num">${eo10[p.id] != null ? eo10[p.id] + "%" : "–"}</td>
      <td class="muted">${k === 0 ? "Best projected" : (eo10[p.id] ?? 100) < 15 && p.xp_next >= opts[0].xp_next * 0.85 ? "Differential captain" : ""}</td></tr>`).join("")}</tbody></table>`;
}

/* =============================== lazy tab loading */
const LAZY = { live: () => loadLive(), elite: () => (eliteData ? renderElite() : loadElite()), news: () => (newsData ? renderNews() : loadNews()), bestxi: () => (bestData ? renderBest() : loadBest()) };
Object.entries(LAZY).forEach(([tab, fn]) => $$(`.tabs button[data-tab="${tab}"]`).forEach(b => b.addEventListener("click", fn)));
