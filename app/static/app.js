// Production Sahayak: browser side. Captures the microphone, plays the agent's voice,
// and draws the cards and tabs from the events the server sends.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (n) => Number(n ?? 0).toLocaleString("en-IN");

let ws, state = null, tab = "sequence", seqTab = "cutting", focusKey = null, direct = false;
let voiceOn = false, voiceReady = false;
let micCtx, micStream, micNode, playCtx, playAt = 0, playing = [];
let lastSpeech = 0, awaiting = false, typedAt = 0, wake = null, pendingText = null;
const INTRO = $("intro").outerHTML;
const liveBubble = { user: null, agent: null };

// ------------------------------------------------------------ connection
function connect() {
  // The page can be served from another address than the voice server (see hosting/README).
  const backend = document.querySelector('meta[name="backend"]')?.content;
  ws = new WebSocket(backend ? `${backend}/ws` : `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  ws.onmessage = (m) => (typeof m.data === "string" ? onEvent(JSON.parse(m.data)) : onAudio(m.data));
  ws.onclose = () => { stopMic(); setVoice(false); status("Connection closed. Reload the page to start again.", 0); };
}
const send = (obj) => ws && ws.readyState === 1 && ws.send(JSON.stringify(obj));

function onEvent(ev) {
  switch (ev.type) {
    case "hello":
      voiceReady = ev.voice_ready; direct = ev.direct;
      $("model").textContent = ev.model;
      if (!voiceReady) status("Voice is not connected on this server yet. The board still works.");
      break;
    case "state": state = ev.state; renderHeader(); renderTab(); break;
    case "card": drawCard(ev); break;
    case "tool": addNode("div", "tool", `${esc(ev.name)}(${esc(ev.args)})`); break;
    case "action": break; // arrives inside the next state too
    case "transcript": drawTranscript(ev); break;
    case "interrupted": flushAudio(); closeBubble("agent"); break;
    case "turn_complete": closeBubble("agent"); closeBubble("user"); break;
    case "voice": setVoice(ev.on); if (ev.on && pendingText) { const t = pendingText; pendingText = null; sayText(t); } break;
    case "error": pendingText = null; addNode("div", "err", esc(ev.message)); break;
    case "reset": clearChat(true); $("sheet").close(); status("Fresh demo data loaded."); break;
  }
}

// ---------------------------------------------------------- conversation
function addNode(tag, cls, html) {
  $("intro")?.remove();
    const el = document.createElement(tag);
  el.className = cls; el.innerHTML = html;
  $("stream").appendChild(el);
  $("stream").scrollTop = $("stream").scrollHeight;
  return el;
}

function drawTranscript(ev) {
  let el = liveBubble[ev.role];
  if (!el) el = liveBubble[ev.role] = addNode("div", `say ${ev.role} live`, "");
  if (ev.final) { el.textContent = ev.text; closeBubble(ev.role); }
  else { el.textContent += ev.text; $("stream").scrollTop = $("stream").scrollHeight; }
  // The agent is told to say "P.O." as two letters; on screen it reads "PO", like the cards.
  if (ev.role === "agent") el.textContent = el.textContent.replace(/\bP\.\s?O\.?(?=[\s\d]|$)/g, "PO");
}
function closeBubble(role) { liveBubble[role]?.classList.remove("live"); liveBubble[role] = null; }

function drawCard(c) {
  const metrics = (c.metrics || []).map((m) => `<div class="metric"><label>${esc(m.label)}</label>
    <strong class="${m.tone ? "t-" + m.tone : ""}">${esc(m.value)}</strong>${m.sub ? `<small>${esc(m.sub)}</small>` : ""}</div>`).join("");
  const rows = (c.rows || []).map((r) => `<div class="rowx">${r.rank ? `<span class="rank">${r.rank}</span>` : ""}
    <div class="txt"><b>${esc(r.main)}</b>${r.sub ? `<span>${esc(r.sub)}</span>` : ""}</div>
    ${r.value ? `<span class="val ${r.tone ? "t-" + r.tone : ""}">${esc(r.value)}</span>` : ""}</div>`).join("");
  const btns = (c.buttons || []).map((b) => `<button data-do="${esc(b.do)}">${esc(b.label)}</button>`).join("");
  const html = `<h3>${esc(c.title)}</h3>${c.subtitle ? `<p class="sub">${esc(c.subtitle)}</p>` : ""}
    ${metrics ? `<div class="metrics">${metrics}</div>` : ""}${rows ? `<div class="rows">${rows}</div>` : ""}
    ${c.note ? `<p class="note">${esc(c.note)}</p>` : ""}${btns ? `<div class="btns">${btns}</div>` : ""}
    ${c.pointer ? `<button class="point" data-tab="${esc(c.pointer.tab)}" data-focus="${esc(c.pointer.focus || "")}" data-sub="${esc(c.pointer.sub || "")}">${esc(c.pointer.label)}</button>` : ""}`;
  let el = document.getElementById("card-" + c.id);
  if (el) el.innerHTML = html; else { el = addNode("div", "", html); el.id = "card-" + c.id; }
  el.className = `cardx ${c.tone || ""}`;
  if (c.pointer) flashTab(c.pointer.tab);
}

$("stream").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.do) send({ type: "do", do: b.dataset.do });
  if (b.dataset.tab) openSheet(b.dataset.tab, b.dataset.focus, b.dataset.sub);
  if (b.dataset.say) sayText(b.dataset.say);  // a starter card on the opening screen
});

// ------------------------------------------------------------------ tabs
// The production board is a pop-up over the conversation: open it from the bar or from a card, close back to the chat.
function openSheet(name, focus, sub) {
  focusKey = focus || null;
  if (sub === "cutting" || sub === "sewing") seqTab = sub;  // a card about sewing opens the Sew next folder tab
  if (!$("sheet").open) $("sheet").showModal();
  showTab(name);
}
$("launch").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) openSheet(b.dataset.tab); });
$("closeSheet").addEventListener("click", () => $("sheet").close());
$("sheet").addEventListener("click", (e) => { if (e.target === $("sheet")) $("sheet").close(); });  // click outside the box
const td = (label, html, cls = "") => `<td class="${cls}" data-label="${label}"><span>${html}</span></td>`;
function flashTab(name) {
  const b = document.querySelector(`#launch [data-tab="${name}"]`);
  if (!b) return;
  b.classList.remove("flash"); void b.offsetWidth; b.classList.add("flash");
}
function showTab(name) {
  tab = name;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  document.querySelector("#tabs button.on")?.scrollIntoView({ inline: "center", block: "nearest" });
  renderTab();
}
$("tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { focusKey = null; showTab(b.dataset.tab); } });

function renderHeader() {
  $("where").textContent = `${state.factory} · ${state.today}`;
  const open = state.issues.filter((i) => i.status === "open").length + state.approvals.filter((a) => a.status === "pending").length;
  $("issueCount").textContent = open || "";
  $("logCount").textContent = state.actions.length || "";
}

const pill = (text, tone) => `<span class="pill ${tone}">${esc(text)}</span>`;

function renderTab() {
  if (!state) return;
  $("panel").classList.toggle("folder-bg", tab === "sequence");
  $("panel").innerHTML = { sequence: tSequence, pipeline: tPipeline, performance: tPerformance, brand: tBrand, issues: tIssues, log: tLog }[tab]();
  if (focusKey) {
    const el = $("panel").querySelector(`[data-key="${focusKey}"]`);
    if (el) { el.classList.add("focus"); el.scrollIntoView({ block: "center", behavior: "smooth" }); }
  }
}

// Sequence: two folder tabs, Cut next and Sew next, over one list.
const SEQ = {
  cutting: { title: "Cut next", unit: "pcs of fabric in", none: "Nothing can be cut right now.",
             icon: '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4L8.1 15.9M14.5 14.5L20 20M8.1 8.1L12 12"/>' },
  sewing: { title: "Sew next", unit: "cut panels ready", none: "Nothing can be sewn right now.",
            icon: '<path d="M4 20L20 4M15 4h5v5M4 14c2-2 4 2 6 0s0-4 2-6"/>' },
};
function tSequence() {
  const tabs = Object.entries(SEQ).map(([stage, v]) => `<button class="ftab ${stage === seqTab ? "on" : ""}" data-seq="${stage}" role="tab" aria-selected="${stage === seqTab}">
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${v.icon}</svg>${v.title}<b>${state.queues[stage].length}</b></button>`).join("");
  const v = SEQ[seqTab];
  const items = state.queues[seqTab].map((q) => {
    const moved = q.m0_rank - q.rank;
    const move = moved > 0 ? `<span class="move">Up from ${q.m0_rank} in the original plan</span>`
      : moved < 0 ? `<span class="move down">Was ${q.m0_rank} in the original plan</span>` : "";
    const why = q.why.split(", ").slice(0, 2).join(", ");  // the quantity has its own column
    return `<div class="q ${q.rank === 1 ? "first" : ""}" data-key="${q.key}"><span class="rank">${q.rank}</span>
      <div class="t"><b>${esc(q.name)}</b><span>${esc(why[0].toUpperCase() + why.slice(1))}</span>${move}</div>
      <div class="amt"><strong>${num(q.available)}</strong><small>${v.unit}</small></div></div>`;
  }).join("") || `<p class="empty">${v.none}</p>`;
  const wait = state.waiting[seqTab].map((w) => `<p class="wait">Waiting: ${esc(w.name)} (${esc(w.why)})</p>`).join("");
  return `<p class="lead">Ranked by today’s demand: the product closest to running out of stock goes first, as long as its fabric or cut panels are ready.</p>
    <div class="ftabs" role="tablist">${tabs}</div><div class="fbody">${items}${wait}</div>`;
}

function tPipeline() {
  const rows = state.lines.map((l) => {
    const w = (n) => (100 * n / l.order_qty).toFixed(1) + "%";
    return `<tr data-key="${l.key}"><td><b>PO ${esc(l.po)}</b> ${esc(l.style)}<small>${esc(l.colour)} · order ${num(l.order_qty)}</small>
      <div class="bar"><i class="b-disp" style="width:${w(l.dispatched)}"></i><i class="b-pack" style="width:${w(l.packed - l.dispatched)}"></i>
      <i class="b-sewn" style="width:${w(l.sewn - l.packed)}"></i><i class="b-panel" style="width:${w(l.panels_ready)}"></i>
      <i class="b-fabric" style="width:${w(l.fabric_to_cut)}"></i></div></td>
      ${td("Fabric to cut", num(l.fabric_to_cut) + (l.fabric_eta ? `<small>more due ${esc(l.fabric_eta)}</small>` : ""), "n")}
      ${td("Cut", `${num(l.cut)}<small>${num(l.panels_ready)} panels ready</small>`, "n")}
      ${td("Sewn", num(l.sewn), "n")}${td("Packed", num(l.packed), "n")}${td("Dispatched", num(l.dispatched), "n")}</tr>`;
  }).join("");
  return `<p class="lead">Every order line on the floor, in pieces. Most urgent first.</p>
    <div class="legend"><span><i class="b-disp"></i>Dispatched</span><span><i class="b-pack"></i>Packed</span><span><i class="b-sewn"></i>Sewn</span>
    <span><i class="b-panel"></i>Cut panels ready</span><span><i class="b-fabric"></i>Fabric in-house, to cut</span></div>
    <table class="g3"><thead><tr><th>Order line</th><th class="n">Fabric to cut</th><th class="n">Cut</th><th class="n">Sewn</th><th class="n">Packed</th><th class="n">Dispatched</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function tPerformance() {
  const block = (stage) => {
    const p = state.performance[stage], pc = state.pace[stage], days = state.days[stage];
    const top = Math.max(pc.target, ...days.map((d) => d.qty)) * 1.08, base = pc.target * 0.5;  // axis starts at half the target
    const h = (q) => Math.max(3, 100 * (q - base) / (top - base)).toFixed(1);
    const cols = days.map((d) => `<div class="col ${d.qty >= pc.target ? "hit" : ""} ${d.day === "Today" ? "today" : ""}"
      style="height:${h(d.qty)}%" title="${esc(d.day)}: ${num(d.qty)} pcs, ${d.seq_pct}% in sequence"></div>`).join("");
    const m = (label, value, sub, tone) => `<div class="metric"><label>${label}</label><strong class="${tone ? "t-" + tone : ""}">${value}</strong><small>${sub}</small></div>`;
    return `<div><h2>${stage[0].toUpperCase() + stage.slice(1)}</h2>
      <div class="metrics">${m("Pace this month", p.pace_pct + "%", `${num(p.avg_per_day)} a day`, p.pace_pct >= 100 ? "green" : "amber")}
      ${m("Sequence followed", p.sequence_pct + "%", "of pieces", p.sequence_pct >= 85 ? "green" : "amber")}</div>
      <div class="metrics">${m("Fixed target", num(pc.target), "a day, set by management")}
      ${m("Catch-up pace", num(pc.catch_up), `a day for ${pc.days_left} days`)}
      ${m("Today", num(pc.today), pc.today ? (pc.gap >= 0 ? `${num(pc.gap)} above target` : `${num(-pc.gap)} short`) : "not logged yet", pc.today ? (pc.met ? "green" : "amber") : "")}</div>
      <div class="chart"><div class="target" style="bottom:${h(pc.target)}%"><span>target ${num(pc.target)}</span></div>${cols}</div>
      <p class="small">Pieces a day this month. Green days met the target. The scale starts at ${num(base)}.</p></div>`;
  };
  return `<p class="lead">Two targets: the fixed one from management, and the pace needed to clear this month’s backlog in the days left.</p>
    <div class="two">${block("cutting")}${block("sewing")}</div>`;
}

function tBrand() {
  const rows = state.lines.map((l) => {
    const o = l.outlook;
    const slip = o.slip_days == null ? pill("no date", "red") : o.slip_days > 0 ? pill(`${o.slip_days} days late`, "amber")
      : pill(o.slip_days === 0 ? "on time" : `${-o.slip_days} days early`, "green");
    const out = o.stockout_days ? pill(`${o.stockout_days} days without stock`, "red") : pill("stock lasts", "green");
    const d = l.demand_shift_pct;
    return `<tr data-key="${l.key}"><td><b>PO ${esc(l.po)}</b> ${esc(l.style)}<small>${esc(l.colour)}</small></td>
      ${td("Stock cover", `${l.cover_days} days<small>${d > 0 ? "+" : ""}${d}% vs plan</small>`, "n")}
      ${td("Promised", esc(o.promised))}${td("Projected", `<b>${esc(o.projected)}</b>`)}
      ${td("Against promise", slip)}${td("Until delivery", out)}</tr>`;
  }).join("");
  return `<p class="lead">What the brand’s planners see. Each delivery date is recalculated from work actually logged on the floor, not from an estimate.</p>
    <table class="g2"><thead><tr><th>Order line</th><th class="n">Stock cover</th><th>Promised</th><th>Projected</th><th>Against promise</th><th>Until delivery</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function tIssues() {
  const aps = state.approvals.map((a) => `<div class="q"><div style="flex:1"><b>${esc(a.text)}</b><span>${esc(a.old)} → ${esc(a.new)}</span></div>
    ${a.status === "pending" ? `<div class="btns" style="margin:0"><button data-do="approve:${a.id}">Approve</button><button data-do="reject:${a.id}">Reject</button></div>`
      : pill(a.status, a.status === "approved" ? "green" : "red")}</div>`).join("");
  const iss = state.issues.map((i) => `<tr><td><b>${esc(i.kind)}</b><small>${esc(i.detail)}</small></td>${td("Order line", esc(i.order))}
    ${td("Pieces", i.pcs ? num(i.pcs) : "all", "n")}${td("Fixed by", esc(i.fixed_by))}${td("Status", pill(i.status, "amber"))}</tr>`).join("");
  return `<h2>Waiting for the merchandiser</h2><p class="lead">The agent cannot change a promised date. A person approves it here.</p>
    ${aps || `<p class="empty">Nothing is waiting for approval.</p>`}
    <h2 style="margin-top:16px">Issues holding up orders</h2>
    ${iss ? `<table class="g2"><thead><tr><th>Issue</th><th>Order line</th><th class="n">Pieces</th><th>Fixed by</th><th>Status</th></tr></thead><tbody>${iss}</tbody></table>`
      : `<p class="empty">No issues logged. Try: “PO 4502 wine red fabric rejected, new fabric by 22 December.”</p>`}`;
}

function tLog() {
  const tone = { save: "green", brand: "amber", issue: "amber", approval: "amber", check: "red", sequence: "amber" };
  const name = { save: "Saved", brand: "Brand", issue: "Issue", approval: "Approval", check: "Stopped", sequence: "Sequence" };
  const rows = [...state.actions].reverse().map((a) => `<div class="logrow"><time>${esc(a.time)}</time>
    <span class="k">${pill(name[a.kind] || a.kind, tone[a.kind] || "grey")}</span><span>${esc(a.text)}</span></div>`).join("");
  return `<p class="lead">Everything the agent has done in this session, newest first.</p>${rows || `<p class="empty">No actions yet.</p>`}`;
}

$("panel").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-do]");
  if (b) send({ type: "do", do: b.dataset.do });
  const f = e.target.closest("button[data-seq]");
  if (f) { seqTab = f.dataset.seq; focusKey = null; renderTab(); }
});

// ----------------------------------------------------------------- audio
const WORKLET = `class Cap extends AudioWorkletProcessor {
  constructor() { super(); this.out = []; this.t = 0; this.prev = 0; this.e = 0; this.ratio = sampleRate / 16000; }
  process(inputs) {
    const ch = inputs[0][0]; if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      const s = ch[i];
      while (this.t <= 1) { const v = this.prev + (s - this.prev) * this.t; this.out.push(v); this.e += v * v; this.t += this.ratio; }
      this.t -= 1; this.prev = s;
    }
    if (this.out.length >= 1600) {
      const pcm = new Int16Array(this.out.length);
      for (let i = 0; i < pcm.length; i++) { const v = Math.max(-1, Math.min(1, this.out[i])); pcm[i] = v < 0 ? v * 0x8000 : v * 0x7fff; }
      this.port.postMessage({ pcm: pcm.buffer, rms: Math.sqrt(this.e / pcm.length) }, [pcm.buffer]);
      this.out = []; this.e = 0;
    }
    return true;
  }
}
registerProcessor("cap", Cap);`;

async function startMic() {
  playCtx = playCtx || new AudioContext({ sampleRate: 24000 });
  await playCtx.resume();
  try {
    // The browser's own echo cancelling and noise suppression do the noise work here.
    micStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
    micCtx = new AudioContext();
    await micCtx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" })));
    micNode = new AudioWorkletNode(micCtx, "cap");
    micNode.port.onmessage = (m) => {
      if (!voiceOn) return;
      ws.send(m.data.pcm);
      $("mic").style.setProperty("--lvl", Math.min(1, m.data.rms * 9).toFixed(2));
      if (m.data.rms > 0.02) { lastSpeech = performance.now(); awaiting = true; }
    };
    micCtx.createMediaStreamSource(micStream).connect(micNode);
  } catch (err) {
    status("No microphone here. You can type, and the reply is still spoken.", 6000);
    showText(true);
  }
}
function stopMic() {
  micStream?.getTracks().forEach((t) => t.stop());
  micCtx?.close(); micStream = micCtx = micNode = null;
  $("mic").style.setProperty("--lvl", 0);
}
function setVoice(on) {
  voiceOn = on;
  $("mic").classList.toggle("on", on); $("mic").setAttribute("aria-pressed", on);
  $("micLabel").textContent = !on ? "Tap to talk" : micStream ? "Listening… tap to stop" : "Connected. Tap to stop";
  $("liveDot").classList.toggle("on", on);
  if (on) navigator.wakeLock?.request("screen").then((l) => (wake = l)).catch(() => {});
  else { wake?.release().catch(() => {}); wake = null; stopMic(); flushAudio(); }
}

function onAudio(buf) {
  if (!playCtx) return;
  const now = performance.now();
  if (awaiting && lastSpeech) { showLatency(now - lastSpeech); awaiting = false; }
  else if (typedAt) { showLatency(now - typedAt); }
  typedAt = 0;
  const pcm = new Int16Array(buf), f = new Float32Array(pcm.length);
  for (let i = 0; i < pcm.length; i++) f[i] = pcm[i] / 32768;
  const ab = playCtx.createBuffer(1, f.length, 24000);
  ab.copyToChannel(f, 0);
  const src = playCtx.createBufferSource();
  src.buffer = ab; src.connect(playCtx.destination);
  playAt = Math.max(playAt, playCtx.currentTime + 0.03);
  src.start(playAt); playAt += ab.duration;
  playing.push(src); src.onended = () => { playing = playing.filter((s) => s !== src); };
}
function flushAudio() { playing.forEach((s) => { try { s.stop(); } catch (e) {} }); playing = []; playAt = 0; }
function showLatency(ms) {
  if (ms < 80 || ms > 15000) return;
  const el = $("latency");
  $("latencyValue").textContent = `${(ms / 1000).toFixed(1)} s`;
  el.className = "chip " + (ms < 1500 ? "fast" : ms > 3000 ? "slow" : "");
}

// -------------------------------------------------------------- controls
// Short messages pop up above the buttons and fade. Pass 0 to keep one on screen.
let toastTimer;
function status(text, ms = 3800) {
  const el = $("status");
  el.textContent = text; el.hidden = !text;
  clearTimeout(toastTimer);
  if (text && ms) toastTimer = setTimeout(() => (el.hidden = true), ms);
}

$("mic").addEventListener("click", async () => {
  if (voiceOn) { send({ type: "stop" }); setVoice(false); return; }
  if (!voiceReady) { status("Voice is not connected on this server yet."); return; }
  $("micLabel").textContent = "Connecting…";
  await startMic();
  send({ type: "start" });
});

function sayText(text) {
  if (!text) return;
  if (!voiceOn) {  // typing or tapping a phrase starts the session by itself
    if (!voiceReady) { status("Voice is not connected on this server yet."); return; }
    pendingText = text; $("mic").click(); return;
  }
  addNode("div", "say user", esc(text));
  typedAt = performance.now(); awaiting = false;
  send({ type: "text", text });
}
$("typed").addEventListener("submit", (e) => { e.preventDefault(); sayText($("text").value.trim()); $("text").value = ""; });

// Typing is tucked behind the Type button: speaking is the main way in.
function showText(open) {
  $("dock").classList.toggle("typing", open);
  if (open) $("text").focus();
}
$("openText").addEventListener("click", () => showText(true));
$("closeText").addEventListener("click", () => showText(false));

// Ideas: the full list of example phrases.
$("ideasBtn").addEventListener("click", () => $("ideas").showModal());
$("closeIdeas").addEventListener("click", () => $("ideas").close());
$("ideas").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-say]");
  if (b) { $("ideas").close(); sayText(b.dataset.say); }
  else if (e.target === $("ideas")) $("ideas").close();  // click outside the box
});

// The "⋯" menu holds the two things that are rarely needed: clear chat and reset.
function showMenu(open) { $("menu").hidden = !open; $("menuBtn").setAttribute("aria-expanded", open); }
$("menuBtn").addEventListener("click", (e) => { e.stopPropagation(); showMenu($("menu").hidden); });
document.addEventListener("click", () => showMenu(false));
$("reset").addEventListener("click", () => { setVoice(false); send({ type: "reset" }); });

// Clears what is on screen only. Cards still waiting for an answer (confirm, approve) stay.
function clearChat(everything) {
  const keep = everything ? [] : [...$("stream").querySelectorAll(".cardx")].filter((c) => c.querySelector(".btns"));
  $("stream").innerHTML = "";
  liveBubble.user = liveBubble.agent = null;
  if (keep.length) keep.forEach((c) => $("stream").appendChild(c));
  else $("stream").innerHTML = INTRO;
}
$("clearChat").addEventListener("click", () => { clearChat(false); status("Chat cleared. Saved work stays saved."); });

// Lets a tester drive the tools from the console when the server allows it: floor("get_next_up", {stage: "sewing"})
window.floor = (tool, args = {}) => direct && send({ type: "direct", tool, args });

connect();
