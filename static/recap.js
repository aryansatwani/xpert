/* GW Recap: a mini-league round-up card (awards, movers, captains) to share, plus your own breakdown. */
let recapData = null;
const AWARD_ICON = { top: "🏆", spoon: "🥄", cap: "©️", capfail: "🙈", bench: "🪑", tgenius: "🧠", tflop: "📉",
  climb: "🚀", fall: "🪂", diff: "💎" };

async function loadRecap(gw) {
  const lid = leagueIdNow();
  const id = $("#teamId").value.trim();
  if (!lid) {
    $("#recapBody").innerHTML = `<div class="empty"><p>Load a mini-league above to see its gameweek recap.</p></div>`;
    return;
  }
  status("Scoring every manager's gameweek…", "load");
  try {
    recapData = await api(`/api/recap?league=${lid}${id ? "&entry=" + id : ""}${gw ? "&gw=" + gw : ""}`);
    status(); renderRecap();
  } catch (e) { status(e.message, "error"); }
}

function renderRecap() {
  const R = recapData; if (!R) return;
  const first = s => esc(String(s || "").split(" ")[0]);
  const mv = m => m > 0 ? `<span class="up">▲${m}</span>` : m < 0 ? `<span class="neg">▼${-m}</span>` : `<span class="muted">–</span>`;
  const me = R.me;
  const gwOpts = [...new Set(R.gws)].sort((a, b) => b - a).map(g => `<option value="${g}" ${g === R.gw ? "selected" : ""}>GW${g}</option>`).join("");

  const card = `
    <div id="recapCard" class="recap-card">
      <div class="rc-top">
        <div><div class="rc-league">${esc(R.league.name)}</div><div class="rc-gw">Gameweek ${R.gw}${R.finished ? "" : " · live"}</div></div>
        <div class="rc-avg"><span>${f1(R.average)}</span>league avg</div>
      </div>
      <div class="rc-awards">${R.awards.map(a => `
        <div class="rc-award aw-${a.key}"><div class="rc-ic">${AWARD_ICON[a.key] || "★"}</div>
          <div><div class="rc-t">${esc(a.title)}</div><div class="rc-who">${first(a.manager)} <span>${esc(a.team)}</span></div>
          <div class="rc-x">${esc(a.text)}</div></div></div>`).join("")}</div>
      <table class="rc-table"><thead><tr><th>#</th><th></th><th>Manager</th><th class="num">GW</th><th class="num">Total</th></tr></thead><tbody>
        ${R.table.slice(0, 8).map(m => `<tr class="${me && m.entry === me.entry ? "me" : ""}"><td>${m.rank}</td><td>${mv(m.move)}</td>
          <td>${first(m.manager)} <span class="muted">${esc(m.team)}</span>${m.chip ? ` <span class="rc-chip">${esc(m.chip)}</span>` : ""}</td>
          <td class="num">${m.net}${m.hits ? `<small class="neg"> (−${m.hits})</small>` : ""}</td><td class="num"><b>${m.total}</b></td></tr>`).join("")}
      </tbody></table>
      <div class="rc-foot">Most captained: ${R.captaincy.slice(0, 3).map(c => `${esc(c.name)} ×${c.count} (${c.points})`).join(" · ")}<span>XPERT</span></div>
    </div>`;

  const mine = me ? `
    <div class="card">
      <div class="card-h"><h3>Your gameweek</h3><span class="muted">${me.vs_avg >= 0 ? "+" : ""}${f1(me.vs_avg)} vs league average · rank ${me.rank} ${mv(me.move)}</span></div>
      <div class="tiles">
        ${tile("Points (after hits)", me.net, "accent")}
        ${tile("Captain", `${esc(me.captain || "–")} <small>${me.captain_points}</small>`)}
        ${tile("Best captain in your XI", me.captain_missed > 0 ? `${esc(me.best_captain)} <small class="neg">−${me.captain_missed}</small>` : "✓ you had it")}
        ${tile("Bench points", me.chip === "Bench Boost" ? "BB played" : me.bench_points)}
        ${tile("Transfers", me.transfer_net == null ? "none" : `${me.transfer_net >= 0 ? "+" : ""}${me.transfer_net}`)}
        ${me.chip ? tile("Chip", esc(me.chip)) : ""}
      </div>
      ${me.transfers.length ? `<p>${me.transfers.map(t => `${esc(t.out_name)} (${t.out_points}) → ${esc(t.in_name)} (${t.in_points})`).join(" · ")}${me.hits ? ` · hit −${me.hits}` : ""}</p>` : ""}
      ${me.autosubs.length ? `<p class="muted">Auto-subs: ${me.autosubs.map(s => `${esc(s.out)} → ${esc(s.in)}`).join(", ")}</p>` : ""}
      ${me.xpert ? `<div class="xpert-vs"><b>XPERT's pre-deadline advice:</b> ${esc(me.xpert.advice || "")}
        <div>Its XI + captain (${esc(me.xpert.captain || "–")}) scored <b>${me.xpert.xi_points}</b> against a projection of ${f1(me.xpert.projected)}.
        ${me.xpert.transfers.length ? `Suggested moves: ${me.xpert.transfers.map(t => `${esc(t.out)} → ${esc(t.in)} (${t.gain >= 0 ? "+" : ""}${t.gain})`).join(", ")}.` : ""}</div>
        <div class="muted">${esc(me.xpert.note)}</div></div>`
        : `<p class="muted">No XPERT advice was saved for you before the GW${R.gw} deadline (it's saved when you open My Team before the deadline).</p>`}
    </div>` : "";

  const full = `
    <div class="card"><div class="card-h"><h3>Full league week</h3><span class="muted">${R.managers_shown} managers${R.truncated ? " (top 50 only)" : ""}</span></div>
      <div class="scroll"><table class="tbl"><thead><tr><th>#</th><th>Move</th><th>Manager</th><th class="num">GW pts</th><th class="num">Hits</th><th>Captain</th><th class="num">Bench</th><th class="num">Transfers</th><th>Chip</th><th class="num">Total</th></tr></thead><tbody>
      ${R.table.map(m => `<tr class="${me && m.entry === me.entry ? "mine" : ""}"><td>${m.rank}</td><td>${mv(m.move)}</td><td>${esc(m.manager)} <span class="muted">${esc(m.team)}</span></td>
        <td class="num">${m.points}</td><td class="num">${m.hits ? "−" + m.hits : "–"}</td><td>${esc(state.byId[m.captain]?.name ?? "")} <span class="muted">${m.captain_points}</span></td>
        <td class="num">${m.bench_points}</td><td class="num">${m.transfer_net == null ? "–" : (m.transfer_net >= 0 ? "+" : "") + m.transfer_net}</td><td>${esc(m.chip || "")}</td><td class="num"><b>${m.total}</b></td></tr>`).join("")}
      </tbody></table></div></div>`;

  $("#recapBody").innerHTML = `
    <div class="filters card"><label>Gameweek <select id="recapGw">${gwOpts}</select></label>
      <button class="btn btn-primary" id="recapPng" type="button">Download card</button>
      <button class="btn" id="recapCopy" type="button">Copy as text</button>
      <span class="muted">Share the card in your league chat</span></div>
    <div class="recap-wrap">${card}</div>${mine}${full}`;
  $("#recapGw").addEventListener("change", e => loadRecap(e.target.value));
  $("#recapCopy").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(R.summary); status("Copied, paste it into your league chat."); setTimeout(() => status(), 2500); }
    catch { status("Couldn't reach the clipboard.", "error"); }
  });
  $("#recapPng").addEventListener("click", downloadRecapCard);
}

async function downloadRecapCard() {
  if (typeof html2canvas !== "function") { status("Image export didn't load; use Copy as text.", "error"); return; }
  const canvas = await html2canvas($("#recapCard"), { scale: 2, backgroundColor: null });
  const a = document.createElement("a");
  a.href = canvas.toDataURL("image/png");
  a.download = `${recapData.league.name.replace(/[^\w]+/g, "-")}-GW${recapData.gw}.png`;
  a.click();
}

