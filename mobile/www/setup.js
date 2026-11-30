// First-run screen of the Android shell. Asks for the server address once,
// checks it answers /api/health, then hands the WebView over to <server>/app/.
// If the server later fails to load, Capacitor brings us back here (errorPath).
(function () {
  "use strict";

  // Fill this in before a demo build to show the "Demo server" button.
  // Leave it empty and the button stays hidden.
  var DEMO_URL = "";

  var KEY = "oc.server";
  var FAILED_KEY = "oc.failed"; // set by error.html when the server page did not load
  var stale = false; // true once the user taps "Server badlo" during the launch check

  var $ = function (id) { return document.getElementById(id); };
  var form = $("setupForm"), input = $("url"), goBtn = $("goBtn"), demoBtn = $("demoBtn");
  var msg = $("msg"), waitBox = $("waitBox");

  function read(k) { try { return localStorage.getItem(k) || ""; } catch (e) { return ""; } }
  function write(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode, fine */ } }
  function drop(k) { try { localStorage.removeItem(k); } catch (e) { /* same */ } }

  // plain http is only ok for a server on the phone or the emulator host
  function isLocalHost(h) {
    return h === "localhost" || h === "127.0.0.1" || h === "10.0.2.2";
  }

  // "opencounter.in/app/" -> "https://opencounter.in", or "" if it makes no sense
  function clean(raw) {
    var s = (raw || "").trim();
    if (!s) return "";
    if (!/^https?:\/\//i.test(s)) s = "https://" + s;
    var u;
    try { u = new URL(s); } catch (e) { return ""; }
    if (u.protocol === "http:" && !isLocalHost(u.hostname)) return "";
    var path = u.pathname.replace(/\/+$/, "").replace(/\/app$/, "");
    return u.origin + path;
  }

  function say(text, bad) {
    msg.textContent = text;
    msg.className = bad ? "msg bad" : "msg";
  }

  function showForm(prefill, error) {
    waitBox.hidden = true;
    form.hidden = false;
    if (prefill) input.value = prefill;
    if (error) say(error, true);
    goBtn.disabled = false;
  }

  // The shell page lives on https://localhost, so a normal fetch to the server
  // is cross-origin and the server sends no CORS headers. The native HTTP
  // plugin skips CORS; plain fetch is the fallback when testing in a browser.
  function getJson(url) {
    var cap = window.Capacitor;
    var http = cap && cap.isNativePlatform && cap.isNativePlatform() && cap.Plugins && cap.Plugins.CapacitorHttp;
    if (http) {
      return http.request({ url: url, method: "GET", connectTimeout: 8000, readTimeout: 8000 })
        .then(function (r) {
          if (r.status < 200 || r.status >= 300) throw new Error("status " + r.status);
          return typeof r.data === "string" ? JSON.parse(r.data) : r.data;
        });
    }
    var ctl = "AbortController" in window ? new AbortController() : null;
    var t = ctl && setTimeout(function () { ctl.abort(); }, 8000);
    return fetch(url, { cache: "no-store", signal: ctl ? ctl.signal : undefined })
      .then(function (r) {
        if (!r.ok) throw new Error("status " + r.status);
        return r.json();
      })
      .finally(function () { if (t) clearTimeout(t); });
  }

  function check(base) {
    return getJson(base + "/api/health").then(function (j) {
      if (!j || typeof j !== "object" || !("stt" in j)) throw new Error("not opencounter");
      return true;
    });
  }

  function open(base) {
    write(KEY, base);
    location.replace(base + "/app/");
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var base = clean(input.value);
    if (!base) {
      say(/^http:\/\//i.test(input.value.trim())
        ? "Sirf https:// wala address chalega. Server ko HTTPS par chalaiye."
        : "Address sahi nahi laga. Aisa likhiye: https://opencounter.example.in", true);
      input.focus();
      return;
    }
    goBtn.disabled = true;
    say("Server check kar rahe hain...");
    check(base).then(function () {
      say("Mil gaya, app khul raha hai...");
      open(base);
    }).catch(function () {
      goBtn.disabled = false;
      say("Is address par OpenCounter server nahi mila. Address aur internet check kariye.", true);
    });
  });

  if (DEMO_URL) {
    demoBtn.hidden = false;
    demoBtn.addEventListener("click", function () {
      input.value = DEMO_URL;
      say("");
      input.focus();
    });
  }

  $("changeBtn").addEventListener("click", function () {
    stale = true;
    showForm(read(KEY));
  });

  // Launch: if a server is saved, try it straight away. If error.html sent us
  // back here, loading failed, so show the form instead of bouncing in a loop.
  var saved = read(KEY);
  var failed = read(FAILED_KEY) === "1";
  drop(FAILED_KEY);

  if (!saved) {
    showForm("");
  } else if (failed) {
    showForm(saved, "Server nahi khula. Dobara koshish kariye ya address badaliye.");
  } else {
    $("waitUrl").textContent = saved;
    waitBox.hidden = false;
    check(saved).then(function () {
      if (!stale) open(saved);
    }).catch(function () {
      if (!stale) showForm(saved, "Server se jud nahi paye. Internet check kariye ya address badaliye.");
    });
  }
})();
