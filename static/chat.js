/* Ask XPERT: floating chat panel. Answers come straight from XPERT's model on the server (no AI, nothing billed). */
const CHAT = { history: [], busy: false };
const CHAT_SUGGEST = ["Who should I captain?", "What transfers should I make?", "When should I use my chips?", "Cheaper alternative to Saka",
  "Haaland past seasons", "Top defenders last season", "My past seasons", "ARS fixtures"];

function chatMd(s) {
  // tiny, safe markdown: escape first, then tables, bold, lists, line breaks
  let h = esc(s);
  h = h.replace(/((?:^\|.*\|\s*$\n?)+)/gm, block => {
    const rows = block.trim().split("\n").filter(r => !/^\|\s*-/.test(r));
    return `<table class="tbl chat-tbl">${rows.map((r, i) => `<tr>${r.replace(/^\||\|$/g, "").split("|").map(c => i ? `<td>${c.trim()}</td>` : `<th>${c.trim()}</th>`).join("")}</tr>`).join("")}</table>`;
  });
  h = h.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  h = h.replace(/^(?:- |\d+\. )(.*)$/gm, "<div class='chat-li'>• $1</div>");
  return h.replace(/\n{2,}/g, "<br><br>").replace(/\n/g, "<br>").replace(/(<\/div>|<\/table>)<br>/g, "$1");
}
function chatRender() {
  const log = $("#chatLog");
  log.innerHTML = (CHAT.history.length ? "" : `<div class="chat-msg bot">Ask me about players, captaincy, transfers or your team. I answer from XPERT's projections.</div>`) +
    CHAT.history.map(m => `<div class="chat-msg ${m.role === "user" ? "me" : "bot"}">${m.role === "user" ? esc(m.content) : chatMd(m.content)}
</div>`).join("") +
    (CHAT.busy ? `<div class="chat-msg bot"><span class="spin"></span> crunching the numbers…</div>` : "");
  $("#chatSuggest").innerHTML = CHAT.history.length ? "" : CHAT_SUGGEST.map(s => `<button type="button" class="chip">${esc(s)}</button>`).join("");
  log.scrollTop = log.scrollHeight;
}
async function chatSend(text) {
  text = (text || "").trim();
  if (!text || CHAT.busy) return;
  CHAT.history.push({ role: "user", content: text });
  CHAT.busy = true; chatRender();
  try {
    const r = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: CHAT.history.map(({ role, content }) => ({ role, content })) }) });
    if (r.status === 401) { location.href = "/login"; return; }
    const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
    CHAT.history.push({ role: "assistant", content: j.answer || j.error || "No answer." });
  } catch (e) {
    CHAT.history.push({ role: "assistant", content: "Couldn't reach XPERT; try again." });
  }
  CHAT.busy = false; chatRender();
}
(function chatInit() {
  const box = document.createElement("div");
  box.innerHTML = `
    <button id="chatFab" class="chat-fab" type="button" aria-label="Ask XPERT">💬 Ask XPERT</button>
    <div id="chatPanel" class="chat-panel" hidden>
      <div class="chat-h"><b>Ask XPERT</b><span class="muted">players · chips · history</span><button id="chatClose" type="button" aria-label="Close">✕</button></div>
      <div id="chatLog" class="chat-log"></div>
      <div id="chatSuggest" class="chat-suggest"></div>
      <form id="chatForm" class="chat-form"><input id="chatIn" placeholder="e.g. Isak or Watkins for the next 4?" autocomplete="off" maxlength="500"><button class="btn btn-primary" type="submit">Send</button></form>
    </div>`;
  document.body.appendChild(box);
  $("#chatFab").addEventListener("click", () => {
    $("#chatPanel").hidden = !$("#chatPanel").hidden;
    if (!$("#chatPanel").hidden) {
      chatRender(); $("#chatIn").focus();
    }
  });
  $("#chatClose").addEventListener("click", () => ($("#chatPanel").hidden = true));
  $("#chatForm").addEventListener("submit", e => { e.preventDefault(); const v = $("#chatIn").value; $("#chatIn").value = ""; chatSend(v); });
  $("#chatSuggest").addEventListener("click", e => { const b = e.target.closest("button"); if (b) chatSend(b.textContent); });
})();
