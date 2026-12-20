/* ORISTERA non-invasive client-side error telemetry (recursion-safe).
 * Captures: window.onerror, unhandledrejection, and failed fetch() calls
 * (HTTP >= 400 or HTTP 200 JSON with ok:false / success:false / error).
 */
(function () {
  "use strict";
  if (window.__oristeraTelemetryInstalled) return;
  window.__oristeraTelemetryInstalled = true;

  var ENDPOINT = "/api/telemetry/client-error";
  var MAX_PER_PAGE = 15;
  var DEDUPE_MS = 10000;
  var sentCount = 0;
  var inFlight = false;
  var isUnloading = false;
  var recent = {};

  function markUnloading() {
    isUnloading = true;
    try { window.__oristeraIsUnloading = true; } catch (_) {}
  }

  function clearUnloading() {
    isUnloading = false;
    try { window.__oristeraIsUnloading = false; } catch (_) {}
  }

  function isAbortedOrUnloading(err) {
    if (isUnloading) return true;
    try {
      if (window.parent && window.parent !== window && window.parent.__oristeraIsUnloading) return true;
    } catch (_) {}
    if (!err) return false;
    if (err.name === "AbortError") return true;
    var msg = String(err.message || err || "").toLowerCase();
    if (err.name && msg.indexOf("aborted") !== -1) return true;
    return false;
  }

  window.addEventListener("beforeunload", markUnloading, { capture: true });
  window.addEventListener("pagehide", markUnloading, { capture: true });
  window.addEventListener("pageshow", clearUnloading);

  function shouldIgnoreUrl(url) {
    if (!url) return false;
    var s = String(url);
    return (
      s.indexOf(ENDPOINT) !== -1 ||
      s.indexOf("/api/presence/") !== -1 ||
      s.indexOf("/api/telemetry/") !== -1 ||
      s.indexOf("/api/audit-log") !== -1
    );
  }

  function report(payload) {
    try {
      if (inFlight || sentCount >= MAX_PER_PAGE) return;
      var msg = String((payload && payload.message) || "").slice(0, 420);
      var key = (payload.kind || "") + "|" + (payload.api_url || "") + "|" + msg.slice(0, 120);
      var now = Date.now();
      if (recent[key] && now - recent[key] < DEDUPE_MS) return;
      recent[key] = now;
      sentCount += 1;

      var body = JSON.stringify({
        kind: payload.kind || "js_error",
        page: (location.pathname + location.search).slice(0, 160),
        message: msg,
        api_url: payload.api_url ? String(payload.api_url).slice(0, 200) : "",
        status: typeof payload.status === "number" ? payload.status : null,
        stack: payload.stack ? String(payload.stack).slice(0, 900) : "",
      });

      if (navigator.sendBeacon) {
        var blob = new Blob([body], { type: "application/json" });
        if (navigator.sendBeacon(ENDPOINT, blob)) return;
      }

      if (origFetch) {
        inFlight = true;
        origFetch(ENDPOINT, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: body,
          keepalive: true,
        })
          .catch(function () {})
          .finally(function () {
            inFlight = false;
          });
      }
    } catch (_) {
      inFlight = false;
    }
  }

  var origFetch = typeof window.fetch === "function" ? window.fetch.bind(window) : null;

  window.addEventListener("error", function (evt) {
    try {
      var msg = (evt && evt.message) || "Script error";
      if (msg === "ResizeObserver loop limit exceeded" || msg === "ResizeObserver loop completed with undelivered notifications.") {
        return;
      }
      var stack = evt && evt.error && evt.error.stack ? evt.error.stack : "";
      var src = evt && evt.filename ? evt.filename + ":" + (evt.lineno || 0) : "";
      report({ kind: "js_error", message: msg + (src ? " (" + src + ")" : ""), stack: stack });
    } catch (_) {}
  });

  window.addEventListener("unhandledrejection", function (evt) {
    try {
      var reason = evt ? evt.reason : null;
      if (isAbortedOrUnloading(reason)) return;
      var msg = reason ? (reason.message || String(reason)) : "Unhandled Promise rejection";
      var stack = reason && reason.stack ? reason.stack : "";
      report({ kind: "unhandledrejection", message: msg, stack: stack });
    } catch (_) {}
  });

  if (origFetch) {
    window.fetch = function (input, init) {
      var url = "";
      try {
        url = typeof input === "string" ? input : (input && input.url ? input.url : "");
      } catch (_) {}
      var ignore = shouldIgnoreUrl(url);
      var promise = origFetch(input, init);
      if (ignore) return promise;
      return promise.then(
        function (resp) {
          try {
            if (!resp || isAbortedOrUnloading(null)) return resp;
            if (resp.status >= 400 && resp.status !== 401) {
              // Server already logs HTTP 409 for /task-workspace/api/* in flask_hooks.py
              if (resp.status === 409 && String(url || "").indexOf("/task-workspace/api/") !== -1) {
                return resp;
              }
              report({
                kind: "fetch_error",
                api_url: url,
                status: resp.status,
                message: "HTTP " + resp.status + " " + url,
              });
            } else if (resp.status >= 200 && resp.status < 300) {
              var ct = (resp.headers && resp.headers.get && resp.headers.get("content-type")) || "";
              if (ct.indexOf("application/json") !== -1 && typeof resp.clone === "function") {
                resp
                  .clone()
                  .json()
                  .then(function (data) {
                    if (!data || typeof data !== "object") return;
                    if (data.ok === false || data.success === false || data.error) {
                      var errTxt = data.error || data.message || "ok=false";
                      report({
                        kind: "fetch_error",
                        api_url: url,
                        status: resp.status,
                        message: String(errTxt),
                      });
                    }
                  })
                  .catch(function () {});
              }
            }
          } catch (_) {}
          return resp;
        },
        function (err) {
          try {
            if (!isAbortedOrUnloading(err)) {
              report({
                kind: "fetch_error",
                api_url: url,
                message: (err && err.message) || "Network error",
              });
            }
          } catch (_) {}
          throw err;
        }
      );
    };
  }
})();
