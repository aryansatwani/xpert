/* =============================== Fixtures > Cups & Europe: every club's midweek games between gameweeks (FPL) */
let cupsData = null, cupsKey = null;
const cupDay = ts => new Date(ts * 1000).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
const cupTime = ts => new Date(ts * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

async function loadCups() {
  const key = q();
  if (cupsData && cupsKey === key) return renderCups();
  status("Loading cup and European fixtures…", "load");
  try { cupsData = await api(`/api/cups?${key}`); cupsKey = key; status(); renderCups(); } catch (e) { status(e.message, "error"); }
}

function renderCups() {
  const C = cupsData; if (!C) return;
  const scope = $("#cupScope")?.value ?? "busy";
  const mine = {};
  (state.team?.squad || []).forEach(p => (mine[p.team] = mine[p.team] || []).push(p.name));
  const rows = C.teams.filter(t => scope === "all" || (scope === "mine" ? mine[t.id] : t.weeks.some(w => w.extra.some(x => !x.tentative))))
    .sort((a, b) => (mine[b.id]?.length || 0) - (mine[a.id]?.length || 0) || b.total - a.total || a.name.localeCompare(b.name));
  const ha = h => (h == null ? "" : h ? " (H)" : " (A)");
  const extra = x => `<div class="cupfx ${x.tentative ? "tbc" : ""}" title="${esc(x.tentative ? "Exact day not confirmed yet" : `${x.comp}, ${cupDay(x.ts)} ${cupTime(x.ts)} your time` + (x.gap != null ? ` · ${f1(x.gap)} days from the nearest league match` : ""))}">
    <span class="comp comp-${x.comp.includes("Cup") ? "CUP" : x.comp}">${esc(x.comp)}</span><span>${esc(x.opp)}${ha(x.home)}</span>
    <span class="muted">${x.tentative ? "around " : ""}${cupDay(x.ts)}</span>${x.gap != null && x.gap <= 3.5 ? "⚡" : ""}</div>`;
  $("#cupsBody").innerHTML = `
    ${C.sources.missing.length ? `<div class="status error">No fixtures available right now for: ${C.sources.missing.map(esc).join(", ")}. Check these yourself before the deadline.</div>` : ""}
    <div class="filters card"><label>Show <select id="cupScope">${[["busy", "Clubs with cup or European games"], ["mine", "Clubs in my squad"], ["all", "All clubs"]]
      .map(([v, l]) => `<option value="${v}" ${v === scope ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <span class="muted">Each column shows the league match, then any cup or European game before the next deadline. ⚡ = within 3.5 days of a league match, so expect rotation. Faded = day not confirmed. Clubs you own come first.</span></div>
    <div class="card"><div class="scroll"><table class="tbl" id="cupsTable"><thead><tr><th>Club</th>${C.gws.map(g => `<th>GW${g}</th>`).join("")}</tr></thead><tbody>
    ${rows.map(t => `<tr class="${mine[t.id] ? "me" : ""}"><td><span class="pname">${esc(t.name)}</span>${mine[t.id] ? `<br><span class="muted">${mine[t.id].map(esc).join(", ")}</span>` : ""}</td>
      ${t.weeks.map(w => `<td>${w.pl.map(f => `<div class="cupfx"><span class="comp comp-PL">PL</span><b>${esc(f.opp)}${ha(f.home)}</b> <span class="muted">${cupDay(f.ts)}</span></div>`).join("") || '<span class="muted">No league match</span>'}${w.extra.map(extra).join("")}</td>`).join("")}</tr>`).join("")
      || `<tr><td colspan="${C.gws.length + 1}" class="muted">No clubs to show.</td></tr>`}
    </tbody></table></div><p class="muted">Sources: UEFA (Champions, Europa and Conference League) and Wikipedia (FA Cup, EFL Cup), checked every 6 hours. New cup ties appear after each draw.</p></div>`;
}
document.addEventListener("change", e => { if (e.target.id === "cupScope") renderCups(); });
