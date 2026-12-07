/* ---------------------------------------------------------------- Feed --- */

// M4: cross-module imports
import { $, esc } from './01-api.js';

/* bb6b46322604: the panel used to stay VOID until a live event arrived after connect
   (the SSE `backlog` replay + the /api/feed/recent backlog were both ignored).
   Now it paints the recent backlog first, then prepends live events. */
class FeedView {
  constructor(api, onSync){ this.api = api; this.onSync = onSync; this.es = null; }
  line(kind, d){
    d = d || {};
    const f = $("feed"); if (!f) return;
    const empty = f.querySelector(".empty");
    if (empty) empty.remove();
    f.insertAdjacentHTML("afterbegin", '<div><b>' + esc(kind) + '</b> ' + esc(d.session ? String(d.session).slice(0,8) : "") + ' ' + esc(d.text || d.label || d.title || d.tool || "") + '</div>');
    while (f.childElementCount > 100) f.removeChild(f.lastChild);
  }
  paintBacklog(evts){
    const f = $("feed"); if (!f) return;
    (evts || []).slice().reverse().forEach(e => this.line(e.kind || e.type || "event", e));
    if (!f.childElementCount) f.innerHTML = '<div class="empty">no events yet — harness activity appears here live</div>';
  }
  connect(){
    if (window.parent !== window) {
      const shared = new EventTarget();
      let acknowledged = false, fallback = false;
      this.es = shared;
      this.bindFeed(shared);
      const receive = (e) => {
        if (e.origin !== location.origin || e.source !== window.parent || fallback || !e.data) return;
        if (e.data.type === "longrun-feed-ack") {
          acknowledged = true;
          if (e.data.connected === false) {
            if (shared.onerror) shared.onerror();
          } else if (shared.onopen) shared.onopen();
        } else if (acknowledged && e.data.type === "longrun-feed-event" &&
                   typeof e.data.kind === "string" && typeof e.data.data === "string") {
          shared.dispatchEvent(new MessageEvent(e.data.kind, {data: e.data.data}));
        } else if (acknowledged && e.data.type === "longrun-feed-disconnected") {
          if (shared.onerror) shared.onerror();
        }
      };
      window.addEventListener("message", receive);
      try { window.parent.postMessage({type: "longrun-feed-subscribe"}, location.origin); } catch (_) {}
      setTimeout(() => {
        if (acknowledged) return;
        fallback = true;
        window.removeEventListener("message", receive);
        this.connectDirect();
      }, 1000);
      return;
    }
    this.connectDirect();
  }
  connectDirect(){
    try { this.es = this.api.es("/api/feed"); } catch(e){ return; }
    this.bindFeed(this.es);
  }
  bindFeed(es){
    es.addEventListener("backlog", (e) => {
      let arr = []; try { arr = JSON.parse(e.data); } catch(_){}
      this.paintBacklog(arr);
    });
    ["chat.run","chat.user","tool.call","tool.result","graph.node.added","graph.node.updated","graph.plan_dropped","plan.update","chat.done","error"].forEach(k => es.addEventListener(k, (e) => {
      let d = {}; try { d = JSON.parse(e.data); } catch(_){}
      this.line(k, d); }));
    ["agent.updated","agent.released","teams.updated","roles.update","session.updated","session.renamed","session.created","session.deleted","architect.done"].forEach(k =>
      es.addEventListener(k, () => { if (this.onSync) this.onSync(); }));
    es.onopen = () => $("led").classList.add("on");
    es.onerror = () => {
      $("led").classList.remove("on");
      // the backlog replay only arrives on a working stream — when the SSE
      // channel itself fails, fall back to the JSON backlog so the panel is
      // never void for a transport reason.
      this.api.get("/api/feed/recent?limit=40").then(r => this.paintBacklog((r && r.events) || [])).catch(() => {
        const f = $("feed");
        if (f && !f.childElementCount) f.innerHTML = '<div class="empty">feed unreachable — retrying…</div>';
      });
    };
    // belt + braces: even with the stream open, paint the JSON backlog first
    // so the panel has content before the first live event lands.
    this.api.get("/api/feed/recent?limit=40").then(r => {
      const f = $("feed");
      if (f && !f.childElementCount) this.paintBacklog((r && r.events) || []);
    }).catch(() => {});
  }
}

// M4: module exports
export { FeedView };
