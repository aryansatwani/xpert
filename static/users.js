/* =============================== USERS (admin only): who uses XPERT, their teams and scores, and the activity log */
let usersData = null;
const CHIP_SHORT = { wildcard: "WC", freehit: "FH", bboost: "BB", "3xc": "TC" };
const when = ts => (ts ? new Date(ts * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "–");

async function loadUsers() {
  status("Loading accounts and team scores…", "load");
  try { usersData = await api("/api/admin/users"); status(); renderUsers(); } catch (e) { status(e.message, "error"); }
}

function weekCells(weeks, unit) {
  return weeks.slice(-6).map(w => `<span class="muted">${unit}${w.gw}</span> <b>${w.points}</b>${w.chip ? ` <span class="badge v-WATCH">${CHIP_SHORT[w.chip] || esc(w.chip)}</span>` : ""}`).join(" · ") || "–";
}

function renderUsers() {
  const U = usersData; if (!U) return;
  const pick = $("#usWho")?.value || "";
  const joined = U.users.filter(u => u.username), week = Date.now() / 1000 - 7 * 86400;
  const teams = new Set(U.users.flatMap(u => u.fpl.map(t => t.id)));
  const who = u => `<span class="pname">${esc(u.username || "Not joined yet")}</span><br><span class="muted">${esc(u.email)}</span>`;
  const rows = U.users.flatMap(u => [
    ...u.fpl.map(t => ({ u, game: "FPL", t })),
    ...u.other.map(o => ({ u, game: o.game, weeks: o.weeks })),
  ]);
  const log = U.log.filter(l => !pick || l.email === pick);
  const nameOf = Object.fromEntries(U.users.map(u => [u.email, u.username]));
  $("#usersBody").innerHTML = `
    <div class="tiles">${[["Accounts", joined.length], ["Active last 7 days", joined.filter(u => u.last_seen > week).length],
      ["FPL teams", teams.size], ["Invited, not joined", U.users.length - joined.length]]
      .map(([k, v]) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("")}</div>
    <div class="card"><div class="card-h"><h3>Accounts</h3><span class="muted">Only you can see this tab. Visits and sign-ins are counted from ${when(U.since)}.</span></div>
      <div class="scroll"><table class="tbl"><thead><tr><th>Account</th><th>Joined</th><th>Last active</th><th class="num">Visits</th><th class="num">Sign-ins</th><th class="num">FPL teams</th><th>Other games</th></tr></thead><tbody>
      ${U.users.map(u => `<tr><td>${who(u)}</td><td>${when(u.created)}</td><td>${when(u.last_seen)}</td><td class="num">${u.visits}</td><td class="num">${u.signins}</td>
        <td class="num">${u.fpl.length}</td><td>${u.other.map(o => o.game).join(", ") || "–"}</td></tr>`).join("")}</tbody></table></div></div>
    <div class="card"><div class="card-h"><h3>Teams &amp; scores</h3><span class="muted">FPL: official points, net of hits. UCL and F1 keep real scores private, so those rows score XPERT's recommended team.</span></div>
      ${rows.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>Account</th><th>Game</th><th>Team</th><th class="num">Total</th><th class="num">Overall rank</th><th>Latest scores</th></tr></thead><tbody>
      ${rows.map(({ u, game, t, weeks }) => t ? `<tr><td>${who(u)}</td><td>FPL</td>
          <td>${t.error ? `<span class="muted">${esc(t.error)} · ${esc(t.id)}</span>` : `<a href="https://fantasy.premierleague.com/entry/${+t.id}/history" target="_blank" rel="noopener">${esc(t.name)}</a>${t.saved ? ' <span class="badge v-HOLD">SAVED</span>' : ""}<br><span class="muted">${esc(t.manager)} · ${+t.id}</span>`}</td>
          <td class="num"><b>${t.total ?? "–"}</b></td><td class="num">${t.rank?.toLocaleString() ?? "–"}</td><td>${weekCells(t.weeks, "GW")}</td></tr>`
        : `<tr><td>${who(u)}</td><td>${game}</td><td class="muted">XPERT's pick for this user</td><td class="num">${weeks.length ? `<b>${weeks.reduce((s, w) => s + w.points, 0)}</b>` : "–"}</td><td class="num">–</td><td>${weeks.length ? weekCells(weeks, game === "F1" ? "R" : "MD") : '<span class="muted">Nothing scored yet</span>'}</td></tr>`).join("")}</tbody></table></div>` : '<p class="muted">Nobody has saved a team yet.</p>'}</div>
    <div class="card"><div class="card-h"><h3>Activity log</h3>
        <select id="usWho" aria-label="Filter the log by account"><option value="">Everyone</option>${joined.map(u => `<option value="${esc(u.email)}" ${u.email === pick ? "selected" : ""}>${esc(u.username)} · ${esc(u.email)}</option>`).join("")}</select></div>
      ${log.length ? `<div class="tv" style="max-height:420px"><table class="tbl mini"><thead><tr><th>When</th><th>Account</th><th>What</th></tr></thead><tbody>
      ${log.slice(0, 300).map(l => `<tr><td>${when(l.ts)}</td><td><b>${esc(nameOf[l.email] || "")}</b> <span class="muted">${esc(l.email)}</span></td><td>${esc(l.event)}${l.detail ? ` · ${esc(l.detail)}` : ""}</td></tr>`).join("")}</tbody></table></div>`
        : '<p class="muted">Nothing logged yet.</p>'}</div>`;
}
document.addEventListener("change", e => { if (e.target.id === "usWho") renderUsers(); });
$("#usersTab").addEventListener("click", loadUsers);
