/* Proven managers (top 10k now + 2 or more top-100k finishes in their last 5 seasons): what they're doing,
   shown next to XPERT's transfer and chip advice, plus the data for the Top 10k tab's "Proven" group. */
let provenData = null, provenTries = 0;

async function fetchProven() {
  if (state.comp !== "fpl") return;
  try {
    const j = await fetch("/api/proven").then(r => r.json());
    if (j.ready) { provenData = j; provenTries = 0; }
    else if (provenTries++ < 12) setTimeout(fetchProven, 20000);  // first build runs in the background (~2 min)
  } catch (e) { /* signal only; the rest of the page works without it */ }
  renderProvenTransfers(); renderProvenChips();
  if (typeof eliteData !== "undefined" && eliteData && provenData?.summary) { eliteData.proven = provenData.summary; renderElite(); }
}

function provenMovesFor(id) {
  const S = provenData?.summary; if (!S) return null;
  return { own: S.own_map[id] ?? 0, in: S.in_map?.[id] ?? 0, out: S.out_map?.[id] ?? 0 };
}

function renderProvenTransfers() {
  const box = $("#provenTx"); if (!box) return;
  if (state.comp !== "fpl") { box.hidden = true; return; }
  box.hidden = false;
  if (!provenData) {
    box.innerHTML = `<div class="card-h"><h3>Proven managers</h3><span class="muted">screening the top 10k for managers with a repeat record… (about 2 minutes the first time)</span></div>`;
    return;
  }
  const P = provenData, S = P.summary, t = state.team;
  const best = t?.best, buys = new Set(best?.in || []), sells = new Set(best?.out || []);
  const mine = new Set((t?.squad || []).map(p => p.id));
  const row = (r, kind) => {
    const agree = kind === "in" ? buys.has(r.id) : sells.has(r.id);
    const own = kind === "in" ? mine.has(r.id) : !mine.has(r.id);
    return `<tr><td>${esc(r.name)}${agree ? ' <span class="badge v-HOLD">XPERT agrees</span>' : ""}${kind === "in" && mine.has(r.id) ? ' <span class="badge v-IN">YOURS</span>' : ""}</td><td class="num"><b>${r.pct}%</b></td></tr>`;
  };
  const myOwn = [...mine].map(id => ({ id, own: S.own_map[id] ?? 0 })).sort((a, b) => a.own - b.own);
  const lonely = myOwn.filter(x => x.own < 5).slice(0, 4).map(x => `${esc(state.byId[x.id]?.name ?? x.id)} (${x.own}%)`);
  const cap = S.captaincy[0];
  box.innerHTML = `
    <div class="card-h"><h3>What proven managers did at the GW${P.gw} deadline</h3>
      <span class="muted">${P.managers} managers in the top 10k with ${esc(P.rule)} · median rank now ${P.median_rank_now?.toLocaleString() ?? "–"}</span></div>
    <div class="tiles">${tile("Avg transfers", S.avg_transfers ?? "–")}${tile("Took a hit", (S.hit_takers_pct ?? "–") + "%")}${tile("Rolled", (S.rolled_pct ?? "–") + "%")}
      ${cap ? tile("Captain", `${esc(cap.name)} <small>${cap.pct}%</small>`) : ""}</div>
    <div class="grid-2">
      <div><h4 style="margin:6px 0">Bought</h4><table class="tbl mini"><tbody>${S.transfers_in.slice(0, 8).map(r => row(r, "in")).join("")}</tbody></table></div>
      <div><h4 style="margin:6px 0">Sold</h4><table class="tbl mini"><tbody>${S.transfers_out.slice(0, 8).map(r => row(r, "out")).join("")}</tbody></table></div>
    </div>
    ${lonely.length ? `<p class="muted">In your squad but rare among proven managers: ${lonely.join(", ")}.</p>` : ""}
    <p class="muted">Picks are only public once a deadline passes, so this is their last move, not their next one. Tick <b>Follow the proven</b> above to nudge XPERT's plans towards what they own and are buying.</p>`;
}

function renderProvenChips() {
  const box = $("#provenChips"); if (!box) return;
  if (state.comp !== "fpl" || !state.chips) { box.hidden = true; return; }
  box.hidden = false;
  if (!provenData) { box.innerHTML = `<div class="card-h"><h3>Proven managers' chips</h3><span class="muted">still screening the top 10k…</span></div>`; return; }
  const P = provenData, plan = state.chips.strategy?.plans?.[0]?.chips || {};
  const code = { wildcard: "WC", freehit: "FH", bboost: "BB", "3xc": "TC" };
  box.innerHTML = `
    <div class="card-h"><h3>When proven managers played their chips</h3><span class="muted">${P.managers} managers with ${esc(P.rule)} · chips played so far this window</span></div>
    <div class="scroll"><table class="tbl"><thead><tr><th>Chip</th><th class="num">Played</th><th class="num">Still holding</th><th>Most common weeks</th><th>XPERT plan for you</th></tr></thead><tbody>
      ${P.chips.map(c => {
        const top = [...c.by_gw].sort((a, b) => b.count - a.count).slice(0, 3);
        const mineGw = plan[code[c.chip]];
        const has = (state.chips.available || []).includes(code[c.chip]);
        return `<tr><td><b>${esc(c.label)}</b> <span class="muted">GW${c.window[0]}–${c.window[1]}</span></td><td class="num">${c.played_pct}%</td><td class="num">${c.holding_pct}%</td>
          <td>${top.map(x => `GW${x.gw} (${x.pct}%)`).join(", ") || '<span class="muted">none yet</span>'}</td>
          <td>${mineGw ? `GW${mineGw}` : has ? '<span class="muted">not in the best plan</span>' : '<span class="muted">used</span>'}</td></tr>`;
      }).join("")}
    </tbody></table></div>
    <p class="muted">Only chips already played are visible, so this shows how proven managers have timed chips so far, not what they'll do next. A chip most of them still hold is one they're saving for a specific week (usually a double or blank gameweek).</p>`;
}
