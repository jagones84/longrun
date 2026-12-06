"use strict";
(function(){
  const $ = (id)=>document.getElementById(id);
  const BASE = "";
  const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const state = {
    token: localStorage.getItem("sf_token") || new URLSearchParams(location.search).get("token") || "",
    sid: null, sessions: [], models: [], plan: null, graph: null,
    ctx: null, status: null, offline: false,
    events: [], evTimes: [], lastEventAt: 0
  };
  if (new URLSearchParams(location.search).get("token")) {
    localStorage.setItem("sf_token", state.token);
  }

  /* ---------------- API ---------------- */
  function authQS(){ return state.token ? "token=" + encodeURIComponent(state.token) : ""; }
  async function api(path, opts){
    const url = BASE + path + (path.includes("?") ? "&" : "?") + authQS();
    const r = await fetch(url, Object.assign({headers: state.token ? {Authorization:"Bearer "+state.token} : {}}, opts||{}));
    if (!r.ok) { const e = new Error("HTTP " + r.status); e.status = r.status; throw e; }
    return r.json();
  }

  /* ---------------- format ---------------- */
  const pad = (n)=>String(n).padStart(2,"0");
  function clockUTC(){
    const d = new Date();
    return pad(d.getUTCHours())+":"+pad(d.getUTCMinutes())+":"+pad(d.getUTCSeconds())+" UTC";
  }
  function hhmmss(ts){
    const d = new Date((ts||0)*1000);
    return pad(d.getHours())+":"+pad(d.getMinutes())+":"+pad(d.getSeconds());
  }
  function esc(s){ return String(s==null?"":s).replace(/[&<>"]/g, c=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;"}[c])); }
  function short(s, n){ s = String(s==null?"":s); return s.length>n ? s.slice(0,n-1)+"…" : s; }

  /* ---------------- header ---------------- */
  function renderHeader(){
    $("clock").textContent = clockUTC();
    const st = state.status || {};
    $("ver").textContent = st.version || "—";
    $("defmodel").textContent = short(st.default_model || "—", 26);
    const led = $("led"), conn = $("conn");
    if (state.offline){ led.className = state.demo ? "led warn" : "led off"; conn.textContent = state.demo ? "DEMO" : "OFFLINE"; }
    else if (state.status){ led.className="led on"; conn.textContent="ONLINE"; }
    else { led.className="led off"; conn.textContent="LINK…"; }
    $("offline").hidden = !state.offline;
    $("offline").textContent = state.demo ? "demo telemetry (opt-in)" : "offline — no backend data";
    $("footRight").textContent = "node " + location.host + " · " + (state.demo ? "demo" : (state.offline ? "offline" : "live"));
  }

  /* ---------------- gauges ---------------- */
  function gaugeSVG(pct, color, id){
    pct = Math.max(0, Math.min(100, pct||0));
    const R = 42, C = 2*Math.PI*R, off = C*(1-pct/100);
    return '<div class="gauge">'
      + '<svg viewBox="0 0 100 100">'
      + '<circle cx="50" cy="52" r="'+R+'" fill="none" stroke="rgba(255,255,255,.10)" stroke-width="7"/>'
      + '<circle cx="50" cy="52" r="'+R+'" fill="none" stroke="'+color+'" stroke-width="7" stroke-linecap="round"'
      + ' stroke-dasharray="'+C.toFixed(1)+'" stroke-dashoffset="'+off.toFixed(1)+'" transform="rotate(-90 50 52)"'
      + ' style="filter:drop-shadow(0 0 5px '+color+')"/>'
      + '</svg>'
      + '<div class="gv" id="'+id+'">'+Math.round(pct)+'%</div>'
      + '</div>';
  }
  function renderVitals(){
    const st = state.status || {};
    const mem = (st.telemetry && st.telemetry.memory) || {};
    const memPct = mem.total_gb ? (mem.used_gb/mem.total_gb*100) : 0;
    const ctx = state.ctx || {};
    const ctxPct = ctx.pct || 0;
    const tools = st.tools || {}; const toolPct = tools.registered ? (tools.enabled/tools.registered*100) : 0;
    const runs = st.runs || {}; const runPct = Math.min(100, (runs.active||0)/8*100);
    $("gauges").innerHTML =
      gaugeSVG(memPct, memPct>85?"#dd6f63":"#74a9c7", "g-mem")
      + gaugeSVG(ctxPct, ctxPct>75?"#d9a441":"#5fbf8a", "g-ctx")
      + gaugeSVG(toolPct, "#cf8a4a", "g-tool")
      + gaugeSVG(runPct, "#d9a441", "g-run")
      .replace(/<div class="gv"/g, '<div class="gv" data-gv')
    ;
    // labels under each gauge
    const labels = ["MEMORY","CONTEXT","TOOLS","RUNS"];
    const gvs = $("gauges").querySelectorAll(".gauge");
    gvs.forEach((g,i)=>{
      const lbl = document.createElement("div"); lbl.className="gl"; lbl.textContent = labels[i]||"";
      g.appendChild(lbl);
    });
    const mm = mem.total_gb ? (mem.used_gb.toFixed(1)+" / "+mem.total_gb.toFixed(0)+" GB") : "n/a";
    $("coreMem").textContent = mm;
    // JAG-224/JAG-307: show the ACTIVE SESSION's plan counts, not the dead legacy
    // tasks.json board (it accumulated 173 phantom "open" tasks). And count only
    // TRULY-open steps — `superseded`/`cancelled` are CLOSED states, so the old
    // `!== "done"` rule showed "3 open" for a session whose every step was closed.
    const _gn = (state.graph && state.graph.nodes) || [];
    const _OPEN = ["todo", "doing", "blocked"];
    // JAG-431c: derive ONLY from the REAL session graph — the legacy tasks.json
    // fallback (st.tasks) resurrected phantom "173 open" counts.
    const _tasksChip = (state.sid && !state.offline)
      ? (_gn.length ? (_gn.filter(n => _OPEN.includes(String(n.status))).length + " open / " + _gn.length)
                    : "0 open / 0")
      : "—";
    const chips = [
      ["TASKS", _tasksChip],
      ["APPROVALS", (st.approvals? (st.approvals.pending+" pending") : "—")],
      ["SANDBOX", (st.sandbox? st.sandbox.backend : "—")],
      ["ROUTER", (st.router? "up" : "—")],
      ["CTX", (ctx.display && ctx.display.short) ? ctx.display.short : (ctx.budget_tokens? (ctx.tokens_used+"/"+ctx.budget_tokens) : "—")]
    ];
    $("chips").innerHTML = chips.map(c=>'<span class="chip">'+c[0]+' <b>'+esc(c[1])+'</b></span>').join("");
    $("vitals-ts").textContent = state.offline ? "demo" : (st.ts? "t="+st.ts : "");
    // reactor
    const load = Math.max(memPct, runPct, 6);
    $("coreLoad").textContent = Math.round(load)+"%";
    const core = $("coreCore"), glow = $("coreGlow");
    const s = 0.75 + Math.min(1, load/100)*0.7;
    core.setAttribute("r", (16*s).toFixed(1));
    core.setAttribute("fill", load>85?"#dd6f63":(load>60?"#d9a441":"#e7e9ee"));
    glow.setAttribute("opacity", (0.35+Math.min(1,load/100)*0.6).toFixed(2));
  }

  /* ---------------- models ---------------- */
  function renderModels(){
    const ms = state.models || [];
    $("models-count").textContent = ms.length ? ms.length+" aliases" : "";
    $("modelGrid").innerHTML = ms.map(m=>{
      const loaded = m.loaded || m.status==="loaded";
      return '<div class="model">'
        + '<div class="mn"><span class="led '+(loaded?"on":"off")+'"></span>'+esc(short(m.alias,30))+'</div>'
        + '<div class="mm"><span>window '+(m.n_ctx? (m.n_ctx/1024|0)+"k":"—")+'</span><span>'+esc(loaded?"loaded":"unloaded")+'</span></div>'
        + '</div>';
    }).join("") || '<div class="gempty">no models</div>';
  }

  /* ---------------- sessions ---------------- */
  function renderSessions(){
    const ss = state.sessions || [];
    $("sess-count").textContent = ss.length ? ss.length+"" : "";
    $("sessList").innerHTML = ss.map(s=>{
      const sel = s.id===state.sid;
      return '<div class="sess" role="option" tabindex="0" aria-selected="'+(sel?"true":"false")+'" data-id="'+esc(s.id)+'">'
        + '<span class="id">'+esc(s.id.slice(0,8))+'</span>'
        + '<span>'+esc(short(s.title,22))+'</span>'
        + '<span class="meta">'+esc(s.messages||0)+' msg · '+esc(s.age||"")+'</span>'
        + '</div>';
    }).join("") || '<div class="gempty">no sessions</div>';
    cmdSessionLabel();
  }

  /* ---------------- graph ---------------- */
  function layoutGraph(nodes){
    const byId = {}; nodes.forEach(n=>byId[n.id]=n);
    const depth = {};
    const nodesById = byId;
    function d(id, seen){
      if (depth[id]!=null) return depth[id];
      seen = seen||{}; if (seen[id]) return 0; seen[id]=1;
      const n = nodesById[id]; if (!n) return 0;
      let best = 0;
      (n.deps||[]).forEach(p=>{ if (nodesById[p]) best = Math.max(best, d(p, seen)+1); });
      depth[id] = best; return best;
    }
    nodes.forEach(n=>d(n.id));
    const cols = {};
    nodes.forEach(n=>{ const c=depth[n.id]||0; (cols[c]=cols[c]||[]).push(n); });
    const maxCol = Math.max(0, ...Object.keys(cols).map(Number));
    const pos = {};
    const CW = 200/(maxCol+1);
    Object.keys(cols).forEach(c=>{
      const arr = cols[c]; const CH = 100/(arr.length+1);
      arr.forEach((n,i)=>{ pos[n.id] = {x:(Number(c)+0.5)*CW, y:(i+1)*CH}; });
    });
    return pos;
  }
  const STATUS_COLOR = {done:"#5fbf8a", doing:"#74a9c7", blocked:"#dd6f63", cancelled:"#6d7480", todo:"#9aa1ae"};
  function renderGraph(){
    const svg = $("graphSvg"); svg.setAttribute("viewBox","0 0 200 100");
    const empty = $("graphEmpty");
    const g = state.graph || {};
    const nodes = (g.nodes||[]).filter(n=>!n.parent).slice(0,40);
    $("graph-goal").textContent = g.goal ? short(g.goal, 22) : "";
    if (!nodes.length){
      svg.innerHTML = ""; empty.hidden = false; $("graphDetail").textContent = "—";
      return;
    }
    empty.hidden = true;
    const pos = layoutGraph(nodes);
    let s = "";
    nodes.forEach(n=> (n.deps||[]).forEach(p=>{
      if (pos[p] && pos[n.id]) s += '<line class="glink" x1="'+pos[p].x+'" y1="'+pos[p].y+'" x2="'+pos[n.id].x+'" y2="'+pos[n.id].y+'"/>';
    }));
    nodes.forEach(n=>{
      const p = pos[n.id]; const c = STATUS_COLOR[n.status]||"#7f9ac0";
      const r = n.status==="doing" ? 4.0 : 3.0;
      s += '<g class="gnode" data-id="'+esc(n.id)+'" tabindex="0" role="button" aria-label="'+esc(n.label)+' ('+esc(n.status)+')">'
        + '<circle cx="'+p.x+'" cy="'+p.y+'" r="'+r+'" fill="'+c+'" opacity=".92" style="filter:drop-shadow(0 0 3px '+c+')"/>'
        + '<text x="'+p.x+'" y="'+(p.y+5.4)+'" text-anchor="middle">'+esc(short(n.id,4))+'</text></g>';
    });
    svg.innerHTML = s;
  }

  /* ---------------- feed ---------------- */
  function pushEvent(ev){
    state.events.push(ev);
    if (state.events.length > 200) state.events.shift();
    state.lastEventAt = Date.now();
    const now = Date.now(); state.evTimes.push(now);
    while (state.evTimes.length && now - state.evTimes[0] > 5000) state.evTimes.shift();
    const box = $("feed");
    const row = document.createElement("div");
    const kind = String(ev.kind||"event");
    const kclass = "k-" + kind.replace(/[^a-z]/gi,"").toLowerCase();
    row.className = "ev "+kclass;
    row.innerHTML = '<span class="t">'+hhmmss(ev.ts || Date.now()/1000)+'</span>'
      + '<span class="k">'+esc(kind)+'</span>'
      + '<span class="m">'+esc(evSummary(ev))+'</span>';
    box.appendChild(row);
    while (box.children.length > 200) box.removeChild(box.firstChild);
    box.scrollTop = box.scrollHeight;
    $("feed-count").textContent = state.events.length+"";
    $("evRate").textContent = (state.evTimes.length/5).toFixed(1);
  }
  function evSummary(ev){
    const parts = [];
    ["message","msg","text","label","title","tool","node","session","run","goal","error","name","id","status"]
      .forEach(k=>{ if (ev[k]!=null && ev[k]!=="") parts.push(k+"="+ev[k]); });
    if (!parts.length){ const ks = Object.keys(ev).filter(k=>k!=="kind"&&k!=="ts").slice(0,4);
      ks.forEach(k=>parts.push(k+"="+JSON.stringify(ev[k]))); }
    return short(parts.join(" · "), 120);
  }

  /* ---------------- command console (JAG-210) ---------------- */
  state.chat = { es: null, run: false, buf: null, cursor: null, think: null };
  function cmdOutEl(){ return $("cmdOut"); }
  function cmdScroll(){ const o = cmdOutEl(); o.scrollTop = o.scrollHeight; }
  function cmdClearCursor(){ if (state.chat.cursor){ try{ state.chat.cursor.remove(); }catch(e){} state.chat.cursor = null; } }
  function cmdSys(text, cls){
    const o = cmdOutEl(); cmdClearCursor();
    state.chat.buf = null; state.chat.think = null;
    const d = document.createElement("div"); d.className = "sys " + (cls||""); d.textContent = text;
    o.appendChild(d); cmdScroll();
  }
  function cmdUser(text){
    const o = cmdOutEl(); cmdClearCursor();
    state.chat.buf = null; state.chat.think = null;
    const d = document.createElement("div"); d.className = "you"; d.textContent = text;
    o.appendChild(d); cmdScroll();
  }
  function cmdEnsureAI(){
    if (state.chat.buf) return state.chat.buf;
    const o = cmdOutEl();
    const d = document.createElement("div"); d.className = "ai";
    const span = document.createElement("span"); d.appendChild(span);
    const cur = document.createElement("span"); cur.className = "cmd-cursor"; d.appendChild(cur);
    o.appendChild(d);
    state.chat.buf = span; state.chat.cursor = cur;
    return span;
  }
  function cmdDelta(channel, text){
    if (channel === "think"){
      const o = cmdOutEl();
      if (!state.chat.think){
        cmdClearCursor();
        const d = document.createElement("div"); d.className = "think";
        state.chat.think = document.createElement("span"); d.appendChild(state.chat.think);
        o.appendChild(d);
      }
      state.chat.think.textContent += text;
      cmdScroll(); return;
    }
    state.chat.think = null;
    const span = cmdEnsureAI();
    span.textContent += text;
    if (state.chat.cursor){ try{ state.chat.cursor.remove(); }catch(e){} span.parentNode.appendChild(state.chat.cursor); }
    cmdScroll();
  }
  function cmdTool(tool, ok){
    const o = cmdOutEl(); cmdClearCursor();
    state.chat.buf = null; state.chat.think = null;
    const chip = document.createElement("span");
    chip.className = "tc" + (ok === true ? " ok" : (ok === false ? " bad" : ""));
    chip.textContent = "\u2699 " + tool + (ok === true ? " \u2713" : (ok === false ? " \u2717" : ""));
    o.appendChild(chip); o.appendChild(document.createTextNode(" ")); cmdScroll();
  }
  function setCmdRunning(run){
    state.chat.run = run;
    $("cmdSend").disabled = run;
    $("cmdAbort").disabled = !run;
    $("cmdHint").textContent = run ? "transmitting…" : "idle";
    $("cmdHint").style.color = run ? "var(--amber)" : "";
  }
  function cmdSessionLabel(){
    $("cmd-sess").textContent = state.sid ? ("sess " + String(state.sid).slice(0,10)) : "";
  }
  function transmit(){
    if (state.chat.run) return;
    const inp = $("cmdInput");
    let raw = (inp.value || "").trim();
    if (!raw) return;
    let mode = "";
    if (/^\/goal\b/i.test(raw)){ mode = "&mode=goal"; raw = raw.replace(/^\/goal[\s:]*/i, "").trim(); }
    inp.value = "";
    if (state.offline){ demoTransmit(raw, mode); return; }
    if (!state.token){ requireToken(); cmdSys("link required \u2014 enter the API token", "err"); return; }
    cmdUser((mode ? "\ud83c\udfaf /goal " : "") + raw);
    cmdSys("\u25b8 uplink open\u2026");
    setCmdRunning(true);
    const sid = state.sid || "";
    const url = "/api/chat/stream?message=" + encodeURIComponent(raw)
      + (sid ? "&session=" + encodeURIComponent(sid) : "")
      + mode + (authQS() ? "&" + authQS() : "");
    let es;
    try { es = new EventSource(url); } catch(e){ cmdSys("uplink failed: " + e, "err"); setCmdRunning(false); return; }
    state.chat.es = es;
    const adopt = (s)=>{ if (s && !state.sid){ state.sid = s; renderSessions(); loadGraph(); loadContext(); } cmdSessionLabel(); };
    es.addEventListener("chat.run", e=>{ try{ adopt(JSON.parse(e.data).session); }catch(_){} });
    es.addEventListener("chat.delta", e=>{ try{ const d = JSON.parse(e.data); adopt(d.session); cmdDelta(d.channel, d.text); }catch(_){} });
    es.addEventListener("tool.call", e=>{ try{ cmdTool(JSON.parse(e.data).tool); }catch(_){} });
    es.addEventListener("tool.result", e=>{ try{ const d = JSON.parse(e.data); cmdTool(d.tool || "?", d.ok); }catch(_){} });
    es.addEventListener("graph.node.added", ()=>{ loadGraph(); });
    es.addEventListener("graph.node.updated", ()=>{ loadGraph(); });
    es.addEventListener("plan.update", ()=>{ loadGraph(); });
    es.addEventListener("chat.done", ()=>{ loadContext(); });
    es.addEventListener("error", e=>{
      if (e && typeof e.data === "string" && e.data){
        let msg = "stream error"; try{ const d = JSON.parse(e.data); if (d && d.error) msg = d.error; }catch(_){}
        cmdSys("\u2716 " + msg, "err");
      }
      endTurn(false);
    });
    es.addEventListener("done", ()=>{ endTurn(true); });
  }
  function endTurn(refresh){
    // JAG-299: an abort in demo mode used to leave the fake "typing" interval
    // running (endTurn never cleared it), so pixels kept streaming after Abort.
    if (demoTyping){ clearInterval(demoTyping); demoTyping = null; }
    if (!state.chat.run && !state.chat.es) return;
    const es = state.chat.es; state.chat.es = null;
    try { if (es) es.close(); } catch(e){}
    cmdClearCursor();
    if (state.chat.buf && !state.chat.buf.textContent){ try{ state.chat.buf.parentNode.remove(); }catch(e){} }
    state.chat.buf = null; state.chat.think = null;
    setCmdRunning(false);
    cmdSys("\u25b8 uplink closed");
    if (refresh){ loadGraph(); loadContext(); loadSessions(); }
  }
  function abortTurn(){
    const sid = state.sid;
    if (state.offline){ cmdSys("\u25b8 abort (demo)"); endTurn(false); return; }
    if (!sid) return;
    fetch(BASE + "/api/chat/abort?" + authQS(), {
      method: "POST",
      headers: state.token ? {Authorization:"Bearer " + state.token, "Content-Type":"application/json"} : {"Content-Type":"application/json"},
      body: JSON.stringify({session: sid})
    }).catch(()=>{});
    cmdSys("\u25b8 abort transmitted");
  }
  let demoTyping = null;
  function demoTransmit(raw, mode){
    cmdUser((mode ? "\ud83c\udfaf /goal " : "") + raw);
    setCmdRunning(true);
    pushEvent({kind:"agent.run", ts:Date.now()/1000, session:"demo0001", message:"demo directive: " + raw});
    const reply = "Acknowledged. Directive received and parsed \u2014 all subsystems nominal. Executing \u201c"
      + raw.slice(0, 48) + "\u201d at full thrust. Telemetry is live on the Event Stream panel and the "
      + "task graph has been updated. Awaiting your next command, Commander.";
    let i = 0;
    cmdSys("\u25b8 uplink open\u2026 (demo)");
    demoTyping = setInterval(()=>{
      if (i === 6) cmdSys("\u25b8 resolving intent\u2026");
      if (i === 14){ cmdTool("fs.read"); cmdTool("memory"); pushEvent({kind:"tool.call", ts:Date.now()/1000, tool:"fs.read", session:"demo0001"}); }
      if (i < reply.length){ cmdDelta("answer", reply[i]); i++; }
      else { clearInterval(demoTyping); demoTyping = null; endTurn(false); }
    }, 16);
  }
  function wireConsole(){
    $("cmdSend").addEventListener("click", transmit);
    $("cmdAbort").addEventListener("click", abortTurn);
    $("cmdInput").addEventListener("keydown", (e)=>{
      if (e.key === "Enter" && !e.shiftKey){ e.preventDefault(); transmit(); }
      else if (e.key === "Escape"){ e.preventDefault(); abortTurn(); }
    });
    document.addEventListener("keydown", (e)=>{ if (e.key === "Escape" && state.chat.run) abortTurn(); });
    cmdSessionLabel();
  }

  /* ---------------- offline demo ---------------- */
  let demoT = 0;
  function demoStatus(){
    demoT += 1;
    const w = (a,b)=>a+Math.sin(demoT/9)*b;
    return {
      version:"1.0.0-demo", default_model:"qwen-3.8-27b-uncensored-q8",
      telemetry:{memory:{used_gb:w(58,7), total_gb:121.7}},
      plan:{goal:"DEMO OPERATION", steps:6}, tasks:{total:12, open:5},
      sandbox:{backend:"bwrap"}, tools:{registered:54, enabled:20},
      approvals:{pending:1}, runs:{active:1, total:3}, router:"http://127.0.0.1:8080", ts:Math.floor(Date.now()/1000)
    };
  }
  const DEMO_MODELS = ["qwen-3.8-27b-uncensored-q8","glm-5.3-flash-iq2","deepseek-v4-flash-uncensored-q2"].map((a,i)=>({alias:a,status:i===0?"loaded":"unloaded",loaded:i===0,n_ctx:262144}));
  let demoTimer = null;
  // JAG-431c: the deck used to FABRICATE every gauge/graph/session on ANY backend
  // hiccup (or on file://). That is a mirror of nothing real. Demo is now OPT-IN
  // (`?demo=1`); a real failure shows an explicit EMPTY offline state instead.
  function wantDemo(){ try { return new URLSearchParams(location.search).get("demo")==="1"; } catch(e){ return false; } }
  function enterOffline(){
    state.offline = true; state.demo = false;
    state.status = null; state.models = []; state.ctx = null;
    state.graph = null; state.sessions = [];
    renderAll(); renderHeader();
  }
  function enterDemo(){
    if (state.offline) return;
    state.offline = true; state.demo = true;
    state.status = demoStatus(); state.models = DEMO_MODELS;
    state.ctx = {pct:41, tokens_used:106000, budget_tokens:258048, display:{short:"ctx 106k/258k · 41%"}};
    state.graph = {goal:"DEMO OPERATION", nodes:[
      {id:"n1",label:"scan perimeter",status:"done",deps:[]},
      {id:"n2",label:"acquire target",status:"done",deps:["n1"]},
      {id:"n3",label:"plot intercept",status:"doing",deps:["n2"]},
      {id:"n4",label:"deploy probe",status:"todo",deps:["n2"]},
      {id:"n5",label:"verify telemetry",status:"todo",deps:["n3","n4"]}
    ]};
    state.sessions = [{id:"demo0001",title:"demo flight",messages:12,age:"2 min"},{id:"demo0002",title:"survey",messages:4,age:"9 min"}];
    renderAll();
    let i = 0;
    demoTimer = setInterval(()=>{
      state.status = demoStatus(); state.ctx.pct = 30+ (i%40);
      pushEvent({kind:["tool.call","plan.update","task.done","agent.run"][i%4], ts:Date.now()/1000, tool:["fs.read","memory","skills","subagent"][i%4], session:"demo0001", message:"demo telemetry frame "+(++i)});
      renderVitals(); renderHeader();
    }, 1200);
  }
  function exitDemo(){ const was = state.offline; state.offline = false; state.demo = false; if (demoTimer){clearInterval(demoTimer); demoTimer=null;} if (was){ connectFeed(); loadGraph(); } }

  /* ---------------- data loops ---------------- */
  async function loadStatus(){
    try {
      state.status = await api("/api/status"); exitDemo();
      // JAG-210: a transient 401 (e.g. right after a server restart) shows the
      // link bar; once the link is healthy again, hide it.
      $("linkbar").hidden = true;
      renderHeader(); renderVitals();
    } catch(e){ if (e.status===401) requireToken(); else if (wantDemo()) enterDemo(); else enterOffline(); }
  }
  async function loadModels(){
    // JAG-431c: read the REAL model catalogue (/api/models), not a fabricated
    // status.models. Map to the fields this deck renders.
    try {
      const d = await api("/api/models");
      const flat = [];
      (d.providers || []).forEach(p => (p.models || []).forEach(m => flat.push({
        alias: m.id, ref: m.ref || (p.id + ":" + m.id), n_ctx: m.context_length || 0,
        loaded: !!m.loaded, provider: p.id, local: !!p.local,
      })));
      state.models = flat; renderModels();
    } catch(e){ /* keep the last real list; never fabricate */ }
  }
  async function loadContext(){
    if (state.offline || !state.sid) return;
    try { state.ctx = await api("/api/context?session="+encodeURIComponent(state.sid)); renderVitals(); } catch(e){}
  }
  async function loadGraph(){
    if (state.offline || !state.sid){ state.graph = null; renderGraph(); renderVitals(); return; }
    // JAG-431c: the REAL todo list is the per-session task graph — NOT the legacy
    // global /api/plan board (it accumulated phantom open tasks).
    try { state.graph = await api("/api/sessions/"+encodeURIComponent(state.sid)+"/graph"); }
    catch(e){ state.graph = null; }
    renderGraph();
    renderVitals();  // JAG-224: refresh the TASKS chip from the session graph
  }
  async function loadSessions(){
    try {
      const d = await api("/api/sessions"); state.sessions = d.sessions||[];
      if (!state.sid && state.sessions.length) state.sid = state.sessions[0].id;
      renderSessions(); exitDemo();
    } catch(e){ if (e.status!==401){ if (wantDemo()) enterDemo(); else enterOffline(); } }
  }
  // JAG-295-fix: /api/feed emits NAMED SSE frames (`event: chat.run` …), so
  // `es.onmessage` (the default "message" type) never fired — the Event Stream
  // panel and EVT/s stayed empty forever. Subscribe to the named kinds instead.
  const FEED_KINDS = ["chat.run","chat.user","chat.delta","tool.call","tool.result",
    "graph.node.added","graph.node.updated","plan.update","tasks.update","chat.done",
    "error","done","fs.write","approval.request","approval.resolved","approval.decided",
    "checkpoint.created","rules.update","workspace.update","agent.control"];
  let feedEs = null;
  function connectFeed(){
    if (state.offline || !state.token) return;
    if (feedEs && feedEs.readyState !== 2) return;   // already open/connecting
    try {
      const es = new EventSource("/api/feed?" + authQS());
      feedEs = es;
      FEED_KINDS.forEach(k => es.addEventListener(k, (m)=>{ try{ pushEvent(JSON.parse(m.data)); }catch(e){} }));
      es.addEventListener("backlog", (m)=>{ try{
        // JAG-295-fix: the durable log can be huge; replaying ALL of it (each
        // pushEvent forces a reflow) would freeze the main thread. The feed is a
        // live tail — take only the most recent slice.
        const arr = JSON.parse(m.data); const list = Array.isArray(arr) ? arr : [arr];
        list.slice(-200).forEach(ev => pushEvent(ev));
      }catch(e){} });
      es.onerror = ()=>{};
    } catch(e){}
  }

  /* ---------------- token ---------------- */
  function requireToken(){ $("linkbar").hidden = false; renderHeader(); }
  function connect(){
    const v = $("tok").value.trim(); if (!v) return;
    state.token = v; localStorage.setItem("sf_token", v);
    if (feedEs){ try{ feedEs.close(); }catch(e){} feedEs = null; }  // re-auth the feed with the new token
    $("linkbar").hidden = true; boot();
  }

  /* ---------------- boot ---------------- */
  function renderAll(){ renderHeader(); renderVitals(); renderModels(); renderSessions(); renderGraph(); }
  async function boot(){
    exitDemo();
    if (wantDemo()){ enterDemo(); return; }          // JAG-431c: opt-in only
    if (location.protocol === "file:"){ enterOffline(); return; }  // no backend here
    await loadStatus();
    await loadModels(); renderModels();
    await loadSessions();
    await loadGraph();
    await loadContext();
    connectFeed();
  }

  /* ---------------- events ---------------- */
  $("linkBtn").addEventListener("click", ()=>{ $("linkbar").hidden = !$("linkbar").hidden; if(!$("linkbar").hidden) $("tok").focus(); });
  $("connect").addEventListener("click", connect);
  $("tok").addEventListener("keydown", (e)=>{ if (e.key==="Enter") connect(); });
  wireConsole();
  $("sessList").addEventListener("click", (e)=>{ const el=e.target.closest(".sess"); if(el){ state.sid=el.dataset.id; renderSessions(); loadGraph(); loadContext(); } });
  $("sessList").addEventListener("keydown", (e)=>{ if((e.key==="Enter"||e.key===" ")&&e.target.closest(".sess")){ e.preventDefault(); e.target.closest(".sess").click(); } });
  $("graphSvg").addEventListener("click", (e)=>{ const g=e.target.closest(".gnode"); if(!g) return; const n=(state.graph&&state.graph.nodes||[]).find(x=>x.id===g.dataset.id); if(n) $("graphDetail").textContent = n.id+" · "+n.status+" · "+(n.label||""); });
  $("graphSvg").addEventListener("keydown", (e)=>{ if(e.key==="Enter"||e.key===" "){ const g=e.target.closest(".gnode"); if(g){ e.preventDefault(); g.dispatchEvent(new MouseEvent("click",{bubbles:true})); } } });

  /* ---------------- starfield ---------------- */
  (function stars(){
    if (REDUCED) return;
    const cv = $("stars"), ctx = cv.getContext("2d"); let w,h,pts=[];
    function resize(){ w=cv.width=innerWidth; h=cv.height=innerHeight;
      const n = Math.min(190, Math.floor(w*h/14000)); pts = [];
      for(let i=0;i<n;i++) pts.push({x:Math.random()*w,y:Math.random()*h,z:Math.random()*0.8+0.2,s:Math.random()*0.6+0.2});
    }
    function frame(){
      ctx.clearRect(0,0,w,h);
      for(const p of pts){ p.y += p.z*0.18; if(p.y>h){ p.y=0; p.x=Math.random()*w; }
        ctx.globalAlpha = 0.35+p.z*0.5; ctx.fillStyle = p.z>0.7?"#a7ecff":"#7f9ac0";
        ctx.fillRect(p.x, p.y, p.s, p.s); }
      ctx.globalAlpha=1; requestAnimationFrame(frame);
    }
    addEventListener("resize", resize); resize(); frame();
  })();

  /* ---------------- loops ---------------- */
  setInterval(()=>{ $("clock").textContent = clockUTC(); }, 1000);
  setInterval(loadStatus, 5000);
  setInterval(loadSessions, 15000);
  setInterval(()=>{ loadGraph(); loadContext(); }, 8000);
  document.addEventListener("visibilitychange", ()=>{ if(!document.hidden) loadStatus(); });

  boot();
})();
