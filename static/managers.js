/* Managers tab: how each manager's teams play and which roles get the points.
   Chart palette: blue (this manager) vs PL magenta (league norm) — the validated 2-series pair. */
let mgrData = null, mgrPick = null;
const ROLE_ORDER = ["CB", "FB", "WB", "DM", "CM", "AM", "W", "ST"];
const pctS = x => (x == null ? "–" : Math.round(x * 100) + "%");

async function loadManagers() {
  status("Building manager profiles (first run downloads ~1,000 match lineups, about a minute)…", "load");
  try {
    mgrData = await api("/api/managers");
    status();
    const sel = $("#mTeam");
    sel.innerHTML = '<option value="">All clubs</option>' + mgrData.managers.map(m => `<option value="${m.short}">${esc(m.team)}</option>`).join("");
    restoreValue("mTeam");
    renderManagers();
  } catch (e) { status(e.message, "error"); }
}

function mgrFiltered() {
  const team = $("#mTeam").value, onlyNew = $("#mNew").checked, mine = $("#mMine").checked;
  const myTeams = new Set((state.team?.squad || []).map(p => p.team_short));
  return mgrData.managers.filter(m => (!team || m.short === team) && (!onlyNew || m.new) && (!mine || myTeams.has(m.short)));
}

function standout(m) {
  return m.roles.filter(r => r.index && r.index >= 1.15 && r.mins >= 900).sort((a, b) => b.index - a.index).slice(0, 2);
}

function renderManagers() {
  if (!mgrData) return;
  const rows = mgrFiltered();
  const myTeams = new Set((state.team?.squad || []).map(p => p.team_short));
  $("#mgrTable").innerHTML = `<thead><tr><th>Club</th><th>Manager</th><th>In charge since</th><th class="num">Matches analysed</th>
    <th class="num">Back three</th><th>Standout roles</th><th>Top FPL scorer (last PL season)</th><th>Fits in current squad</th></tr></thead><tbody>` +
    rows.map(m => {
      const so = standout(m);
      const lastPl = m.fpl_seasons[m.fpl_seasons.length - 1];
      return `<tr class="clickable ${m.team_id === mgrPick ? "me" : ""}" data-mgr="${m.team_id}">
        <td><span class="pname">${esc(m.team)}</span>${myTeams.has(m.short) ? ' <span class="badge v-IN">YOURS</span>' : ""}</td>
        <td>${esc(m.manager)}${m.new ? ' <span class="badge v-WATCH">NEW</span>' : ""}</td>
        <td>${esc(m.since ?? "–")}</td>
        <td class="num">${m.matches_analysed}${m.matches_analysed < 15 ? ' <span class="muted" title="Little top-5-league data">(thin)</span>' : ""}</td>
        <td class="num">${pctS(m.back3_share)}</td>
        <td>${so.map(r => `${esc(r.name)} <b>${f2(r.index)}×</b>`).join(", ") || '<span class="muted">none above norm</span>'}</td>
        <td>${lastPl ? `${esc(lastPl.top[0].name)} (${lastPl.top[0].pos}, ${lastPl.top[0].points}) <span class="muted">${esc(lastPl.team)} ${lastPl.season}</span>` : '<span class="muted">no PL data</span>'}</td>
        <td>${m.system_fits.slice(0, 2).map(f => f.players.slice(0, 3).map(p => esc(p.name)).join(", ")).filter(Boolean).join(" · ") || "–"}</td>
      </tr>`;
    }).join("") + "</tbody>";
  if (!mgrPick || !rows.some(m => m.team_id === mgrPick)) {
    mgrPick = (rows.find(m => m.new && myTeams.has(m.short)) || rows.find(m => m.new) || rows[0])?.team_id ?? null;
  }
  const note = $("#mgrAsOf");
  if (note && mgrData.latest_match) note.textContent = `Line-ups up to ${mgrData.latest_match}. Managers and records: Wikipedia, checked twice a day.`;
  renderMgrDetail();
}

function mgrInferences(m) {
  const out = [];
  const b3 = m.back3_share ?? 0;
  if (m.matches_analysed < 15) out.push(`Only ${m.matches_analysed} top-5-league matches to go on (earlier clubs were outside Understat's coverage), so treat this profile as provisional.`);
  if (b3 >= 0.5) out.push(`Plays a <b>back three in ${pctS(b3)}</b> of matches, so the wide players are <b>wing-backs</b> with licence to get forward.`);
  else if (b3 >= 0.2) out.push(`Switches between a back four and a back three (${pctS(b3)} back three). Check the line-up before trusting a wing-back.`);
  else out.push(`A <b>back-four</b> manager (${pctS(1 - b3)} of matches). Wide defenders are traditional full-backs.`);
  const wide = m.roles.find(r => r.role === (b3 >= 0.5 ? "WB" : "FB"));
  if (wide) {
    out.push(wide.index >= 1.2
      ? `His ${wide.name.toLowerCase()} are <b>attacking</b>: ${f2(wide.xgi90)} xG+xA per 90 vs ${f2(wide.base_xgi90)} league norm (${f2(wide.index)}×). They're worth owning for attacking returns as well as clean sheets.`
      : wide.index <= 0.85
        ? `His ${wide.name.toLowerCase()} rarely contribute going forward (${f2(wide.index)}× the norm). Pick them for clean sheets only, or not at all.`
        : `His ${wide.name.toLowerCase()} contribute about the league norm going forward (${f2(wide.index)}×).`);
  }
  const ranked = m.roles.filter(r => r.mins >= 900 && r.index).sort((a, b) => b.index - a.index);
  if (ranked[0] && ranked[0].index >= 1.15) out.push(`Biggest outperformer: <b>${esc(ranked[0].name.toLowerCase())}</b> (${f2(ranked[0].index)}× league xG+xA per 90; ${pctS(ranked[0].share)} of the team's attacking output vs ${pctS(ranked[0].base_share)} norm).`);
  const low = ranked.filter(r => r.index <= 0.85 && ["ST", "W", "AM"].includes(r.role));
  if (low.length) out.push(`Less for ${low.map(r => r.name.toLowerCase()).join(" and ")} than usual (${low.map(r => f2(r.index) + "×").join(", ")}). Temper expectations for players in those roles.`);
  const st = m.roles.find(r => r.role === "ST");
  if (st) out.push(st.share >= 0.28 ? `Striker-focused: the No. 9 takes ${pctS(st.share)} of the team's attacking output (norm ${pctS(st.base_share)}).`
    : st.share <= 0.18 ? `Output is spread around: strikers take only ${pctS(st.share)} (norm ${pctS(st.base_share)}). Midfield runners and wide players get more.` : "");
  const pl = m.fpl_seasons;
  if (pl.length) {
    const def = pl.map(s => s.share.DEF || 0), avgDef = def.reduce((s, x) => s + x, 0) / def.length;
    const baseDef = mgrData.fpl_baseline?.DEF ?? 0.3;
    out.push(`In his PL seasons, defenders earned <b>${pctS(avgDef)}</b> of the club's FPL points (league average ${pctS(baseDef)}). ${avgDef >= baseDef + 0.04 ? "His defences are a good FPL source." : avgDef <= baseDef - 0.04 ? "His defences gave FPL managers little." : ""}`);
  }
  if (m.new) out.push(`<b>New in charge</b> (${m.pl_matches_in_charge} PL matches here so far). Season-to-date stats mostly reflect the old regime, so this profile is the best guide to who benefits.`);
  if (m.system_fits.length) out.push(`Current players in his most productive roles: ${m.system_fits.map(f => `<b>${esc(f.name)}</b> — ${f.players.map(p => esc(p.name)).join(", ")}`).join("; ")}.`);
  return out.filter(Boolean);
}

function renderMgrDetail() {
  const m = mgrData?.managers.find(x => x.team_id === mgrPick);
  const box = $("#mgrDetail");
  if (!m) { box.innerHTML = ""; return; }
  const roles = ROLE_ORDER.map(r => m.roles.find(x => x.role === r)).filter(Boolean);
  box.innerHTML = `
    <div class="card">
      <div class="card-h"><h3>${esc(m.manager)} · ${esc(m.team)}${m.new ? ' <span class="badge v-WATCH">NEW</span>' : ""}</h3>
        <span class="muted">In charge since ${esc(m.since ?? "–")}${m.record?.matches ? ` · ${m.record.wins}W ${m.record.draws}D ${m.record.losses}L in ${m.record.matches}` : ""}</span></div>
      <p class="muted" style="margin-top:0">Analysed: ${m.stints.map(s => `${esc(s.team)} ${s.season} (${esc(s.league)}, ${s.matches} matches)`).join(" · ") || "no top-5-league matches"}</p>
      <div class="grid-2">
        <div>
          <div class="take" style="margin-top:0"><b>What it tells you</b><ul>${mgrInferences(m).map(x => `<li>${x}</li>`).join("")}</ul></div>
          <div class="section-h">Shape</div>
          ${m.shapes.map(s => `<div style="display:flex;align-items:center;gap:8px;margin:4px 0"><span style="width:200px">${esc(s.shape)}</span>
            <span style="flex:1;background:var(--bg);border-radius:4px;height:12px"><span style="display:block;height:12px;border-radius:4px;width:${Math.round(s.share * 100)}%;background:#2a78d6"></span></span>
            <span class="num" style="width:44px;text-align:right">${pctS(s.share)}</span></div>`).join("")}
        </div>
        <div class="ichart" style="box-shadow:none;padding:0">
          <h3 style="font-size:17px">Attacking output by role</h3>
          <div class="sub">xG + xA per 90 from starters in each role under ${esc(m.manager)} vs the norm across all ${mgrData.matches} analysed team-matches.</div>
          <div class="legend"><span><i style="background:#2a78d6"></i>${esc(m.manager)}</span><span><i style="background:#e90052"></i>League norm</span></div>
          <div class="plot" style="height:300px"><canvas id="mgrChart" role="img" aria-label="Attacking output by role"></canvas></div>
        </div>
      </div>
      <div class="grid-2" style="margin-top:12px">
        <div>
          <div class="section-h">Main contributors under ${esc(m.manager)}</div>
          <div class="scroll"><table class="tbl mini"><thead><tr><th>Player</th><th>Role</th><th class="num">Mins</th><th class="num">G</th><th class="num">A</th><th class="num">xG</th><th class="num">xA</th><th class="num">xGI/90</th><th>Spell</th></tr></thead><tbody>
            ${m.top_players.map(p => `<tr><td class="pname">${esc(p.name)}</td><td>${esc(p.role)}</td><td class="num">${p.mins}</td><td class="num">${p.goals}</td><td class="num">${p.assists}</td>
              <td class="num">${f1(p.xg)}</td><td class="num">${f1(p.xa)}</td><td class="num">${f2(p.xgi90)}</td><td class="muted">${esc(p.teams.join(", "))}</td></tr>`).join("")}
          </tbody></table></div>
          <div class="section-h">By role</div>
          <div class="scroll"><table class="tbl mini"><thead><tr><th>Role</th><th class="num">Mins</th><th class="num">G</th><th class="num">A</th><th class="num">xGI/90</th><th class="num">Norm</th><th class="num">Index</th><th class="num">Share of team</th></tr></thead><tbody>
            ${roles.map(r => `<tr><td>${esc(r.name)}</td><td class="num">${r.mins}</td><td class="num">${r.goals}</td><td class="num">${r.assists}</td><td class="num">${f2(r.xgi90)}</td>
              <td class="num">${f2(r.base_xgi90)}</td><td class="num ${r.index >= 1.15 ? "posv" : r.index <= 0.85 ? "neg" : ""}">${f2(r.index)}×</td><td class="num">${pctS(r.share)} <span class="muted">(${pctS(r.base_share)})</span></td></tr>`).join("")}
          </tbody></table></div>
        </div>
        <div>
          <div class="section-h">FPL points under him (past PL seasons)</div>
          ${m.fpl_seasons.length ? m.fpl_seasons.map(s => `
            <p style="margin:6px 0"><b>${esc(s.team)} ${s.season}</b>${s.partial ? ' <span class="muted">(part season — includes another manager)</span>' : ""}<br>
            <span class="muted">Points share — GK ${pctS(s.share.GKP)} · DEF ${pctS(s.share.DEF)} · MID ${pctS(s.share.MID)} · FWD ${pctS(s.share.FWD)}</span></p>
            <table class="tbl mini"><tbody>${s.top.map(t => `<tr><td>${esc(t.name)}</td><td>${t.pos}</td><td class="num"><b>${t.points}</b></td></tr>`).join("")}</tbody></table>`).join("")
            : '<p class="muted">No Premier League seasons in the last two years — the role profile above is the guide.</p>'}
          <div class="section-h">This season at ${esc(m.team)} (all managers)</div>
          <p class="muted">Points share — GK ${pctS(m.current_fpl_share.GKP)} · DEF ${pctS(m.current_fpl_share.DEF)} · MID ${pctS(m.current_fpl_share.MID)} · FWD ${pctS(m.current_fpl_share.FWD)}</p>
          ${m.system_fits.length ? `<div class="section-h">Current players in his best roles</div>
            ${m.system_fits.map(f => `<p style="margin:4px 0"><b>${esc(f.name)}</b> (${f2(f.index)}× norm): ${f.players.map(p => `${esc(p.name)} <span class="muted">${p.pos} £${p.price.toFixed(1)}</span>`).join(", ")}</p>`).join("")}` : ""}
        </div>
      </div>
    </div>`;
  if (typeof mk === "function") {
    mk("mgrChart", {
      type: "bar",
      data: { labels: roles.map(r => r.name), datasets: [
        { label: m.manager, data: roles.map(r => r.xgi90), backgroundColor: "#2a78d6", barThickness: 12, borderRadius: { topRight: 4, bottomRight: 4 }, borderSkipped: "left" },
        { label: "League norm", data: roles.map(r => r.base_xgi90), backgroundColor: "#e90052", barThickness: 12, borderRadius: { topRight: 4, bottomRight: 4 }, borderSkipped: "left" },
      ] },
      options: { indexAxis: "y", maintainAspectRatio: false, interaction: { mode: "index", axis: "y", intersect: false },
        scales: { x: axis("xG + xA per 90", { beginAtZero: true }), y: axis("", { grid: { display: false } }) },
        plugins: { tooltip: { callbacks: { label: it => `${it.dataset.label}: ${f2(it.raw)} per 90` } } } },
    });
  }
}

$("#mgrTable").addEventListener("click", e => {
  const tr = e.target.closest("tr[data-mgr]");
  if (!tr) return;
  mgrPick = +tr.dataset.mgr;
  renderManagers();
  $("#mgrDetail").scrollIntoView({ behavior: "smooth", block: "start" });
});
["#mTeam", "#mNew", "#mMine"].forEach(s => $(s).addEventListener("change", renderManagers));
$$('.tabs button[data-tab="managers"]').forEach(b => b.addEventListener("click", () => { if (!mgrData) loadManagers(); else renderManagers(); }));
