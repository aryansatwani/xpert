/* Similar players: "who plays like X?" style matches, cheaper look-alikes, radar comparison. */
let simData = null, simChart = null, simPick = null;

function renderSimilarShell() {
  if ($("#similarBody").dataset.ready) return;
  $("#similarBody").dataset.ready = "1";
  $("#similarBody").innerHTML = `
    <div class="filters card">
      <label>Player <input id="simName" list="simList" placeholder="e.g. Saka" autocomplete="off"></label>
      <datalist id="simList"></datalist>
      <label>Compare with <select id="simScope"><option value="same">same position</option><option value="any">all outfielders</option></select></label>
      <label>Max price <input id="simMax" type="number" step="0.1" min="3.5" max="16" placeholder="any" style="width:80px"></label>
      <button class="btn btn-primary" id="simGo" type="button">Find similar</button>
      <span class="muted">Style = per-90 underlying numbers this season, shrunk to the positional average for low minutes</span>
    </div>
    <div id="simOut"></div>`;
  $("#simGo").addEventListener("click", loadSimilar);
  $("#simName").addEventListener("keydown", e => { if (e.key === "Enter") loadSimilar(); });
}
function fillSimList() {
  const dl = $("#simList"); if (!dl || !state.players.length) return;
  dl.innerHTML = [...state.players].filter(p => p.minutes >= 180).sort((a, b) => b.minutes - a.minutes)
    .map(p => `<option value="${esc(p.name)} (${p.team_short})">`).join("");
}
function findTyped() {
  const v = $("#simName").value.trim().toLowerCase();
  const m = v.match(/^(.*?)\s*\(([a-z]{3})\)$/);
  const name = m ? m[1] : v, team = m ? m[2] : null;
  const cands = state.players.filter(p => p.name.toLowerCase() === name && (!team || p.team_short.toLowerCase() === team));
  return cands[0] || state.players.filter(p => p.name.toLowerCase().includes(name)).sort((a, b) => b.minutes - a.minutes)[0];
}
async function loadSimilar(pid) {
  const p = typeof pid === "number" ? state.byId[pid] : findTyped();
  if (!p) { status("Pick a player from the list.", "error"); return; }
  $("#simName").value = `${p.name} (${p.team_short})`;
  const mx = $("#simMax").value;
  status(`Finding players who play like ${p.name}…`, "load");
  try {
    simData = await api(`/api/similar?${q()}&id=${p.id}&scope=${$("#simScope").value}${mx ? "&max_price=" + mx : ""}`);
    simPick = simData.similar[0]?.id ?? null;
    status(); renderSimilar();
  } catch (e) { status(e.message, "error"); }
}
function renderSimilar() {
  const S = simData; if (!S) return;
  const t = S.target;
  const styleChips = s => (s || []).map(w => `<span class="chip">${esc(w)}</span>`).join(" ");
  const row = r => `<tr data-sim="${r.id}" class="${r.id === simPick ? "sel" : ""}" style="cursor:pointer">
      <td><b>${esc(r.name)}</b> <span class="muted">${esc(r.team)} · ${r.pos}</span>${r.status !== "a" ? ` <span class="badge v-WATCH">${r.chance ?? 0}%</span>` : ""}</td>
      <td class="num"><div class="simbar"><span style="width:${r.similarity}%"></span></div>${f1(r.similarity)}%</td>
      <td>${styleChips(r.style)}</td><td class="num">${cur()}${r.price.toFixed(1)}</td>
      <td class="num">${f1(r.xp_next)}</td><td class="num">${f1(r.xp_total)}</td><td class="num">${f1(r.own)}%</td></tr>`;
  $("#simOut").innerHTML = `
    <div class="banner"><b>${esc(t.name)}</b> (${esc(t.team)} ${t.pos}, ${cur()}${t.price.toFixed(1)}m) · ${styleChips(t.style) || "balanced profile"}
      <span class="muted" style="color:#d9c6dc"> · compared with ${S.group_size} ${esc(S.group)} with ${S.min_minutes}+ minutes</span></div>
    ${S.cheaper.length ? `<h3 style="margin:4px 0 8px">Cheaper look-alikes, best value first</h3><div class="scenarios">${S.cheaper.map(r => `
      <div class="sc" data-sim="${r.id}" style="cursor:pointer"><h4>${esc(r.name)}</h4>
        <div class="gain">${f1(r.similarity)}% <small>similar · ${cur()}${r.price.toFixed(1)} (${cur()}${(t.price - r.price).toFixed(1)} less)</small></div>
        <div class="muted">${f1(r.xp_total)} xP over the horizon vs ${f1(t.xp_total)} · ${styleChips(r.style)}</div></div>`).join("")}</div>` : ""}
    <div class="grid-2">
      <div class="card"><div class="card-h"><h3>Most similar</h3><span class="muted">click a row to compare</span></div>
        <div class="scroll"><table class="tbl"><thead><tr><th>Player</th><th class="num">Similarity</th><th>Style</th><th class="num">Price</th><th class="num">GW${state.gws[0] ?? ""} xP</th><th class="num">Horizon xP</th><th class="num">Own</th></tr></thead>
        <tbody>${S.similar.map(row).join("")}</tbody></table></div></div>
      <div class="card"><div class="card-h"><h3 id="simRadarTitle">Style radar</h3><span class="muted">percentile within the group</span></div>
        <canvas id="simRadar" height="300"></canvas><div id="simRadarTable"></div></div>
    </div>`;
  drawRadar();
}
function drawRadar() {
  const S = simData, prof = S.profiles;
  const a = prof[S.target.id], b = simPick != null ? prof[simPick] : null;
  const nm = id => state.byId[id]?.name ?? S.similar.find(r => r.id === id)?.name ?? id;
  $("#simRadarTitle").textContent = b ? `${S.target.name} vs ${nm(simPick)}` : S.target.name;
  if (simChart) simChart.destroy();
  if (typeof Chart === "undefined") return;
  const css = getComputedStyle(document.documentElement);
  simChart = new Chart($("#simRadar"), {
    type: "radar",
    data: { labels: S.features.map(f => f.label + (f.inverted ? " (low=good)" : "")),
      datasets: [{ label: S.target.name, data: a.map(x => x.pct), borderColor: "#2a78d6", backgroundColor: "rgba(42,120,214,.18)", pointRadius: 3 }]
        .concat(b ? [{ label: nm(simPick), data: b.map(x => x.pct), borderColor: "#e90052", backgroundColor: "rgba(233,0,82,.14)", pointRadius: 3 }] : []) },
    options: { scales: { r: { min: 0, max: 100, ticks: { stepSize: 25, display: false } } }, plugins: { legend: { position: "bottom" } } },
  });
  $("#simRadarTable").innerHTML = `<details><summary class="muted">Show data</summary><table class="tbl"><thead><tr><th>Per 90</th><th class="num">${esc(S.target.name)}</th>${b ? `<th class="num">${esc(nm(simPick))}</th>` : ""}</tr></thead><tbody>
    ${S.features.map((f, i) => `<tr><td>${esc(f.label)}</td><td class="num">${f2(a[i].value)} <span class="muted">${a[i].pct}th</span></td>${b ? `<td class="num">${f2(b[i].value)} <span class="muted">${b[i].pct}th</span></td>` : ""}</tr>`).join("")}</tbody></table></details>`;
}
document.addEventListener("click", e => {
  const el = e.target.closest("[data-sim]");
  if (!el || !simData || $("#similarBody").hidden || $("#tab-players").hidden) return;
  simPick = +el.dataset.sim;
  $$("#simOut tr[data-sim]").forEach(r => r.classList.toggle("sel", +r.dataset.sim === simPick));
  drawRadar();
});
function openSimilar(pid) {
  renderSimilarShell(); fillSimList();
  if (pid != null) loadSimilar(pid);
}
