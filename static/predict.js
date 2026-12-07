/* Match predictions: XPERT's score and 1X2 probabilities next to the betting market, plus a self-correcting track record. */
let predData = null;

async function loadPredictions() {
  status("Predicting every match and fetching market odds…", "load");
  try { predData = await api(`/api/predictions?x=1`); status(); renderPredictions(); }
  catch (e) { status(e.message, "error"); }
}

function pbar(p, labels) {
  const pc = x => Math.round(x * 100);
  return `<div class="pbar"><span class="h" style="width:${pc(p.h)}%">${pc(p.h) >= 12 ? (labels ? labels[0] + " " : "") + pc(p.h) + "%" : ""}</span>
    <span class="d" style="width:${pc(p.d)}%">${pc(p.d) >= 12 ? "Draw " + pc(p.d) + "%" : ""}</span>
    <span class="a" style="width:${pc(p.a)}%">${pc(p.a) >= 12 ? (labels ? labels[1] + " " : "") + pc(p.a) + "%" : ""}</span></div>`;
}

function renderPredictions() {
  const P = predData; if (!P) return;
  if (P.comp === "ucl") return renderUclPredictions();
  const R = P.record || {}, O = R.overall, cal = P.calibration;
  const pct = x => (x == null ? "–" : Math.round(x * 100) + "%");
  const when = iso => iso ? new Date(iso).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
  const byGw = {};
  P.matches.forEach(m => (byGw[m.gw] = byGw[m.gw] || []).push(m));

  const recCard = `
    <div class="card">
      <div class="card-h"><h3>Prediction track record</h3><span class="muted">every prediction is saved before kickoff and scored at full time</span></div>
      ${O ? `<div class="tiles">
          ${tile("Matches scored", O.matches)}
          ${tile("XPERT results called", pct(O.xpert?.accuracy), "accent")}
          ${O.market ? tile("Market results called", pct(O.market.accuracy)) : ""}
          ${tile("XPERT log-loss", f2(O.xpert?.logloss))}
          ${O.market ? tile("Market log-loss", f2(O.market.logloss)) : ""}
          ${tile("Exact scores", O.exact_scores)}
        </div>
        <p class="muted">Log-loss rewards confident correct calls and punishes confident wrong ones; lower is better, and around 1.0 is typical for football. Raw-model log-loss: ${f2(O.model?.logloss)}.</p>
        ${R.by_gw.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>GW</th><th class="num">Matches</th><th class="num">XPERT called</th><th class="num">Market called</th><th class="num">XPERT log-loss</th><th class="num">Market log-loss</th><th class="num">Exact</th></tr></thead><tbody>
          ${R.by_gw.map(g => `<tr><td><b>GW${g.gw}</b></td><td class="num">${g.matches}</td><td class="num">${pct(g.xpert?.accuracy)}</td><td class="num">${pct(g.market?.accuracy)}</td><td class="num">${f2(g.xpert?.logloss)}</td><td class="num">${f2(g.market?.logloss)}</td><td class="num">${g.exact_scores}</td></tr>`).join("")}
          </tbody></table></div>` : ""}
        ${R.recent?.length ? `<details><summary class="muted">Latest results vs predictions</summary><table class="tbl"><tbody>
          ${R.recent.map(r => { const call = Object.entries(r.xpert).sort((a, b) => b[1] - a[1])[0][0];
            return `<tr><td>${esc(r.home)} v ${esc(r.away)}</td><td>predicted ${esc(r.score)}</td><td>actual <b>${esc(r.actual)}</b></td>
              <td class="${call === r.result ? "hit" : "miss"}">${call === r.result ? "✓ result" : "✗ result"}</td><td>${r.score === r.actual ? '<span class="hit">exact!</span>' : ""}</td></tr>`; }).join("")}
          </tbody></table></details>` : ""}`
      : `<p class="muted">Tracking starts with this gameweek: predictions are saved before each kickoff and scored after full time, then the numbers appear here.</p>`}
      <p class="muted">Learning: from ${cal.n} settled match${cal.n === 1 ? "" : "es"}, XPERT currently leans <b>${pct(cal.w)}</b> on the market, scales goals ×${f2(cal.scale)} and uses a draw correction of ${f2(cal.rho)}.
        These start at ${pct(P.record?.defaults?.w)}, ×1.00 and ${f2(P.record?.defaults?.rho)} and shift as results come in, refit after every gameweek.</p>
    </div>`;

  const card = m => {
    const xp = m.xpert, mk = m.market;
    const fav = Object.entries(xp).sort((a, b) => b[1] - a[1])[0][0];
    const edge = mk ? ["h", "d", "a"].map(k => [k, xp[k] - mk[k]]).sort((a, b) => b[1] - a[1])[0] : null;
    const name = { h: m.home, d: "the draw", a: m.away };
    return `<div class="pred">
      <div class="pred-teams"><span>${esc(m.home)}</span><span class="pred-score">${esc(m.score)}</span><span class="aw">${esc(m.away)}</span></div>
      <div class="pred-meta"><span>${when(m.kickoff)}</span><span>xG ${f2(m.xg_home)} – ${f2(m.xg_away)}</span></div>
      <div class="pbar-l"><span>XPERT</span>${pbar(xp, [m.home, m.away])}</div>
      ${mk ? `<div class="pbar-l"><span>Market</span>${pbar(mk, [m.home, m.away])}</div>` : `<div class="muted" style="font-size:11.5px">Market odds appear closer to the gameweek</div>`}
      <div class="pred-foot"><span>Over 2.5: <b>${pct(m.over25)}</b>${mk?.over25 != null ? ` <span class="muted">(mkt ${pct(mk.over25)})</span>` : ""}</span>
        <span>BTTS: <b>${pct(m.btts)}</b></span>
        <span class="muted">also ${m.top_scores.slice(1).map(s => `${esc(s.score)} ${pct(s.p)}`).join(", ")}</span></div>
      ${edge && edge[1] >= 0.04 ? `<div class="pred-foot"><span class="pred-edge">XPERT rates ${esc(name[edge[0]])} ${Math.round(edge[1] * 100)} pts higher than the market</span></div>` : ""}
    </div>`;
  };

  $("#predBody").innerHTML = recCard + Object.entries(byGw).map(([gw, ms]) => `
    <h3 style="margin:16px 0 8px">Gameweek ${gw}</h3><div class="pred-grid">${ms.map(card).join("")}</div>`).join("") +
    `<p class="muted" style="margin-top:12px">XPERT = its own expected-goals model blended with the market by the learned weight. Market = DraftKings odds via ESPN with the bookmaker margin removed; only the next ${P.odds_gws.length} gameweeks are priced. For interest, not betting advice.</p>`;
}

/* UCL: no betting market; XPERT is scored against a draw-pots-only benchmark, and its strength settings are re-tuned by
   cross-validation after every matchday */
function renderUclPredictions() {
  const P = predData, R = P.record || {}, O = R.overall;
  const pct = x => (x == null ? "–" : Math.round(x * 100) + "%");
  const when = iso => iso ? new Date(iso).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
  const byMd = {};
  P.matches.forEach(m => (byMd[m.gw] = byMd[m.gw] || []).push(m));
  const T = R.tuning || [], last = T[T.length - 1], pr = R.params || {};
  const tuneRows = T.map(t => `<tr><td>${new Date(t.t * 1000).toLocaleDateString([], { day: "numeric", month: "short" })}</td><td class="num">${t.matches}</td>
    <td class="num"><b>${f2(t.logloss)}</b></td><td class="num">${f2(t.pots_only)}</td><td>${t.kept ? "kept the previous settings" : "switched to better settings"}</td></tr>`).join("");
  const rec = `<div class="card"><div class="card-h"><h3>Prediction track record</h3><span class="muted">saved before kickoff, scored at full time</span></div>
    ${O ? `<div class="tiles">${tile("Matches scored", O.matches)}${tile("XPERT results called", pct(O.xpert.accuracy), "accent")}${tile("Benchmark called", pct(O.benchmark.accuracy))}
      ${tile("XPERT log-loss", f2(O.xpert.logloss))}${tile("Benchmark log-loss", f2(O.benchmark.logloss))}${tile("Exact scores", O.exact_scores)}</div>
      <div class="scroll"><table class="tbl"><thead><tr><th>MD</th><th class="num">Matches</th><th class="num">XPERT called</th><th class="num">Benchmark called</th><th class="num">XPERT log-loss</th><th class="num">Benchmark log-loss</th><th class="num">Exact</th></tr></thead><tbody>
      ${R.by_gw.map(g => `<tr><td><b>MD${g.gw}</b></td><td class="num">${g.matches}</td><td class="num">${pct(g.xpert.accuracy)}</td><td class="num">${pct(g.benchmark.accuracy)}</td><td class="num">${f2(g.xpert.logloss)}</td><td class="num">${f2(g.benchmark.logloss)}</td><td class="num">${g.exact_scores}</td></tr>`).join("")}</tbody></table></div>`
      : '<p class="muted">Tracking starts with matchday 6: every prediction is saved before kickoff and scored after full time. Earlier matchdays are only used for the back-test below, since no predictions were saved before those games.</p>'}
    <p class="muted">Benchmark = the same model using only UEFA's draw pots. Log-loss: lower is better; around 1.0 is typical for football.</p></div>
    <div class="card"><div class="card-h"><h3>How the model tunes itself</h3><span class="muted">re-checked after every matchday</span></div>
      <p class="muted">Team strength blends the draw pot, domestic form (league table, scaled by league strength) and this season's UCL results. After each matchday every finished match is predicted from the other matchdays only, and if a different blend does clearly better, it's adopted.
      In use: pots ×${f2(pr.pot_spread)}, domestic form ${pct(pr.dom_weight)}, league-strength power ${f2(pr.league_power)}, UCL results worth ${pr.ucl_pseudo} games of prior, draw correction ${f2(pr.rho)}.</p>
      ${tuneRows ? `<div class="scroll"><table class="tbl mini"><thead><tr><th>Tuned</th><th class="num">Matches</th><th class="num">Back-test log-loss</th><th class="num">Pots only</th><th>Outcome</th></tr></thead><tbody>${tuneRows}</tbody></table></div>` : '<p class="muted">First tuning runs after the next results come in.</p>'}</div>`;
  const card = m => `<div class="pred">
      <div class="pred-teams"><span>${esc(m.home_name)}</span><span class="pred-score">${esc(m.score)}</span><span class="aw">${esc(m.away_name)}</span></div>
      <div class="pred-meta"><span>${when(m.kickoff)}</span><span>xG ${f2(m.xg_home)} – ${f2(m.xg_away)}</span></div>
      <div class="pbar-l"><span>XPERT</span>${pbar(m.xpert, [m.home, m.away])}</div>
      <div class="pbar-l"><span>Pots only</span>${pbar(m.benchmark, [m.home, m.away])}</div>
      <div class="pred-foot"><span>Over 2.5: <b>${pct(m.over25)}</b></span><span>BTTS: <b>${pct(m.btts)}</b></span>
        <span class="muted">also ${m.top_scores.slice(1).map(s => `${esc(s.score)} ${pct(s.p)}`).join(", ")}</span></div></div>`;
  $("#predBody").innerHTML = rec + Object.entries(byMd).map(([md, ms]) => `<h3 style="margin:16px 0 8px">Matchday ${md}</h3><div class="pred-grid">${ms.map(card).join("")}</div>`).join("") +
    '<p class="muted" style="margin-top:12px">For interest, not betting advice.</p>';
}
