/* CloudGuard browser monitoring: page views, Core Web Vitals (LCP, INP, CLS, FCP, TTFB), page load time and JavaScript errors.
 * <script src="https://YOUR-CLOUDGUARD/api/v1/rum.js" data-key="cgb_..." data-app="shop" defer></script>
 * No cookies, no personal data: query strings and fragments are never sent, the session id lives only in sessionStorage. */
(function () {
  "use strict";
  var me = document.currentScript || document.querySelector('script[data-key][src*="rum.js"]');
  if (!me || window.__cloudguardRum) return;
  window.__cloudguardRum = true;
  var key = me.getAttribute("data-key"), app = me.getAttribute("data-app") || location.hostname;
  var base = me.getAttribute("data-endpoint") || new URL(me.src).origin;
  var url = base + "/api/v1/rum/collect?key=" + encodeURIComponent(key || "");
  var sample = parseFloat(me.getAttribute("data-sample") || "1");
  if (!key || Math.random() > sample) return;
  var session;
  try { session = sessionStorage.getItem("cg_rum_sid"); if (!session) { session = Math.random().toString(36).slice(2) + Date.now().toString(36); sessionStorage.setItem("cg_rum_sid", session); } } catch (e) { session = "anon"; }
  var queue = [], errorsSent = 0, timer = null;
  function page() { return location.pathname || "/"; }
  function push(ev) { ev.page = ev.page || page(); queue.push(ev); if (queue.length >= 20) flush(); else if (!timer) timer = setTimeout(flush, 5000); }
  function flush() {
    if (timer) { clearTimeout(timer); timer = null; }
    if (!queue.length) return;
    var body = JSON.stringify({ app: app, session: session, events: queue.splice(0, 50) });
    var blob = new Blob([body], { type: "text/plain" });
    if (!(navigator.sendBeacon && navigator.sendBeacon(url, blob))) {
      try { fetch(url, { method: "POST", body: body, keepalive: true, mode: "cors", headers: { "content-type": "text/plain" } }); } catch (e) { /* ignore */ }
    }
  }
  function vital(name, value) { if (value >= 0 && isFinite(value)) push({ kind: "vital", name: name, value: Math.round(name === "CLS" ? value * 1000 : value) / (name === "CLS" ? 1000 : 1) }); }

  push({ kind: "pageview" });
  // single-page apps: count client-side navigations too
  var origPush = history.pushState;
  history.pushState = function () { var r = origPush.apply(this, arguments); setTimeout(function () { push({ kind: "pageview" }); }, 0); return r; };
  window.addEventListener("popstate", function () { push({ kind: "pageview" }); });

  function observe(type, cb, opts) {
    try { var po = new PerformanceObserver(function (l) { l.getEntries().forEach(cb); }); po.observe(Object.assign({ type: type, buffered: true }, opts || {})); return po; } catch (e) { return null; }
  }
  var lcp = 0, cls = 0, inp = 0, sessVal = 0, sessFirst = 0, sessLast = 0;
  observe("largest-contentful-paint", function (e) { lcp = e.renderTime || e.loadTime || e.startTime; });
  // CLS = largest burst of layout shifts (gaps < 1s, burst < 5s), as defined by web.dev
  observe("layout-shift", function (e) {
    if (e.hadRecentInput) return;
    if (sessVal && e.startTime - sessLast < 1000 && e.startTime - sessFirst < 5000) { sessVal += e.value; }
    else { sessVal = e.value; sessFirst = e.startTime; }
    sessLast = e.startTime;
    if (sessVal > cls) cls = sessVal;
  });
  observe("event", function (e) { if (e.interactionId) inp = Math.max(inp, e.duration); }, { durationThreshold: 40 });
  observe("paint", function (e) { if (e.name === "first-contentful-paint") vital("FCP", e.startTime); });
  window.addEventListener("load", function () {
    setTimeout(function () {
      var nav = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
      if (nav) { vital("TTFB", nav.responseStart); vital("load", nav.loadEventEnd || nav.duration); }
    }, 0);
  });
  var reported = false;
  function finalVitals() {
    if (reported) return; reported = true;
    if (lcp) vital("LCP", lcp);
    vital("CLS", cls);
    if (inp) vital("INP", inp);
    flush();
  }
  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "hidden") { finalVitals(); flush(); } });
  window.addEventListener("pagehide", finalVitals);

  function err(type, message, stack) {
    if (errorsSent++ > 25) return;
    push({ kind: "error", name: String(type || "Error").slice(0, 64), message: String(message || "").slice(0, 500) + (stack ? "\n" + String(stack).slice(0, 400) : "") });
  }
  window.addEventListener("error", function (e) { if (e.error || e.message) err(e.error && e.error.name, e.message, e.error && e.error.stack); });
  window.addEventListener("unhandledrejection", function (e) { var r = e.reason || {}; err(r.name || "UnhandledRejection", r.message || String(r), r.stack); });
})();
