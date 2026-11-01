/* UCL squad builder, the Track record tab (both games) and the UCL live view. */
let trackData = null;
const SB = { ids: [], bank: 0, ft: 2, filter: "", pos: "" };

/* =============================== UCL squad builder */
function openSquadBuilder(ids, message) {
  const cfg = state.uclCfg || {};
  SB.ids = [...(ids && ids.length ? ids : cfg.squad || [])].filter(i => state.byId[i]);
  SB.ft = cfg.ft ?? 2;
  $("#teamEmpty").hidden = true; $("#teamBody").hidden = true;
  $("#squadBuilder").hidden = false;
  SB.message = message || "";
  renderSquadBuilder();
  $('.tabs button[data-tab="team"]').click();
}
function sbStats() {
  const ps = SB.ids.map(i => state.byId[i]);
  const cnt = { GKP: 0, DEF: 0, MID: 0, FWD: 0 }, clubs = {};
  ps.forEach(p => { cnt[p.pos]++; clubs[p.team_short] = (clubs[p.team_short] || 0) + 1; });
  const spent = ps.reduce((s, p) => s + p.price, 0);
  const budget = state.rules?.budget ?? 100;
  return { ps, cnt, clubs, spent, left: budget - spent, budget };
}
function renderSquadBuilder() {
  const { ps, cnt, clubs, spent, left, budget } = sbStats();
  const need = { GKP: 2, DEF: 5, MID: 5, FWD: 3 };
  const limit = state.rules?.team_limit ?? 3;
  const errs = [];
  Object.entries(need).forEach(([k, n]) => { if (cnt[k] !== n) errs.push(`${cnt[k]}/${n} ${k}`); });
  Object.entries(clubs).forEach(([c, n]) => { if (n > limit) errs.push(`${n} from ${c} (max ${limit})`); });
  if (left < -0.001) errs.push(`over budget by €${(-left).toFixed(1)}m`);
  const q = SB.filter.toLowerCase();
  const pool = state.players.filter(p => !SB.ids.includes(p.id) && (!SB.pos || p.pos === SB.pos) && p.status !== "u"
    && (!q || p.name.toLowerCase().includes(q) || (p.team_name || "").toLowerCase().includes(q) || p.team_short.toLowerCase() === q))
    .sort((a, b) => b.xp_weighted - a.xp_weighted).slice(0, 60);
  $("#squadBuilder").innerHTML = `
    <div class="card"><div class="card-h"><h3>Your UCL Fantasy squad</h3>
      <span class="muted">UEFA only shows your team inside their app, so enter it here once. It's saved to your account.</span></div>
      ${SB.message ? `<div class="banner" style="margin-bottom:10px">${esc(SB.message)}</div>` : ""}
      <div class="tiles">
        <div class="tile"><div class="k">Players</div><div class="v">${SB.ids.length}/15</div></div>
        <div class="tile"><div class="k">Squad cost</div><div class="v">€${spent.toFixed(1)}m</div></div>
        <div class="tile ${left < 0 ? "accent" : ""}"><div class="k">In the bank</div><div class="v">€${left.toFixed(1)}m</div></div>
        <div class="tile"><div class="k">Free transfers</div><div class="v"><input id="sbFt" type="number" min="0" max="5" value="${SB.ft}" style="width:60px;font:inherit;font-size:22px;border:0;background:transparent;color:#fff"></div></div>
      </div>
      ${errs.length ? `<div class="plerr">${errs.map(esc).join(" · ")}</div>` : '<div class="banner">Squad is valid — save it to get recommendations.</div>'}
      <div class="grid-2">
        <div>
          ${["GKP", "DEF", "MID", "FWD"].map(pos => `<div class="section-h">${pos} (${cnt[pos]}/${need[pos]})</div>
            ${ps.filter(p => p.pos === pos).map(p => `<div class="plsug"><span><b>${esc(p.name)}</b> <span class="muted">${esc(p.team_short)} · €${p.price.toFixed(1)} · ${f1(p.xp_next)} xP next</span></span>
              <button class="mini-btn" data-sbrm="${p.id}">Remove</button></div>`).join("") || '<p class="muted">None yet</p>'}`).join("")}
          <div style="display:flex;gap:8px;margin-top:12px"><button class="btn btn-primary" id="sbSave" ${errs.length ? "disabled" : ""}>Save squad</button>
            ${state.uclCfg?.squad?.length === 15 ? '<button class="btn" id="sbCancel" style="background:#efe7f0;color:var(--purple)">Cancel</button>' : ""}</div>
        </div>
        <div>
          <div class="filters" style="margin-bottom:8px">
            <input id="sbSearch" placeholder="Search player or club" value="${esc(SB.filter)}">
            <select id="sbPos"><option value="">All</option>${["GKP", "DEF", "MID", "FWD"].map(p => `<option ${SB.pos === p ? "selected" : ""}>${p}</option>`).join("")}</select>
          </div>
          <div class="tv" style="max-height:640px"><table class="tbl mini"><thead><tr><th>Player</th><th class="num">€</th><th class="num">Own%</th><th class="num">xP next</th><th class="num">xP ${state.gws.length} MDs</th><th></th></tr></thead><tbody>
            ${pool.map(p => `<tr><td><span class="pos">${p.pos}</span> <span class="pname">${esc(p.name)}</span> <span class="muted">${esc(p.team_short)}</span></td>
              <td class="num">${p.price.toFixed(1)}</td><td class="num">${f1(p.own)}</td><td class="num">${f2(p.xp_next)}</td><td class="num">${f1(p.xp_total)}</td>
              <td>${cnt[p.pos] < need[p.pos] ? `<button class="mini-btn on lock" data-sbadd="${p.id}">Add</button>` : '<span class="muted">full</span>'}</td></tr>`).join("")}
          </tbody></table></div>
        </div>
      </div></div>`;
}
document.addEventListener("click", async e => {
  const d = e.target.dataset || {};
  if (d.sbadd) { SB.ids.push(+d.sbadd); renderSquadBuilder(); }
  if (d.sbrm) { SB.ids = SB.ids.filter(i => i !== +d.sbrm); renderSquadBuilder(); }
  if (e.target.id === "sbSave") {
    const { left } = sbStats();
    const ucl = { squad: SB.ids, bank: Math.max(0, +left.toFixed(1)), ft: +($("#sbFt")?.value || SB.ft) };
    await fetch("/api/config", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ucl }) });
    state.uclCfg = ucl;
    $("#squadBuilder").hidden = true;
    run();
  }
  if (e.target.id === "sbCancel") { $("#squadBuilder").hidden = true; if (state.team) $("#teamBody").hidden = false; }
  if (e.target.id === "editSquad") openSquadBuilder(state.uclCfg?.squad || [], "");
});
document.addEventListener("input", e => {
  if (e.target.id === "sbSearch") { SB.filter = e.target.value; const pos = e.target.selectionStart; renderSquadBuilder(); const s = $("#sbSearch"); s.focus(); s.setSelectionRange(pos, pos); }
  if (e.target.id === "sbFt") SB.ft = +e.target.value;
});
document.addEventListener("change", e => { if (e.target.id === "sbPos") { SB.pos = e.target.value; renderSquadBuilder(); } });

/* =============================== Track record (both games) */
async function loadTrack() {
  try { trackData = await api(`/api/track?comp=${state.comp}`); renderTrack(); } catch (e) { status(e.message, "error"); }
}
function renderTrack() {
  const T = trackData; if (!T) return;
  const ev = T.evaluated || [];
  const unit = state.comp === "ucl" ? "MD" : "GW";
  const nm = id => state.byId[id]?.name ?? `#${id}`;
  const avg = k => ev.length ? ev.reduce((s, e) => s + (e[k] ?? 0), 0) / ev.length : null;
  const caps = T.mine.filter(m => m.captain);
  const capHit = caps.length ? caps.filter(m => m.captain_hit).length / caps.length : null;
  const tr = T.mine.flatMap(m => m.transfers.map(t => ({ ...t, gw: m.gw })));
  const trNet = tr.reduce((s, t) => s + t.actual_gain, 0);
  const cal = Object.entries(T.calibration || {});
  const bins = {};
  ev.forEach(e => Object.entries(e.bins || {}).forEach(([b, v]) => { const x = bins[b] || (bins[b] = { xp: 0, act: 0, n: 0 }); x.xp += v.xp * v.n; x.act += v.actual * v.n; x.n += v.n; }));
  const binRows = Object.entries(bins).sort((a, b) => +a[0] - +b[0]).map(([b, v]) => ({ b: +b, xp: v.xp / v.n, act: v.act / v.n, n: v.n }));
  $("#trackBody").innerHTML = `
    <div class="banner"><b>How this works:</b> before every ${unit === "MD" ? "matchday" : "gameweek"} deadline the app saves its projection for every player and the
      exact recommendations it gave you (XI, captain, transfers). Once the ${unit} is over it scores them against what actually happened.
      Systematic misses by position feed back into future projections as a small correction (needs ${T.shrink_points}+ points of evidence to move, capped at ±${Math.round(T.max_adj * 100)}%).</div>
    <div class="tiles">
      <div class="tile"><div class="k">${unit}s scored</div><div class="v">${ev.length}</div></div>
      <div class="tile"><div class="k">Avg error per player</div><div class="v">${avg("mae") != null ? f2(avg("mae")) + " pts" : "–"}</div></div>
      <div class="tile"><div class="k">Projection vs result correlation</div><div class="v">${avg("corr") != null ? f2(avg("corr")) : "–"}</div></div>
      <div class="tile"><div class="k">Your captain was the best pick</div><div class="v">${capHit != null ? Math.round(capHit * 100) + "%" : "–"}</div></div>
      <div class="tile ${trNet < 0 ? "accent" : ""}"><div class="k">Net points from recommended transfers</div><div class="v">${tr.length ? (trNet > 0 ? "+" : "") + trNet : "–"}</div></div>
    </div>
    ${!ev.length ? `<div class="empty"><h2>Tracking has started</h2><p>Saved so far: ${T.snapshots.length ? T.snapshots.map(g => unit + g).join(", ") : "nothing yet (it saves automatically before each deadline)"}.
      The first scores appear once ${T.pending.length ? unit + T.pending[0] : "the next " + unit} has finished.</p>
      ${T.my_pending.length ? `<p class="muted">Your saved recommendation for ${unit}${T.my_pending[0].gw}: captain <b>${esc(nm(T.my_pending[0].captain))}</b>${T.my_pending[0].transfers?.length ? ", transfers " + T.my_pending[0].transfers.map(t => `${esc(nm(t.out))} → ${esc(nm(t.in))}`).join(", ") : ""}.</p>` : ""}</div>` : `
    <div class="grid-2">
      <div class="ichart"><h3>Calibration: projected vs actual</h3><div class="sub">Players grouped by projected points; a perfect model sits on the diagonal.</div>
        <div class="legend"><span><i style="background:#2a78d6"></i>Projected (avg)</span><span><i style="background:#e90052"></i>Actual (avg)</span></div>
        <div class="plot"><canvas id="chCalib" role="img" aria-label="Calibration"></canvas></div>
        <div class="tv">${tableHtml(["Projected band", "Players", "Projected avg", "Actual avg"], binRows.map(r => [r.b + (r.b === 7 ? "+" : "–" + (r.b + 1)), r.n, f2(r.xp), f2(r.act)]))}</div></div>
      <div class="card"><div class="card-h"><h3>By ${unit}</h3></div><div class="scroll"><table class="tbl mini"><thead><tr><th>${unit}</th><th class="num">Players</th><th class="num">Avg error</th><th class="num">Bias</th><th class="num">Correlation</th><th class="num">Projected</th><th class="num">Actual</th></tr></thead><tbody>
        ${ev.map(e => `<tr><td>${unit}${e.gw}</td><td class="num">${e.players}</td><td class="num">${f2(e.mae)}</td><td class="num ${e.bias < 0 ? "neg" : "posv"}">${e.bias > 0 ? "+" : ""}${f2(e.bias)}</td>
          <td class="num">${f2(e.corr)}</td><td class="num">${f1(e.projected_total)}</td><td class="num">${e.actual_total}</td></tr>`).join("")}</tbody></table></div>
        <div class="section-h">Learned corrections</div>
        <p class="muted">${cal.length ? cal.map(([p, f]) => `${p} ×${f2(f)}`).join(" · ") : "None yet."} Applied automatically to future projections.</p></div>
    </div>
    <div class="card"><div class="card-h"><h3>Your recommendations, scored</h3></div>
      ${T.mine.length ? `<div class="scroll"><table class="tbl mini"><thead><tr><th>${unit}</th><th>Captain</th><th class="num">Pts</th><th>Best captain in XI</th><th class="num">Pts</th><th>Transfers (actual gain)</th><th class="num">XI pts</th></tr></thead><tbody>
        ${T.mine.map(m => `<tr><td>${unit}${m.gw}</td><td>${esc(nm(m.captain))}</td><td class="num">${m.captain_points ?? "–"}</td><td>${esc(nm(m.best_captain))}</td><td class="num">${m.best_captain_points ?? "–"}</td>
          <td>${m.transfers.map(t => `${esc(nm(t.out))} → ${esc(nm(t.in))} <b class="${t.actual_gain >= 0 ? "posv" : "neg"}">${t.actual_gain >= 0 ? "+" : ""}${t.actual_gain}</b>`).join("; ") || "–"}</td>
          <td class="num">${m.xi_points}</td></tr>`).join("")}</tbody></table></div>` : '<p class="muted">Nothing scored for you yet — open My Team before a deadline so your recommendation is saved.</p>'}</div>
    <div class="card"><div class="card-h"><h3>Biggest misses (latest ${unit})</h3></div>
      <table class="tbl mini"><thead><tr><th>Player</th><th class="num">Projected</th><th class="num">Actual</th></tr></thead><tbody>
      ${(ev[ev.length - 1].top_misses || []).map(r => `<tr><td>${esc(nm(r.id))}</td><td class="num">${f1(r.xp)}</td><td class="num">${r.actual}</td></tr>`).join("")}</tbody></table></div>`}`;
  if (ev.length && typeof mk === "function") {
    mk("chCalib", {
      data: { labels: binRows.map(r => r.b === 7 ? "7+" : `${r.b}–${r.b + 1}`), datasets: [
        { type: "line", label: "Projected", data: binRows.map(r => +r.xp.toFixed(2)), borderColor: "#2a78d6", backgroundColor: "#2a78d6", borderWidth: 2, pointRadius: 4, pointBorderColor: "#fff", pointBorderWidth: 2 },
        { type: "line", label: "Actual", data: binRows.map(r => +r.act.toFixed(2)), borderColor: "#e90052", backgroundColor: "#e90052", borderWidth: 2, pointRadius: 4, pointBorderColor: "#fff", pointBorderWidth: 2 },
      ] },
      options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        scales: { x: axis("Projected points band"), y: axis("Average points", { beginAtZero: true }) } },
    });
  }
}
$$('.tabs button[data-tab="track"]').forEach(b => b.addEventListener("click", loadTrack));

/* =============================== UCL live (players feed) */
const _renderLiveFpl = typeof renderLive === "function" ? renderLive : null;
renderLive = function () {
  if (state.comp !== "ucl") return _renderLiveFpl && _renderLiveFpl();
  const L = liveData; if (!L) return;
  $("#liveBody").innerHTML = `
    <div class="tiles"><div class="tile accent"><div class="k">MD${L.md} points so far</div><div class="v">${L.live_points}</div></div>
      <div class="tile"><div class="k">Next deadline</div><div class="v" style="font-size:18px">${esc(L.deadline ?? "–")}</div></div></div>
    <div class="card"><div class="card-h"><h3>Your squad</h3><span class="muted">From UEFA's live player feed (captain, subs and chips aren't visible outside the UEFA app)</span></div>
      ${L.players.length ? `<table class="tbl"><thead><tr><th>Player</th><th class="num">This MD</th><th class="num">Total</th><th class="num">Mins (season)</th><th class="num">POTM</th></tr></thead><tbody>
      ${L.players.sort((a, b) => b.live_points - a.live_points).map(p => `<tr><td class="pname">${esc(p.name)} <span class="muted">${esc(p.team)}</span></td><td class="num"><b>${p.live_points}</b></td>
        <td class="num">${p.total}</td><td class="num">${p.minutes}</td><td class="num">${p.potm || ""}</td></tr>`).join("")}</tbody></table>` : '<p class="muted">Save your UCL squad on My Team first.</p>'}</div>`;
};
