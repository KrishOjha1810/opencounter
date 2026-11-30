/* OpenCounter web screen. Vanilla JS, no build step, no network beyond this server.
   Contract: docs/CONTRACTS.md. Add ?mock=1 to the URL to run on fake data with no backend. */
(function () {
  "use strict";

  var MOCK = /[?&]mock=1\b/.test(location.search);

  // ---------------------------------------------------------------- state
  var S = {
    boot: null,
    sender: { order: null, owner: null },
    msgs: { order: [], owner: [] },
    orders: new Map(),
    purchases: new Map(),
    stock: new Map(),
    vouchers: new Map(),
    words: null,
    health: {},
    tallyMode: "ok",
    openMoves: null,
    seenOrders: new Set(),
    lastTranscriptMs: null
  };

  // ---------------------------------------------------------------- helpers
  function $(id) { return document.getElementById(id); }

  function h(tag, attrs) {
    var el = document.createElement(tag);
    if (attrs) {
      for (var k in attrs) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) continue;
        if (k === "class") el.className = v;
        else if (k === "text") el.textContent = v;
        else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
        else if (k === "html") el.innerHTML = v; // only used with static strings
        else el.setAttribute(k, v === true ? "" : v);
      }
    }
    for (var i = 2; i < arguments.length; i++) add(el, arguments[i]);
    return el;
  }
  function add(el, c) {
    if (c === null || c === undefined || c === false) return;
    if (Array.isArray(c)) { c.forEach(function (x) { add(el, x); }); return; }
    el.appendChild(typeof c === "object" ? c : document.createTextNode(String(c)));
  }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }

  var inr = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });
  var inr0 = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
  var inr2 = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  function rs(n) {
    if (n === null || n === undefined || isNaN(n)) return "-";
    n = Number(n);
    return "\u20B9" + (Math.round(n) === n ? inr.format(n) : inr2.format(n));
  }
  function rs0(n) { return n === null || n === undefined || isNaN(n) ? "-" : "\u20B9" + inr0.format(Math.round(Number(n))); }
  function num(n) { return n === null || n === undefined || isNaN(n) ? "-" : inr.format(Number(n)); }
  function time(ts) {
    if (!ts) return "";
    var d = new Date(ts);
    if (isNaN(d)) return "";
    return d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
  }
  function byNewest(a, b) { return String(b.created_at || "").localeCompare(String(a.created_at || "")); }

  var ICON = {
    play: '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg>',
    pause: '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6 5h4v14H6zM14 5h4v14h-4z"/></svg>',
    wave: '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M3 10h2v4H3zm4-3h2v10H7zm4-4h2v18h-2zm4 4h2v10h-2zm4 3h2v4h-2z"/></svg>',
    tick1: '<svg width="14" height="10" viewBox="0 0 14 10" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M1.5 5.2l3 3L11 1.5"/></svg>',
    tick2: '<svg width="17" height="10" viewBox="0 0 17 10" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M1 5.2l3 3L10.5 1.5M7.2 7.6l.8.6L14.5 1.5"/></svg>'
  };

  // ---------------------------------------------------------------- toasts
  function toast(text, kind, ms) {
    var t = h("div", { class: "toast " + (kind || ""), role: kind === "err" ? "alert" : "status" }, text);
    $("toasts").appendChild(t);
    setTimeout(function () { t.remove(); }, ms || (kind === "alert" ? 6000 : 3200));
  }

  function lightbox(src) {
    var lb = h("div", { class: "lightbox", role: "dialog", "aria-label": "Photo", onclick: function () { lb.remove(); } },
      h("img", { src: src, alt: "Bill photo" }));
    document.body.appendChild(lb);
  }

  // ---------------------------------------------------------------- API
  function api(path, opts) {
    opts = opts || {};
    if (MOCK) return Mock.handle(opts.method || "GET", path, opts.body);
    var init = { method: opts.method || "GET", headers: {} };
    if (opts.body instanceof FormData) init.body = opts.body;
    else if (opts.body !== undefined) {
      init.body = JSON.stringify(opts.body);
      init.headers["Content-Type"] = "application/json";
    }
    return fetch(path, init).then(function (r) {
      if (!r.ok) {
        return r.text().then(function (t) {
          var msg = t;
          try { var j = JSON.parse(t); msg = j.detail || j.error || t; } catch (e) { /* plain text */ }
          throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
        });
      }
      var ct = r.headers.get("content-type") || "";
      return ct.indexOf("json") >= 0 ? r.json() : r.text();
    });
  }
  function fail(what) {
    return function (e) { toast(what + ": " + (e && e.message ? e.message : "nahi hua"), "err"); };
  }

  // ---------------------------------------------------------------- audio playback
  // One shared element. Unlocked on the first user gesture so Safari lets bot replies auto-play.
  var player = new Audio();
  player.preload = "auto";
  var playing = { key: null, onEnd: null };
  var queue = [];
  var unlocked = false;

  function silentWavUrl() {
    var n = 800, buf = new ArrayBuffer(44 + n * 2), v = new DataView(buf);
    function s(o, str) { for (var i = 0; i < str.length; i++) v.setUint8(o + i, str.charCodeAt(i)); }
    s(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); s(8, "WAVE"); s(12, "fmt ");
    v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, 8000, true); v.setUint32(28, 16000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    s(36, "data"); v.setUint32(40, n * 2, true);
    return URL.createObjectURL(new Blob([buf], { type: "audio/wav" }));
  }
  function unlockAudio() {
    if (unlocked) return;
    unlocked = true;
    try {
      player.src = silentWavUrl();
      var p = player.play();
      if (p && p.catch) p.catch(function () { unlocked = false; });
    } catch (e) { unlocked = false; }
  }
  document.addEventListener("pointerdown", unlockAudio, { capture: true });
  document.addEventListener("keydown", unlockAudio, { capture: true });

  function playKey(key, url) {
    if (playing.key === key && !player.paused) { player.pause(); return; }
    startPlay(key, url);
  }
  function startPlay(key, url) {
    playing.key = key;
    player.src = url;
    var p = player.play();
    if (p && p.catch) p.catch(function () { playing.key = null; syncPlayButtons(); });
    syncPlayButtons();
  }
  function autoPlay(url) {
    if (!url) return;
    if (playing.key && !player.paused) { queue.push(url); return; }
    startPlay("auto:" + url, url);
  }
  player.addEventListener("ended", function () {
    playing.key = null; syncPlayButtons();
    if (queue.length) { var u = queue.shift(); startPlay("auto:" + u, u); }
  });
  player.addEventListener("pause", syncPlayButtons);
  player.addEventListener("play", syncPlayButtons);
  player.addEventListener("timeupdate", function () {
    if (!playing.key) return;
    var frac = player.duration ? player.currentTime / player.duration : 0;
    document.querySelectorAll('[data-pkey="' + cssEsc(playing.key) + '"]').forEach(function (box) { paintWave(box, frac); });
  });
  function cssEsc(s) { return String(s).replace(/["\\]/g, "\\$&"); }
  function syncPlayButtons() {
    document.querySelectorAll("[data-pkey]").forEach(function (box) {
      var on = box.getAttribute("data-pkey") === playing.key && !player.paused;
      var b = box.querySelector(".pp");
      if (b) { b.innerHTML = on ? ICON.pause : ICON.play; b.setAttribute("aria-label", on ? "Roko" : "Suniye"); }
      if (box.getAttribute("data-pkey") !== playing.key) paintWave(box, 0);
    });
  }
  function paintWave(box, frac) {
    var bars = box.querySelectorAll(".wave i");
    var upto = Math.round(frac * bars.length);
    bars.forEach(function (b, i) { b.classList.toggle("on", i < upto); });
  }

  // Voice-note bars: a fixed pseudo waveform per note, so the same note always looks the same.
  function waveBars(seed, n) {
    var x = 0;
    for (var i = 0; i < seed.length; i++) x = (x * 31 + seed.charCodeAt(i)) >>> 0;
    var w = h("span", { class: "wave", "aria-hidden": "true" }), prev = 0.5;
    for (var k = 0; k < n; k++) {
      x = (x * 1103515245 + 12345) >>> 0;
      prev = prev * 0.25 + ((x >>> 16) / 65535) * 0.75;
      var env = Math.sin(Math.PI * (k + 0.5) / n) * 0.5 + 0.5;
      w.appendChild(h("i", { style: "height:" + Math.round(4 + prev * 20 * env) + "px" }));
    }
    return w;
  }
  var durCache = {};
  function fmtDur(sec) {
    if (!isFinite(sec) || sec <= 0) return "";
    sec = Math.max(1, Math.round(sec));
    return Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0");
  }
  function fillDur(el, url) {
    if (durCache[url] !== undefined) { el.textContent = durCache[url]; return; }
    if (MOCK) return;
    var a = new Audio();
    a.preload = "metadata";
    a.addEventListener("loadedmetadata", function () {
      durCache[url] = fmtDur(a.duration);
      document.querySelectorAll('[data-durfor="' + cssEsc(url) + '"]').forEach(function (d) { d.textContent = durCache[url]; });
    });
    a.src = url;
  }
  function voiceNote(key, url, label) {
    var btn = h("button", { class: "pp", type: "button", "aria-label": "Suniye", html: ICON.play,
      onclick: function () { playKey(key, url); } });
    var dur = h("span", { class: "dur", "data-durfor": url }, "");
    fillDur(dur, url);
    return h("div", { class: "vn", "data-pkey": key, role: "group", "aria-label": label },
      btn, h("span", { class: "body" }, waveBars(url, 30), dur));
  }

  // ---------------------------------------------------------------- recording
  var MIC_OK = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
  var rec = null; // {line, recorder, chunks, stream, btns, startedAt, released, mime}

  function pickMime() {
    var list = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"];
    for (var i = 0; i < list.length; i++) {
      try { if (MediaRecorder.isTypeSupported(list[i])) return list[i]; } catch (e) { /* ignore */ }
    }
    return "";
  }
  function extFor(mime) {
    if (mime.indexOf("mp4") >= 0) return "m4a";
    if (mime.indexOf("ogg") >= 0) return "ogg";
    return "webm";
  }
  function setRecUI(line, on) {
    document.querySelectorAll('[data-mic="' + line + '"]').forEach(function (b) { b.classList.toggle("rec", on); });
    var comp = $("comp-" + line);
    comp.querySelector("form").hidden = on;
    comp.querySelector(".rec-label").hidden = !on;
    if (line === "owner") $("camBtn").hidden = on;
  }

  function startRec(line) {
    if (rec) return;
    var asked = Date.now();
    var r = { line: line, chunks: [], released: false };
    rec = r;
    setRecUI(line, true);
    navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }).then(function (stream) {
      r.stream = stream;
      if (rec !== r) { stopTracks(r); return; }
      // A permission prompt ate the press: do not send a clipped note.
      if (r.released && Date.now() - asked > 700) {
        stopTracks(r); rec = null; setRecUI(line, false);
        toast("Mic chalu ho gaya. Ab dabaa ke rakhiye aur boliye.");
        return;
      }
      var mime = pickMime();
      try { r.recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream); }
      catch (e) { r.recorder = new MediaRecorder(stream); }
      r.mime = r.recorder.mimeType || mime || "audio/webm";
      r.recorder.ondataavailable = function (ev) { if (ev.data && ev.data.size) r.chunks.push(ev.data); };
      r.recorder.onstop = function () { finishRec(r); };
      r.recorder.start();
      r.startedAt = Date.now();
      if (r.released) stopRec();
    }).catch(function (e) {
      rec = null; setRecUI(line, false);
      toast("Mic nahi mila: " + (e && e.name === "NotAllowedError" ? "permission do (allow mic)" : (e && e.message) || e), "err");
    });
  }
  function stopRec() {
    if (!rec) return;
    rec.released = true;
    if (rec.recorder && rec.recorder.state === "recording") rec.recorder.stop();
  }
  function stopTracks(r) { if (r.stream) r.stream.getTracks().forEach(function (t) { t.stop(); }); }
  function finishRec(r) {
    stopTracks(r);
    rec = null;
    setRecUI(r.line, false);
    var dur = Date.now() - (r.startedAt || Date.now());
    if (dur < 600) { toast("Bahut chhota. Mic dabaa ke rakhiye, boliye, phir chhodiye."); return; }
    var type = (r.mime || "audio/webm").split(";")[0];
    var blob = new Blob(r.chunks, { type: r.mime });
    var file = new File([blob], "voice." + extFor(type), { type: r.mime });
    send(r.line, { kind: "audio", file: file });
  }

  function wireMic(btn) {
    var line = btn.getAttribute("data-mic");
    btn.addEventListener("pointerdown", function (e) {
      if (e.button !== undefined && e.button !== 0) return;
      e.preventDefault();
      try { btn.setPointerCapture(e.pointerId); } catch (x) { /* ignore */ }
      startRec(line);
    });
    ["pointerup", "pointercancel"].forEach(function (ev) { btn.addEventListener(ev, stopRec); });
    btn.addEventListener("contextmenu", function (e) { e.preventDefault(); });
    btn.addEventListener("keydown", function (e) {
      if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); startRec(line); }
    });
    btn.addEventListener("keyup", function (e) {
      if (e.key === " " || e.key === "Enter") { e.preventDefault(); stopRec(); }
    });
  }

  // ---------------------------------------------------------------- sending
  function send(line, f) {
    var sender = S.sender[line];
    if (!sender) { toast("Pehle sender chuniye", "err"); return Promise.resolve(); }
    var fd = new FormData();
    fd.append("line", line);
    fd.append("sender", sender);
    fd.append("kind", f.kind);
    if (f.text) fd.append("text", f.text);
    if (f.button_id) fd.append("button_id", f.button_id);
    if (f.sample_id) fd.append("sample_id", f.sample_id);
    if (f.file) fd.append("file", f.file, f.file.name || "upload");
    showTyping(line, true);
    return api("/api/messages", { method: "POST", body: fd }).then(function (res) {
      if (f.kind === "button" && res && res.message_id) { taps.set(tapKey(line, res.message_id), f.text || ""); renderChat(line); }
      // The message itself arrives over the socket. Refetch if it has not shown up in a while.
      setTimeout(function () {
        if (res && res.message_id && !S.msgs[line].some(function (m) { return m.id === res.message_id; })) loadMessages(line);
      }, 2500);
    }).catch(function (e) { showTyping(line, false); fail("Bheja nahi gaya")(e); });
  }

  var typingTimers = {};
  function showTyping(line, on) {
    var chat = $("chat-" + line);
    var t = chat.querySelector(".typing");
    if (on) {
      if (!t) { t = h("div", { class: "typing", "aria-label": "Jawab aa raha hai" }, h("span", { "aria-hidden": "true" }, h("i"), h("i"), h("i")), line === "order" ? "Dukaan sun rahi hai" : "Padh rahe hain"); chat.appendChild(t); }
      toBottom(chat);
      clearTimeout(typingTimers[line]);
      typingTimers[line] = setTimeout(function () { showTyping(line, false); }, 20000);
    } else if (t) t.remove();
    renderGuide();
  }

  // ---------------------------------------------------------------- chat rendering
  function loadMessages(line) {
    var s = S.sender[line];
    if (!s) return Promise.resolve();
    return api("/api/messages?line=" + encodeURIComponent(line) + "&sender=" + encodeURIComponent(s)).then(function (list) {
      if (S.sender[line] !== s) return;
      S.msgs[line] = (list || []).slice().sort(function (a, b) { return String(a.created_at || "").localeCompare(String(b.created_at || "")); });
      renderChat(line);
    }).catch(fail("Chat load nahi hua"));
  }

  // Labels of tapped reply buttons, kept in this browser only (the server stores a tap without its label).
  var taps = (function () {
    var KEY = "oc-taps", m = {};
    try { m = JSON.parse(localStorage.getItem(KEY) || "{}") || {}; } catch (e) { m = {}; }
    function save() { try { localStorage.setItem(KEY, JSON.stringify(m)); } catch (e) { /* private mode */ } }
    return {
      get: function (k) { return m[k]; },
      set: function (k, v) { m[k] = v; save(); },
      clear: function () { m = {}; save(); }
    };
  })();
  function tapKey(line, id) { return line + ":" + (S.sender[line] || "") + ":" + id; }
  var seenMsg = { order: null, owner: null };

  function renderChat(line) {
    var chat = $("chat-" + line);
    var typing = chat.querySelector(".typing");
    clear(chat);
    var list = S.msgs[line];
    var seen = seenMsg[line];
    if (!list.length) {
      chat.appendChild(h("div", { class: "empty" }, line === "order"
        ? "Abhi koi baat nahi hui. Mic dabaa ke order boliye, ya neeche se sample awaaz bhejiye."
        : "Maal aaya ho to bataiye, stock poochiye, ya supplier bill ki photo bhejiye."));
      if (typing) chat.appendChild(typing);
      seenMsg[line] = new Set();
      renderGuide();
      return;
    }
    chat.appendChild(h("div", { class: "day" }, "Aaj"));
    var last = list[list.length - 1];
    var liveId = last.direction === "out" && last.buttons && last.buttons.length && !taps.get(tapKey(line, "q" + last.id)) ? last.id : null;
    var lastOutIdx = -1;
    list.forEach(function (m, i) { if (m.direction === "out") lastOutIdx = i; });
    list.forEach(function (m, i) {
      var prev = list[i - 1];
      var first = !prev || prev.direction !== m.direction;
      var isNew = seen && !seen.has(m.id);
      var el = bubble(line, m, { first: first, read: m.direction === "in" && i < lastOutIdx });
      if (isNew) el.classList.add("new");
      chat.appendChild(el);
      if (m.buttons && m.buttons.length) {
        var bx = replyButtons(line, m, m.id === liveId);
        if (isNew) bx.classList.add("new");
        chat.appendChild(bx);
      }
    });
    seenMsg[line] = new Set(list.map(function (m) { return m.id; }));
    if (typing) chat.appendChild(typing);
    toBottom(chat);
    renderGuide();
  }

  // Heights settle after fonts, images and durations load, so pin to the bottom a few times.
  function toBottom(chat) {
    chat.scrollTop = chat.scrollHeight;
    requestAnimationFrame(function () { chat.scrollTop = chat.scrollHeight; });
    setTimeout(function () { chat.scrollTop = chat.scrollHeight; }, 300);
  }
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () {
    ["order", "owner"].forEach(function (l) { toBottom($("chat-" + l)); });
  });

  function replyButtons(line, m, live) {
    var chosen = taps.get(tapKey(line, "q" + m.id));
    var wrap = h("div", { class: "mbtns" + (live ? " live" : ""), role: "group",
      "aria-label": live ? "Jawab chuniye" : "Purane jawab ke button (ab band)" });
    m.buttons.forEach(function (b) {
      var bb = h("button", { type: "button", class: chosen === b.label ? "chosen" : null, onclick: function () {
        if (!live) return;
        taps.set(tapKey(line, "q" + m.id), b.label);
        renderChat(line);
        send(line, { kind: "button", button_id: b.id, text: b.label });
      } }, b.label);
      if (!live) bb.disabled = true;
      wrap.appendChild(bb);
    });
    return wrap;
  }

  function bubble(line, m, o) {
    var mine = m.direction === "in";
    var el = h("div", { class: "msg " + (mine ? "me" : "bot") + (o.first ? " first" : "") + (m.alert ? " alert" : ""), "data-id": m.id });
    if (m.alert) el.appendChild(h("span", { class: "kicker" }, "Stock ki chetavni"));
    if (m.kind === "image" && m.image_url) {
      el.appendChild(h("img", { src: m.image_url, alt: mine ? "Supplier bill ki photo" : "Aapke bill ki copy", loading: "lazy", onclick: function () { lightbox(m.image_url); } }));
      if (m.text) el.appendChild(h("div", { class: "txt" }, m.text));
      if (m.document_url) el.appendChild(h("a", { class: "doc", href: m.document_url, target: "_blank", rel: "noopener" }, "PDF kholiye"));
    } else if (m.audio_url) {
      el.appendChild(voiceNote("msg:" + m.id, m.audio_url, mine ? "Bheji hui awaaz" : "Dukaan ki awaaz"));
      if (m.text) el.appendChild(h("div", { class: mine ? "heard" : "txt" }, m.text));
    } else if (m.kind === "audio") {
      el.appendChild(h("div", { class: "vn" }, h("span", { class: "pp idle", html: ICON.wave }), h("span", { class: "body" }, waveBars(String(m.id), 30), h("span", { class: "dur" }, "Awaaz"))));
      if (m.text) el.appendChild(h("div", { class: "heard" }, m.text));
    } else if (mine && m.kind === "button") {
      el.classList.add("tapped");
      el.appendChild(h("div", { class: "txt" }, m.text || taps.get(tapKey(line, m.id)) || "Button se jawab diya"));
    } else {
      el.appendChild(h("div", { class: "txt" }, m.text || ""));
    }
    var meta = h("span", { class: "meta" });
    if (mine && m.kind === "audio" && m.transcript_ms) meta.appendChild(h("span", null, "Suna " + (m.transcript_ms / 1000).toFixed(1) + "s,"));
    meta.appendChild(h("span", null, time(m.created_at)));
    if (mine) meta.appendChild(h("span", { class: "tick" + (o.read ? " read" : ""), html: o.read ? ICON.tick2 : ICON.tick1,
      title: o.read ? "Jawab aa gaya" : "Bheja" }));
    el.appendChild(meta);
    return el;
  }

  function onMessage(m, live) {
    var line = m.line;
    if (!S.msgs[line] || m.sender !== S.sender[line]) return;
    var list = S.msgs[line];
    var idx = list.findIndex(function (x) { return x.id === m.id; });
    if (idx >= 0) list[idx] = m; else list.push(m);
    if (m.direction === "out") showTyping(line, false);
    renderChat(line);
    if (m.direction === "in" && m.kind === "audio" && m.transcript_ms) setSpeed(m.transcript_ms);
    if (live && idx < 0 && m.direction === "out" && m.audio_url) autoPlay(m.audio_url);
    if (m.direction === "in" && idx < 0) showTyping(line, true);
  }

  function setSpeed(ms) {
    S.lastTranscriptMs = ms;
  }

  // Seconds from a message arriving to the bot's reply being ready
  // (speech to text, understanding, stock, bill, voice), from "timing" frames.
  function onTiming(d) {
    if (!d || d.seconds == null) return;
    var b = $("speed").querySelector("b");
    b.textContent = Number(d.seconds).toFixed(1) + " sec";
  }

  // ---------------------------------------------------------------- orders
  // Plain words for every state. Colour class: ok (done), warn (waiting on someone), bad (needs a person), info (working).
  var STATE = {
    clarifying: ["Poochh rahe hain", "warn"],
    awaiting_confirm: ["Haan ka intezaar", "warn"],
    confirmed: ["Pakka hua", "info"],
    billing: ["Bill ban raha hai", "info"],
    needs_attention: ["Malik dekhein", "bad"],
    billed: ["Bill ban gaya", "ok"],
    cancelled: ["Cancel hua", "plain"],
    not_an_order: ["Order nahi tha", "plain"]
  };
  var CONF = { sure: "Pakka", check: "Dekh lijiye", ask: "Poochna hai" };
  var LSTATUS = { short: ["Kam hai", "bad"], pending: ["Baad mein", "warn"], removed: ["Hata diya", "plain"] };
  var TALLY = {
    created: ["Tally mein gaya", "ok"], posted: ["Tally mein gaya", "ok"], ok: ["Tally mein gaya", "ok"], sent: ["Tally ko bheja", "info"],
    queued: ["Tally band hai, ruka hua", "warn"], pending: ["Tally baaki", "warn"], failed: ["Tally mein nahi gaya", "bad"], error: ["Tally mein nahi gaya", "bad"]
  };

  function stateTag(st) { var s = STATE[st] || [st || "-", "plain"]; return h("span", { class: "state " + s[1] }, s[0]); }
  function confTag(l) {
    if (l.confidence === "sure" && /^poochh/.test(l.note || "")) return h("span", { class: "conf sure" }, "Poochh ke pakka");
    return l.confidence ? h("span", { class: "conf " + l.confidence }, CONF[l.confidence] || l.confidence) : null;
  }
  function tallyTag(t) { if (!t) return null; var x = TALLY[t] || [t, "plain"]; return h("span", { class: "state " + x[1] }, x[0]); }

  function renderLedger() {
    var all = Array.from(S.orders.values());
    var att = all.filter(function (o) { return o.state === "needs_attention"; }).length;
    var billed = all.filter(function (o) { return o.state === "billed"; });
    var value = billed.reduce(function (a, o) { return a + (Number(o.total) || 0); }, 0);
    var live = all.filter(function (o) { return o.state !== "not_an_order"; }).length;
    var l = clear($("ledger"));
    if (!live) { l.textContent = "Naye order upar aayenge"; return; }
    add(l, [h("b", null, String(live)), live === 1 ? " order, " : " order, ",
      h("b", null, String(billed.length)), " bill, ", h("b", null, rs0(value)), " bikri"]);
    if (att) add(l, [", ", h("span", { class: "att" }, h("b", null, String(att)), " malik ke paas")]);
  }

  function renderOrders() {
    var box = clear($("orders"));
    var list = Array.from(S.orders.values()).sort(byNewest);
    renderLedger();
    if (!list.length) { box.appendChild(h("p", { class: "empty" }, "Abhi koi order nahi. Order line par ek awaaz bhejiye, yahan bill banta dikhega.")); renderGuide(); return; }
    list.forEach(function (o) {
      var card = orderCard(o);
      if (!S.seenOrders.has(o.id)) { if (S.seenOrders.size) card.classList.add("arrive"); S.seenOrders.add(o.id); }
      box.appendChild(card);
    });
    renderGuide();
  }

  function qtyText(q, unit) { return (q !== null && q !== undefined ? num(q) : "?") + (unit ? " " + unit : ""); }

  function orderCard(o) {
    var att = o.state === "needs_attention";
    var off = o.state === "cancelled" || o.state === "not_an_order";
    var party = o.party ? o.party.display : "Party pata nahi";
    var st = STATE[o.state] || [o.state];
    var card = h("article", { class: "entry" + (att ? " att" : "") + (o.state === "billed" ? " done" : "") + (off ? " off" : ""),
      "data-id": o.id, "aria-label": "Order, " + party + ", " + rs0(o.total) + ", " + st[0] });
    card.appendChild(h("div", { class: "ehead" },
      h("h3", null, party),
      h("span", { class: "amt" }, rs0(o.total)),
      h("div", { class: "sub" }, stateTag(o.state), tallyTag(o.tally_status), h("span", null, [shortRef(o.ref), time(o.created_at)].filter(Boolean).join(", ")))));
    if (o.transcript || o.audio_url) {
      var pp = o.audio_url ? h("button", { class: "pp", type: "button", "aria-label": "Asli awaaz suniye", html: ICON.play,
        onclick: function () { playKey("order:" + o.id, o.audio_url); } }) : null;
      card.appendChild(h("div", { class: "said", "data-pkey": o.audio_url ? "order:" + o.id : null }, pp,
        o.transcript ? h("q", { lang: "hi-Latn" }, o.transcript) : h("span", null, "Asli awaaz")));
    }

    var lines = (o.lines || []);
    if (lines.length) {
      var tb = h("tbody");
      lines.forEach(function (l) {
        var opts = (l.options || []).map(function (x) { return x.spoken; }).join(", ");
        var ls = LSTATUS[l.status];
        var asked = l.confidence === "ask" && !l.item_name;
        tb.appendChild(h("tr", { class: (l.confidence === "ask" ? "ask " : "") + (l.status === "removed" ? "removed" : "") },
          h("td", { class: "item" },
            h("b", null, l.item_name || (asked ? "Kaunsa, poochna hai" : "Pata nahi")),
            l.phrase ? h("small", { lang: "hi-Latn" }, "“" + l.phrase + "”") : null,
            opts ? h("small", null, "Vikalp: " + opts) : null,
            confTag(l),
            ls ? h("span", { class: "conf " + (ls[1] === "bad" ? "ask" : ls[1] === "warn" ? "check" : "") }, ls[0] + (l.note && l.status !== "ok" ? ", " + l.note : "")) : null),
          h("td", { class: "num" }, qtyText(l.qty, l.unit),
            l.base_qty && l.base_qty !== l.qty ? h("small", null, num(l.base_qty) + " pcs") : null),
          h("td", { class: "num hide-sm" }, rs(l.rate)),
          h("td", { class: "num" }, rs(l.amount))));
      });
      card.appendChild(h("table", { class: "lines" },
        h("thead", null, h("tr", null, h("th", { scope: "col" }, "Item"), h("th", { class: "num", scope: "col" }, "Maatra"),
          h("th", { class: "num hide-sm", scope: "col" }, "Rate"), h("th", { class: "num", scope: "col" }, "Rakam"))), tb));
    }
    if (o.attention && o.attention.length) {
      card.appendChild(h("div", { class: "attn", role: "note" }, h("b", null, "Kyon ruka"),
        h("ul", null, o.attention.map(function (a) { return h("li", null, a); }))));
    }
    var foot = h("div", { class: "efoot" });
    foot.appendChild(h("div", { class: "info" },
      h("span", null, "Kul ", h("b", null, rs(o.total))),
      o.bill_no ? h("span", null, "Bill no. ", h("b", null, String(o.bill_no))) : null));
    var acts = h("div", { class: "acts" });
    if (att) {
      acts.appendChild(h("button", { class: "btn primary", type: "button", onclick: function (e) {
        var btn = e.currentTarget;
        btn.disabled = true;
        api("/api/orders/" + encodeURIComponent(o.id) + "/bill", { method: "POST" }).then(function (r) {
          if (r && r.id) upsertOrder(r);
          toast("Bill ban raha hai");
        }).catch(function (err) { btn.disabled = false; fail("Bill nahi bana")(err); });
      } }, "Bill banao"));
    }
    if (o.state !== "billed" && !off && o.state !== "billing") {
      acts.appendChild(h("button", { class: "btn danger", type: "button", onclick: function (e) {
        var btn = e.currentTarget;
        if (!confirm("Yeh order cancel karein? (" + party + ")")) return;
        btn.disabled = true;
        api("/api/orders/" + encodeURIComponent(o.id) + "/cancel", { method: "POST" }).then(function (r) {
          if (r && r.id) upsertOrder(r);
        }).catch(function (err) { btn.disabled = false; fail("Cancel nahi hua")(err); });
      } }, "Order cancel"));
    }
    opsOrderExtras(o, card, acts);
    if (acts.children.length) foot.appendChild(acts);
    card.appendChild(foot);
    return card;
  }
  // "OC-20261129-0014" reads better as "OC-0014" on a busy desk; the full ref stays in the title.
  function shortRef(ref) {
    if (!ref) return "";
    var m = /^([A-Z]+)-\d{8}-(\d+)$/.exec(ref);
    return m ? m[1] + "-" + m[2] : ref;
  }

  function upsertOrder(o) { S.orders.set(o.id, o); renderOrders(); }

  // ---------------------------------------------------------------- purchases
  var PSTATE = { draft: ["Kaccha", "warn"], reviewing: ["Jaanch baaki", "warn"], confirmed: ["Stock mein chadha", "ok"], posted: ["Stock mein chadha", "ok"], cancelled: ["Cancel hua", "plain"] };

  function renderPurchases() {
    var box = clear($("purchases"));
    var list = Array.from(S.purchases.values()).sort(byNewest);
    if (!list.length) { box.appendChild(h("p", { class: "empty" }, "Abhi koi maal nahi aaya. Owner line par bataiye ya supplier bill ki photo bhejiye.")); renderGuide(); return; }
    list.forEach(function (p) { box.appendChild(purchaseCard(p)); });
    renderGuide();
  }

  function patchLine(p, l, body) {
    return api("/api/purchases/" + encodeURIComponent(p.id) + "/lines/" + encodeURIComponent(l.id), { method: "PATCH", body: body })
      .then(function (r) {
        if (r && r.id && r.lines) upsertPurchase(r);
        else return api("/api/purchases/" + encodeURIComponent(p.id)).then(upsertPurchase);
      }).catch(fail("Line theek nahi hui"));
  }

  function purchaseCard(p) {
    var open = p.state === "reviewing" || p.state === "draft";
    var card = h("article", { class: "entry" + (open ? "" : " done"), "data-id": p.id });
    var src = p.source === "photo" ? "bill ki photo" : p.source === "voice" ? "awaaz se" : (p.source || "");
    var ps = PSTATE[p.state] || [p.state || "-", "plain"];
    var who = p.supplier ? p.supplier.display : "Supplier pata nahi";
    card.appendChild(h("div", { class: "ehead" },
      h("div", { class: "phead2" },
        p.image_url ? h("img", { class: "pthumb", src: p.image_url, alt: "Supplier bill, bada karke dekhiye", tabindex: "0",
          onclick: function () { lightbox(p.image_url); },
          onkeydown: function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); lightbox(p.image_url); } } }) : null,
        h("div", null, h("h3", null, who),
          h("div", { class: "sub" }, h("span", { class: "state " + ps[1] }, ps[0]), tallyTag(p.tally_status),
            h("span", null, [shortRef(p.ref), src, time(p.created_at), p.ocr_ms ? "padhne mein " + (p.ocr_ms / 1000).toFixed(1) + "s" : ""].filter(Boolean).join(", "))))),
      h("span", { class: "amt" }, rs0(p.total))));

    var tb = h("tbody");
    (p.lines || []).forEach(function (l) {
      var itemCell;
      var cands = l.candidates || [];
      var skipped = !l.item_id && /chhod/.test(l.note || "");
      var extra = l.note && !skipped ? h("small", null, l.note) : null;
      if (skipped) {
        itemCell = h("td", { class: "item" }, h("b", null, "Hamara item nahi"), l.raw_text ? h("small", null, l.raw_text) : null,
          h("span", { class: "conf" }, "Chhod diya, stock mein nahi jayega"));
      } else if (open && (cands.length > 1 || (cands.length && l.confidence !== "sure") || !l.item_id)) {
        var sel = h("select", { "aria-label": "Item chuniye: " + (l.raw_text || ""), onchange: function () { if (sel.value) patchLine(p, l, { item_id: sel.value }); } });
        if (!l.item_id) sel.appendChild(h("option", { value: "" }, "Item chuniye"));
        var seen = {};
        cands.forEach(function (c) {
          seen[c.item_id] = 1;
          sel.appendChild(h("option", { value: c.item_id, selected: c.item_id === l.item_id }, c.item_name || c.item_id));
        });
        if (l.item_id && !seen[l.item_id]) sel.insertBefore(h("option", { value: l.item_id, selected: true }, l.item_name || l.item_id), sel.firstChild);
        // Every stock item, for a line the bill reader got wrong.
        var others = Array.from(S.stock.values()).filter(function (s) { return !seen[s.item_id] && s.item_id !== l.item_id; });
        if (others.length) {
          var g = h("optgroup", { label: "Baaki items" });
          others.forEach(function (s) { g.appendChild(h("option", { value: s.item_id }, s.name)); });
          sel.appendChild(g);
        }
        itemCell = h("td", { class: "item" }, sel, l.raw_text ? h("small", null, l.raw_text) : null, extra, l.confidence !== "sure" ? confTag(l) : null);
      } else {
        itemCell = h("td", { class: "item" }, h("b", null, l.item_name || "Hamara item nahi"), l.raw_text ? h("small", null, l.raw_text) : null,
          extra, l.item_name ? (l.confidence !== "sure" ? confTag(l) : null) : h("span", { class: "conf" }, "Chhod diya"));
      }
      var qtyCell = open && !skipped
        ? h("td", { class: "num" }, h("input", { type: "number", min: "0", step: "any", value: l.qty, "aria-label": "Maatra, " + (l.item_name || l.raw_text || ""),
            onchange: function (e) { var v = parseFloat(e.target.value); if (!isNaN(v)) patchLine(p, l, { qty: v }); } }), " " + (l.unit || ""),
            l.base_qty ? h("small", null, num(l.base_qty) + " pcs") : null)
        : h("td", { class: "num" }, qtyText(l.qty, l.unit), l.base_qty ? h("small", null, num(l.base_qty) + " pcs") : null);
      tb.appendChild(h("tr", { class: skipped || (!open && !l.item_id) ? "skipped" : (l.confidence === "ask" ? "ask" : "") },
        itemCell, qtyCell, h("td", { class: "num" }, rs(l.amount), h("small", null, "@ " + rs(l.rate)))));
    });
    card.appendChild(h("table", { class: "lines" },
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Item"), h("th", { class: "num", scope: "col" }, "Maatra"),
        h("th", { class: "num", scope: "col" }, "Rakam"))), tb));

    var check = null;
    var hasPrinted = p.printed_total !== null && p.printed_total !== undefined;
    if (p.total_ok === true) check = h("span", { class: "state ok" }, "Bill ka total mila");
    else if (p.total_ok === false && hasPrinted) {
      var diff = Number(p.printed_total) - Number(p.total);
      check = h("span", { class: "state warn" }, diff > 0 ? "Bill se " + rs(diff) + " kam" : "Bill se " + rs(-diff) + " zyada");
    }
    var foot = h("div", { class: "efoot" },
      h("div", { class: "info" }, h("span", null, "Kul ", h("b", null, rs(p.total))),
        hasPrinted ? h("span", null, "Bill par ", h("b", null, rs(p.printed_total))) : null, check));
    if (open) {
      foot.appendChild(h("div", { class: "acts" }, h("button", { class: "btn primary", type: "button", onclick: function (e) {
        var btn = e.currentTarget;
        btn.disabled = true;
        api("/api/purchases/" + encodeURIComponent(p.id) + "/confirm", { method: "POST" }).then(function (r) {
          if (r && r.id) upsertPurchase(r);
          toast("Maal stock mein chadh gaya");
        }).catch(function (err) { btn.disabled = false; fail("Stock mein nahi chadha")(err); });
      } }, "Stock mein chadhao")));
    }
    card.appendChild(foot);
    return card;
  }

  function upsertPurchase(p) { if (p && p.id) { S.purchases.set(p.id, p); renderPurchases(); } }

  // ---------------------------------------------------------------- stock
  var MOVE = { opening: "Shuru ka stock", purchase: "Maal aaya", sale: "Bika", adjust: "Sudhaar" };

  function cases(row, base) {
    if (!row.case_size || row.case_size <= 1 || !row.case_unit || !base) return "";
    var c = base / row.case_size;
    var r = Math.round(c * 10) / 10;
    return num(r) + " " + row.case_unit;
  }

  function renderStock() {
    var box = clear($("stock"));
    var q = ($("stockFilter").value || "").trim().toLowerCase();
    var lowOnly = $("lowOnly").checked;
    var rows = Array.from(S.stock.values()).filter(function (r) {
      if (lowOnly && !r.low) return false;
      if (!q) return true;
      return (r.name + " " + (r.spoken || "") + " " + (r.family || "")).toLowerCase().indexOf(q) >= 0;
    });
    if (!rows.length) { box.appendChild(h("p", { class: "empty" }, S.stock.size ? (q ? "“" + q + "” naam ka koi item nahi" : "Koi item kam nahi hai") : "Stock load ho raha hai")); return; }
    var fams = new Map();
    rows.forEach(function (r) { var f = r.family || "other"; if (!fams.has(f)) fams.set(f, []); fams.get(f).push(r); });
    fams.forEach(function (list, f) {
      box.appendChild(h("div", { class: "fam" }, famName(f, list)));
      list.forEach(function (r) {
        box.appendChild(stockRow(r));
        if (S.openMoves && S.openMoves.id === r.item_id) box.appendChild(movesBox(r));
      });
    });
  }
  function famName(f, list) {
    var n = list.length ? list[0].name.split(/\s+/)[0] : f;
    return n.charAt(0).toUpperCase() + n.slice(1);
  }

  function stockRow(r) {
    var neg = r.on_hand < 0 || r.available < 0;
    var sub = h("div", { class: "sub" },
      r.mrp ? h("span", null, "MRP ₹" + num(r.mrp)) : null,
      r.reserved ? h("span", null, num(r.reserved) + " rakha hai") : null,
      r.reserved ? h("span", null, num(r.on_hand) + " godown mein") : null,
      r.mrp_batch === "old" ? h("span", { class: "old" }, "Purana MRP") : null,
      r.mrp_batch === "new" ? h("span", null, "Naya MRP") : null,
      r.low ? h("span", { class: "low" }, "Kam hai" + (r.suggest_cases ? ", " + num(r.suggest_cases) + " " + (r.case_unit || "peti") + " mangaiye" : "")) : null);
    var cs = cases(r, r.available);
    return h("button", { class: "srow", type: "button", "data-item": r.item_id, "aria-expanded": S.openMoves && S.openMoves.id === r.item_id ? "true" : "false",
      "aria-label": r.name + ", " + num(r.available) + " " + (r.base_unit || "pcs") + " bacha" + (r.low ? ", kam hai" : "") + ". Entries dekhiye",
      onclick: function () { toggleMoves(r.item_id); } },
      h("span", { class: "nm" }, r.name, r.spoken ? h("small", { lang: "hi-Latn" }, r.spoken) : null),
      h("span", { class: "av" + (neg ? " neg" : "") }, h("b", null, num(r.available)), h("small", null, (r.base_unit || "pcs").toLowerCase() + (cs ? ", " + cs : ""))),
      sub);
  }

  function toggleMoves(id) {
    if (S.openMoves && S.openMoves.id === id) { S.openMoves = null; renderStock(); return; }
    S.openMoves = { id: id, list: null };
    renderStock();
    api("/api/stock/" + encodeURIComponent(id) + "/moves").then(function (list) {
      if (!S.openMoves || S.openMoves.id !== id) return;
      S.openMoves.list = list || [];
      renderStock();
    }).catch(fail("Moves load nahi hue"));
  }

  function movesBox(r) {
    var m = S.openMoves.list;
    if (!m) return h("div", { class: "moves" }, "Load ho raha hai...");
    if (!m.length) return h("div", { class: "moves" }, "Koi entry nahi");
    var rows = m.slice().sort(function (a, b) { return String(b.at || "").localeCompare(String(a.at || "")); }).slice(0, 10);
    return h("div", { class: "moves" }, h("b", null, "Pichhli entries, nayi upar"), h("table", null, h("tbody", null, rows.map(function (x) {
      var plus = x.qty_base > 0;
      return h("tr", null,
        h("td", null, MOVE[x.kind] || x.kind),
        h("td", { class: "num " + (plus ? "plus" : "minus") }, (plus ? "+" : "") + num(x.qty_base)),
        h("td", { class: "muted" }, x.actor || ""),
        h("td", { class: "muted" }, time(x.at)));
    }))));
  }

  function onStock(data) {
    var rows = Array.isArray(data) ? data : [data];
    var changed = [];
    rows.forEach(function (r) {
      if (!r || !r.item_id) return;
      var old = S.stock.get(r.item_id);
      if (!old || old.on_hand !== r.on_hand || old.reserved !== r.reserved || old.available !== r.available || old.low !== r.low) changed.push(r.item_id);
      S.stock.set(r.item_id, r);
    });
    renderStock();
    if (S.openMoves && changed.indexOf(S.openMoves.id) >= 0) { var id = S.openMoves.id; S.openMoves = null; toggleMoves(id); }
    changed.forEach(flashItem);
  }
  // ---------------------------------------------------------------- learned words
  function wordKey(w) { return w.party.id + "|" + w.phrase; }
  function onWords(list) {
    var before = S.words;
    S.words = list || [];
    if (before) {
      var was = new Set(before.filter(function (w) { return w.state === "trusted"; }).map(wordKey));
      S.words.forEach(function (w) {
        if (w.state === "trusted" && !was.has(wordKey(w))) {
          w._fresh = true;
          toast("Seekh liya: " + w.party.display + " ka '" + w.phrase + "' = " + (w.spoken || w.item_name));
        }
      });
    }
    renderWords();
  }
  function renderWords() {
    var box = clear($("words"));
    var list = S.words || [];
    if (!list.length) { box.appendChild(h("li", { class: "empty" }, S.words ? "Abhi koi shabd nahi seekha" : "Load ho raha hai")); return; }
    list.forEach(function (w) {
      var trusted = w.state === "trusted";
      box.appendChild(h("li", { class: "word" + (trusted ? " trusted" : "") + (w._fresh ? " fresh" : "") },
        h("span", { class: "wp" }, h("b", { lang: "hi-Latn" }, "“" + w.phrase + "”"), " = ", w.spoken || w.item_name),
        h("span", { class: "wi" }, w.party.display),
        h("span", { class: "ws" }, trusted ? "seekh liya" : "seekh rahe " + w.confirms + "/" + w.needed),
        h("button", { class: "wx", type: "button", title: "Bhool jao", "aria-label": w.party.display + " ka '" + w.phrase + "' bhool jao",
          onclick: function () {
            api("/api/words/" + encodeURIComponent(w.party.id) + "/" + encodeURIComponent(w.phrase), { method: "DELETE" })
              .then(function () { S.words = (S.words || []).filter(function (x) { return wordKey(x) !== wordKey(w); }); renderWords(); })
              .catch(fail("Hata nahi paaye"));
          } }, "×")));
    });
  }

  function flashItem(id) {
    var el = document.querySelector('.srow[data-item="' + cssEsc(id) + '"]');
    if (!el) return;
    el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
  }

  // ---------------------------------------------------------------- tally
  var openXml = new Set();
  function renderTally() {
    var box = clear($("vouchers"));
    var list = Array.from(S.vouchers.values()).sort(byNewest);
    if (!list.length) { box.appendChild(h("p", { class: "vch muted" }, "Abhi koi voucher nahi. Pehla bill banne par yahan dikhega.")); return; }
    list.forEach(function (v) {
      var show = openXml.has(v.id);
      // "Purchase Order" is not a purchase: no stock came in, so keep its own name
      var kind = /order/i.test(v.kind || "") ? v.kind : /purch/i.test(v.kind || "") ? "Purchase" :
        /sale/i.test(v.kind || "") ? "Sales" : (v.kind || "Voucher");
      box.appendChild(h("div", { class: "vch" },
        h("div", { class: "r1" },
          h("span", { class: "kind" }, kind + " voucher"),
          h("span", { class: "no" }, "No. " + (v.voucher_no || v.remote_id || "-")),
          h("span", { class: "when" }, time(v.created_at))),
        h("div", { class: "r2" }, tallyTag(v.status),
          v.xml ? h("button", { class: "xbtn", type: "button", "aria-expanded": show ? "true" : "false", onclick: function () {
            if (openXml.has(v.id)) openXml.delete(v.id); else openXml.add(v.id);
            renderTally();
          } }, show ? "XML chhupao" : "XML dekho") : null),
        show ? h("pre", { class: "xml" }, v.xml) : null,
        show && v.response ? h("pre", { class: "xml" }, "Tally ka jawab:\n" + v.response) : null));
    });
  }

  function renderTallyMode() {
    var on = S.tallyMode !== "off";
    $("tallySwitch").checked = on;
    $("tallySwitchLabel").textContent = on ? "Tally chalu" : "Tally band";
    var up = S.health.tally ? S.health.tally === "up" : on;
    $("tallyState").textContent = up ? "Mock Tally se juda hai. Har bill aur maal aane ka voucher yahan banta hai." : "Tally band hai. Naye bill ruke rahenge, chalu karte hi chale jayenge.";
  }

  // ---------------------------------------------------------------- health
  function renderHealth() {
    var hl = S.health || {};
    var box = clear($("health"));
    function item(label, val, title) {
      var cls = val === "ready" || val === "up" ? "ok" : val === "loading" ? "warn" : val ? "bad" : "";
      var word = { ready: "", loading: " load ho raha", off: " band", up: "", down: " band" }[val];
      if (word === undefined) word = val ? " " + val : " ?";
      box.appendChild(h("li", { class: cls, title: title + ": " + ({ ready: "taiyaar", up: "chalu", loading: "load ho raha", off: "band", down: "band" }[val] || "pata nahi") }, h("i"), label + word));
    }
    item("Sunna", hl.stt, "Awaaz se text");
    item("Bolna", hl.tts, "Hindi awaaz");
    item("Bill padhna", hl.ocr, "Bill ki photo padhna");
    item("Tally", hl.tally, "Tally");
    if (!wsOpen && !MOCK) box.appendChild(h("li", { class: "bad" }, h("i"), "Live band, jod rahe hain"));
    if (MOCK) box.appendChild(h("li", { class: "warn" }, h("i"), "Mock data"));
    renderTallyMode();
  }

  // ---------------------------------------------------------------- websocket
  var ws = null, wsOpen = false, wsTry = 0;
  function connectWS() {
    if (MOCK) return;
    var url = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws";
    try { ws = new WebSocket(url); } catch (e) { retryWS(); return; }
    ws.onopen = function () {
      var wasDown = wsTry > 0;
      wsOpen = true; wsTry = 0; renderHealth();
      if (wasDown) refreshAll();
    };
    ws.onmessage = function (ev) {
      var f;
      try { f = JSON.parse(ev.data); } catch (e) { return; }
      dispatch(f.type, f.data);
    };
    ws.onclose = function () { wsOpen = false; renderHealth(); retryWS(); };
    ws.onerror = function () { try { ws.close(); } catch (e) { /* ignore */ } };
  }
  function retryWS() {
    wsTry++;
    var delay = Math.min(15000, 500 * Math.pow(2, wsTry)) + Math.random() * 400;
    setTimeout(connectWS, delay);
  }

  function dispatch(type, data) {
    if (!data && type !== "health") return;
    switch (type) {
      case "message": onMessage(data, true); break;
      case "order": upsertOrder(data); break;
      case "purchase": upsertPurchase(data); break;
      case "stock": onStock(data); break;
      case "words": onWords(data); break;
      case "tally":
        if (data && data.mode) { S.tallyMode = data.mode; renderTallyMode(); }
        if (data && data.id) { S.vouchers.set(data.id, data); renderTally(); }
        if (Array.isArray(data)) { data.forEach(function (v) { S.vouchers.set(v.id, v); }); renderTally(); }
        break;
      case "alert": {
        var text = typeof data === "string" ? data : (data.text || data.message || "Stock alert");
        toast(text, "alert");
        if (data && data.item_id) flashItem(data.item_id);
        break;
      }
      case "health": S.health = data || {}; renderHealth(); break;
      case "timing": onTiming(data); break;
      case "udhaar": renderUdhaar(data); break;
      case "ops": opsOnFrame(data); break;
      case "reset": taps.clear(); location.reload(); break;
      default: break;
    }
  }

  // ---------------------------------------------------------------- bootstrap and setup
  function fillSelects() {
    var b = S.boot;
    var ps = $("partySel"), ss = $("staffSel");
    clear(ps); clear(ss);
    (b.parties || []).forEach(function (p) { ps.appendChild(h("option", { value: p.id }, p.display)); });
    (b.staff || []).forEach(function (s) {
      var tag = s.role === "owner" ? "malik" : s.role === "staff" ? "" : s.role;
      ss.appendChild(h("option", { value: s.phone }, s.name + (tag && s.name.indexOf(tag) < 0 ? " (" + tag + ")" : "")));
    });
    var gupta = (b.parties || []).find(function (p) { return /gupta/i.test(p.display || p.id); }) || (b.parties || [])[0];
    var owner = (b.staff || []).find(function (s) { return s.role === "owner"; }) || (b.staff || [])[0];
    if (gupta) { ps.value = gupta.id; S.sender.order = gupta.id; }
    if (owner) { ss.value = owner.phone; S.sender.owner = owner.phone; }
    ps.addEventListener("change", function () { S.sender.order = ps.value; loadMessages("order"); });
    ss.addEventListener("change", function () { S.sender.owner = ss.value; loadMessages("owner"); });
  }
  var BILLNAME = { nestle: "Nestle", parle: "Parle", hul: "HUL", cocacola: "Coca-Cola" };
  function billName(b) {
    var k = String(b.id || "").replace(/^bill\d*_/, "");
    return BILLNAME[k] || (b.label || k).replace(/^bill\d*\s*/, "").replace(/^\w/, function (c) { return c.toUpperCase(); });
  }

  function sampleChip(line, n) {
    var label = n.label || n.text;
    return h("button", { class: "sample", type: "button", "data-sample": n.id, title: n.text || label,
      "aria-label": "Sample awaaz bhejiye: " + label, onclick: function () {
        send(line, { kind: n.audio_url ? "audio" : "text", sample_id: n.id, text: n.audio_url ? undefined : n.text });
      } }, h("span", { html: ICON.wave }), h("span", { class: "lbl" }, label), h("span", { class: "go", "aria-hidden": "true" }, "Bhejiye"));
  }

  function fillSamples() {
    var notes = (S.boot.samples && S.boot.samples.notes) || [];
    var bills = (S.boot.samples && S.boot.samples.bills) || [];
    ["order", "owner"].forEach(function (line) {
      var box = clear($("chips-" + line));
      notes.filter(function (n) { return (n.line || "order") === line; }).forEach(function (n) { box.appendChild(sampleChip(line, n)); });
      if (!box.children.length) box.appendChild(h("p", { class: "none" }, "Koi sample nahi"));
    });
    var bb = clear($("bills-owner"));
    bills.forEach(function (b) {
      var name = billName(b);
      bb.appendChild(h("button", { class: "billthumb", type: "button", "data-bill": b.id, title: name + " ka bill bhejiye",
        "aria-label": name + " supplier ka sample bill bhejiye", onclick: function () {
          send("owner", { kind: "image", sample_id: b.id, text: b.label });
        } }, h("img", { src: b.image_url, alt: "", loading: "lazy" }), name));
    });
    if (!bills.length) bb.appendChild(h("p", { class: "none" }, "Koi sample bill nahi"));
  }

  // One line that always says what to do next, worked out from what is on screen.
  function renderGuide() {
    if (!S.boot) return;
    document.querySelectorAll(".next").forEach(function (e) { e.classList.remove("next"); });
    var g = $("guideText");
    var om = S.msgs.order, wm = S.msgs.owner;
    var oLast = om[om.length - 1], wLast = wm[wm.length - 1];
    var oLive = $("chat-order").querySelector(".mbtns.live");
    var wLive = $("chat-owner").querySelector(".mbtns.live");
    var busy = $("chat-order").querySelector(".typing") || $("chat-owner").querySelector(".typing");
    var orders = Array.from(S.orders.values());
    var held = orders.filter(function (o) { return o.state === "needs_attention"; });
    var openP = Array.from(S.purchases.values()).filter(function (p) { return p.state === "reviewing" || p.state === "draft"; });
    function mark(el) { if (el) el.classList.add("next"); }
    function q(t) { return h("q", null, t); }
    clear(g);

    if (busy && !oLive && !wLive) { add(g, "Jawab aa raha hai, ek pal."); return; }
    if (oLive) {
      mark(oLive);
      var first = oLive.querySelector("button");
      add(g, ["Order line par dukaan ne poocha hai. ", first ? q(first.textContent) : "Jawab", " dabaiye, ya mic par jawab boliye."]);
      return;
    }
    if (wLive) {
      mark(wLive);
      add(g, "Owner line par sawaal hai. Sahi jawab ka button dabaiye.");
      return;
    }
    if (!om.some(function (m) { return m.direction === "in"; })) {
      var n1 = $("chips-order").querySelector(".sample");
      mark(n1);
      if (MIC_OK) add(g, ["Order line: mic dabaa ke boliye ", q("Bhaiya, Maggi teen packet aur Parle-G das wala do peti bhej do"), ", ya pehla sample tap kariye."]);
      else add(g, ["Order line par pehla sample tap kariye: ", q(n1 ? n1.querySelector(".lbl").textContent : "Maggi 3 packet"), "."]);
      return;
    }
    if (held.length) {
      add(g, [held[0].party ? held[0].party.display : "Ek dukaan", " ka order malik ke paas ruka hai. Order desk par ", q("Bill banao"), " dabaiye."]);
      return;
    }
    if (openP.length) {
      add(g, ["Maal aaya ki jaanch baaki hai. Dekh ke ", q("Stock mein chadhao"), " dabaiye."]);
      return;
    }
    if (!wm.some(function (m) { return m.direction === "in"; })) {
      mark($("chips-owner").querySelector(".sample"));
      add(g, "Owner line: maal aaya bataiye, ya pehla sample tap kariye.");
      return;
    }
    if (!wm.some(function (m) { return m.direction === "in" && m.kind === "image"; })) {
      mark($("bills-owner").querySelector('[data-bill="bill3_hul"]') || $("bills-owner").querySelector(".billthumb"));
      add(g, "Supplier bill ki photo bhejiye. Neeche koi bill tap kariye, bot padh ke stock mein chadhane ko poochhega.");
      return;
    }
    if (oLast && oLast.direction === "out" && wLast && wLast.direction === "out") {
      add(g, "Sab ho gaya. Koi aur sample bhejiye, ya owner line par poochiye ki kya khatam ho raha hai.");
      return;
    }
    add(g, "Koi bhi sample bhejiye, ya mic dabaa ke boliye.");
  }

  // ---------------------------------------------------------------- udhaar (credit) and payment claims
  // A payment claim is only a claim: the owner says yes (here or on the Owner line)
  // before any balance changes. Data: GET /api/udhaar, WS frame "udhaar".
  var UDHAAR = { data: null, busy: {} };
  var PAYSTATE = {
    pending: ["Malik ka haan chahiye", "bad"], need_amount: ["Amount poochha hai", "warn"],
    dup_check: ["Dobara bataya, poochha hai", "warn"], confirmed: ["Jama hua", "ok"],
    rejected: ["Nahi mila", "plain"], duplicate: ["Wahi tha, ek baar gina", "plain"],
    cancelled: ["Cancel", "plain"], dropped: ["Naye message ne badla", "plain"]
  };
  var PAYMODE = { cash: "cash", upi: "UPI", bank: "bank", cheque: "cheque" };

  function mountUdhaar() {
    if ($("udhaar")) return;
    var desk = $("desk");
    if (!desk) return;
    desk.appendChild(h("div", { class: "sheet udhaar-sheet", id: "udhaarSheet", hidden: true },
      h("div", { class: "sheet-head" }, h("h2", null, "Udhaar"), h("p", { class: "ledger", id: "udhaarTotal" })),
      h("div", { class: "entries", id: "udhaarClaims", "aria-live": "polite" }),
      h("div", { class: "udhaar", id: "udhaar" })));
  }

  function loadUdhaar() {
    if (MOCK) return Promise.resolve();
    return api("/api/udhaar").then(renderUdhaar).catch(function () { /* section stays hidden */ });
  }

  function renderUdhaar(d) {
    mountUdhaar();
    if (!d || !d.parties || !$("udhaar")) return;
    UDHAAR.data = d;
    $("udhaarSheet").hidden = false;
    var open = (d.claims || []).filter(function (c) { return c.state === "pending" || c.state === "need_amount" || c.state === "dup_check"; });
    var tot = clear($("udhaarTotal"));
    add(tot, ["Kul lena ", h("b", null, rs0(d.total))]);
    if (open.length) add(tot, [", ", h("span", { class: "att" }, open.length + " payment dekhne hain")]);

    var cb = clear($("udhaarClaims"));
    (d.claims || []).slice(0, 8).forEach(function (c) { cb.appendChild(udhaarClaim(c)); });

    var tb = h("tbody");
    d.parties.forEach(function (p) {
      var o = Number(p.outstanding) || 0, lim = Number(p.credit_limit) || 0;
      var near = lim && o > 0.9 * lim;
      tb.appendChild(h("tr", { class: o < 0 ? "adv" : near ? "near" : "" },
        h("td", { class: "item" }, h("b", null, p.display),
          p.pending ? h("small", null, rs0(p.pending) + " ka payment confirm hona baaki") : null),
        h("td", { class: "num" }, o < 0 ? rs0(-o) + " jama" : rs0(o)),
        h("td", { class: "num muted" }, lim ? rs0(lim) : "-")));
    });
    var box = clear($("udhaar"));
    box.appendChild(h("table", { class: "lines" },
      h("thead", null, h("tr", null, h("th", null, "Party"), h("th", { class: "num" }, "Baaki"), h("th", { class: "num" }, "Limit"))), tb));
  }

  function udhaarClaim(c) {
    var st = PAYSTATE[c.state] || [c.state, "plain"];
    var who = (c.party && c.party.display) || "Party";
    var live = c.state === "pending";
    var card = h("article", { class: "entry pay" + (live ? " att" : "") + (c.state === "confirmed" ? " done" : ""),
      "data-pay": c.id, "aria-label": "Payment, " + who + ", " + (c.amount ? rs0(c.amount) : "amount pata nahi") + ", " + st[0] });
    card.appendChild(h("div", { class: "ehead" },
      h("h3", null, who + (c.source === "owner" ? " (malik ne likha)" : " kehte hain")),
      h("span", { class: "amt" }, c.amount ? rs0(c.amount) : "?"),
      h("div", { class: "sub" }, h("span", { class: "state " + st[1] }, st[0]),
        c.tally_status ? tallyTag(c.tally_status) : null,
        h("span", null, [c.mode ? PAYMODE[c.mode] || c.mode : null, c.receipt_no ? "receipt " + c.receipt_no : null, time(c.created_at)].filter(Boolean).join(", ")))));
    if (c.text) card.appendChild(h("div", { class: "said" }, h("q", { lang: "hi-Latn" }, c.text)));
    if (c.flags && c.flags.length && c.state !== "confirmed") {
      card.appendChild(h("div", { class: "attn" }, "Dhyan dein:", h("ul", null, c.flags.map(function (f) { return h("li", null, f); }))));
    }
    if (live && c.amount) {
      card.appendChild(h("div", { class: "efoot" },
        h("div", { class: "info" }, "Paise sach mein mile tabhi haan kahiye"),
        h("div", { class: "acts" },
          h("button", { class: "btn quiet", type: "button", disabled: UDHAAR.busy[c.id] ? true : null,
            onclick: function () { payAct(c, "reject"); } }, "Nahi mila"),
          h("button", { class: "btn primary", type: "button", disabled: UDHAAR.busy[c.id] ? true : null,
            onclick: function () { payAct(c, "confirm"); } }, "Haan, " + rs0(c.amount) + " mil gaye"))));
    }
    return card;
  }

  function payAct(c, what) {
    if (UDHAAR.busy[c.id]) return;
    UDHAAR.busy[c.id] = true;
    renderUdhaar(UDHAAR.data);
    var body = what === "confirm" ? { amount_paise: Math.round(Number(c.amount) * 100) } : undefined;
    api("/api/payments/" + c.id + "/" + what, { method: "POST", body: body }).then(function (d) {
      toast(what === "confirm" ? "Jama kiya, dukaan ko bata diya" : "Theek hai, baaki nahi badla");
      delete UDHAAR.busy[c.id];
      renderUdhaar(d);
    }).catch(function (e) {
      delete UDHAAR.busy[c.id];
      fail("Payment")(e);
      loadUdhaar();
    });
  }

  function refreshAll() {
    return Promise.all([
      api("/api/health").then(function (x) { S.health = x || {}; renderHealth(); }).catch(function () { /* shown as unknown */ }),
      loadMessages("order"),
      loadMessages("owner"),
      api("/api/orders").then(function (list) {
        S.orders.clear(); (list || []).forEach(function (o) { S.orders.set(o.id, o); S.seenOrders.add(o.id); }); renderOrders();
      }).catch(fail("Orders load nahi hue")),
      api("/api/purchases").then(function (list) {
        S.purchases.clear(); (list || []).forEach(function (p) { S.purchases.set(p.id, p); }); renderPurchases();
      }).catch(fail("Purchases load nahi hue")),
      api("/api/stock").then(function (list) {
        S.stock.clear(); (list || []).forEach(function (r) { S.stock.set(r.item_id, r); }); renderStock();
      }).catch(fail("Stock load nahi hua")),
      api("/api/tally/vouchers").then(function (list) {
        S.vouchers.clear(); (list || []).forEach(function (v) { S.vouchers.set(v.id, v); }); renderTally();
      }).catch(fail("Vouchers load nahi hue")),
      loadUdhaar(),
      opsLoad(),
      api("/api/words").then(function (list) { S.words = null; onWords(list); }).catch(function () { /* optional panel */ })
    ]);
  }

  function wireStatic() {
    document.querySelectorAll("[data-mic]").forEach(function (b) { if (MIC_OK) wireMic(b); });
    if (!MIC_OK) {
      document.querySelectorAll("[data-mic]").forEach(function (b) { b.hidden = true; });
      document.querySelectorAll("[data-nomic]").forEach(function (p) { p.hidden = false; });
    }
    document.querySelectorAll(".composer form").forEach(function (f) {
      f.addEventListener("submit", function (e) {
        e.preventDefault();
        var inp = f.querySelector("input");
        var t = inp.value.trim();
        if (!t) return;
        inp.value = "";
        send(f.getAttribute("data-line"), { kind: "text", text: t });
      });
    });
    $("camBtn").addEventListener("click", function () { $("billFile").click(); });
    $("billFile").addEventListener("change", function (e) {
      var f = e.target.files && e.target.files[0];
      if (f) send("owner", { kind: "image", file: f });
      e.target.value = "";
    });
    $("stockFilter").addEventListener("input", renderStock);
    $("lowOnly").addEventListener("change", renderStock);
    $("tallySwitch").addEventListener("change", function (e) {
      var mode = e.target.checked ? "ok" : "off";
      api("/api/tally/mode", { method: "POST", body: { mode: mode } }).then(function () {
        S.tallyMode = mode; S.health.tally = mode === "ok" ? "up" : "down"; renderHealth();
        toast(mode === "ok" ? "Tally chalu: ruke hue voucher ab jayenge" : "Tally band: naye bill queue mein rukenge");
      }).catch(function (err) { e.target.checked = !e.target.checked; fail("Tally mode nahi badla")(err); });
    });
    $("nudgeBtn").addEventListener("click", function () {
      api("/api/nudges/run", { method: "POST" }).then(function (r) {
        var n = (r && r.sent) ? r.sent.length : 0;
        toast(n ? n + " dukaan ko yaad dilaya" : "Abhi kisi ko yaad dilana baaki nahi");
      }).catch(fail("Yaad nahi dila paye"));
    });
    $("resetBtn").addEventListener("click", function () {
      if (!confirm("Demo reset karein? Saare order, purchase aur stock shuru jaisa ho jayega.")) return;
      api("/api/demo/reset", { method: "POST" }).then(function () { taps.clear(); location.reload(); }).catch(fail("Reset nahi hua"));
    });
  }

  // The counter screen needs a login too. In demo mode it logs in as the
  // demo owner by itself and says so; otherwise it sends you to the phone
  // app's login (or first-run setup) and comes back here.
  function login() {
    if (MOCK) return Promise.resolve(true);
    return api("/api/auth/me").then(function (a) {
      if (a.user) return a;
      if (a.demo) return api("/api/auth/demo", { method: "POST" }).then(function () { return api("/api/auth/me"); });
      location.href = a.needs_onboarding ? "/app/#setup" : "/app/?next=/";
      return null;
    }).then(function (a) {
      if (!a || a === true) return a;
      var b = $("whoBadge");
      b.hidden = false;
      b.textContent = (a.demo ? "Demo: " : "") + a.user.name;
      if (a.demo) b.classList.add("demo");
      if (a.user.role === "owner") $("setupLink").hidden = false;
      if (!a.demo) {
        $("logoutBtn").hidden = false;
        $("logoutBtn").addEventListener("click", function () {
          api("/api/auth/logout", { method: "POST" }).then(function () { location.href = "/app/?next=/"; });
        });
      }
      return a;
    });
  }

  function start() {
    wireStatic();
    mountUdhaar();
    opsInit();
    renderHealth();
    login().then(function (ok) {
      if (ok) boot();
    }).catch(function (e) {
      toast("Login nahi hua: " + (e && e.message ? e.message : e), "err", 8000);
    });
  }

  function boot() {
    api("/api/bootstrap").then(function (b) {
      S.boot = b || {};
      if (b && b.name) $("brandName").textContent = b.name;
      if (b && b.company) $("companyName").textContent = typeof b.company === "string" ? b.company : (b.company.name || "");
      if (b && b.settings && b.settings.tally_mode) S.tallyMode = b.settings.tally_mode;
      fillSelects();
      fillSamples();
      return refreshAll();
    }).then(connectWS).catch(function (e) {
      toast("Server se baat nahi hui: " + (e && e.message ? e.message : e) + ". Try ?mock=1 for demo data.", "err", 8000);
      connectWS();
    });
  }

  // ---------------------------------------------------------------- owner operations (app/ops)
  // Supplier POs, returns, dispatch state on billed orders, the packing list.
  // Kept apart from the core desk code: opsInit, opsLoad, opsOnFrame, opsOrderExtras.
  var OPS = { pos: [], returns: [], to_pack: { pending: 0, on_road: 0 } };
  var DSTATE = { pending: ["Maal nikalna hai", "warn"], dispatched: ["Maal nikla", "info"], delivered: ["Pahunch gaya", "ok"] };
  var POSTATE = { draft: ["Kaccha, haan baaki", "warn"], open: ["Supplier ko gaya", "info"], partial: ["Thoda aaya, baaki aana hai", "warn"],
    closed: ["Poora aa gaya", "ok"], cancelled: ["Cancel hua", "plain"] };
  var RSTATE = { asking: ["Dukaan se poochh rahe", "warn"], requested: ["Malik ka haan baaki", "bad"], approved: ["Wapas liya", "ok"],
    rejected: ["Mana kiya", "plain"], cancelled: ["Chhod diya", "plain"] };

  function opsInit() {
    MOVE["return"] = "Wapsi aayi";
    var pur = $("purchases");
    var after = pur && pur.parentNode;
    if (!after || $("opsPos")) return;
    var poSheet = h("div", { class: "sheet ops" },
      h("div", { class: "sheet-head" }, h("h2", null, "Supplier ko order"), h("p", { class: "ledger" }, "Owner line par: “order bana do”")),
      h("div", { class: "entries", id: "opsPos" }));
    var rtSheet = h("div", { class: "sheet ops" },
      h("div", { class: "sheet-head" }, h("h2", null, "Wapsi aur kharab maal"), h("p", { class: "ledger" }, "Malik ke haan ke baad hi")),
      h("div", { class: "entries", id: "opsReturns" }));
    after.parentNode.insertBefore(rtSheet, after.nextSibling);
    after.parentNode.insertBefore(poSheet, after.nextSibling);
    var head = $("orders") && $("orders").parentNode.querySelector(".sheet-head");
    if (head) head.appendChild(h("button", { class: "btn quiet opspack", type: "button", id: "opsPackBtn", onclick: opsShowPacking }, "Packing list"));
    opsRender();
  }

  function opsLoad() {
    if (MOCK) return Promise.resolve();
    return Promise.all([
      api("/api/pos").then(function (l) { OPS.pos = l || []; }),
      api("/api/returns").then(function (l) { OPS.returns = l || []; })
    ]).then(opsRender).catch(function () { /* ops panel stays empty */ });
  }

  function opsOnFrame(d) {
    if (!d) return;
    if (d.pos) OPS.pos = d.pos;
    if (d.returns) OPS.returns = d.returns;
    if (d.to_pack) OPS.to_pack = d.to_pack;
    opsRender();
  }

  function opsRender() {
    var pb = $("opsPos"), rb = $("opsReturns"), btn = $("opsPackBtn");
    if (pb) {
      clear(pb);
      if (!OPS.pos.length) pb.appendChild(h("p", { class: "empty" }, "Abhi koi supplier order nahi."));
      OPS.pos.forEach(function (p) { pb.appendChild(opsPoCard(p)); });
    }
    if (rb) {
      clear(rb);
      var list = OPS.returns.filter(function (r) { return r.state !== "dropped"; });
      if (!list.length) rb.appendChild(h("p", { class: "empty" }, "Koi wapsi nahi."));
      list.forEach(function (r) { rb.appendChild(opsReturnCard(r)); });
    }
    if (btn) {
      var n = (OPS.to_pack && OPS.to_pack.pending) || 0;
      btn.textContent = n ? "Packing list (" + n + ")" : "Packing list";
    }
  }

  function opsPost(path, body, okText) {
    return function (e) {
      var b = e.currentTarget;
      b.disabled = true;
      api(path, { method: "POST", body: body || {} }).then(function () { if (okText) toast(okText); opsLoad(); })
        .catch(function (err) { b.disabled = false; fail("Nahi hua")(err); });
    };
  }

  function opsOrderExtras(o, card, acts) {
    var d = o.dispatch;
    if (!d) return;
    var st = DSTATE[d.state] || [d.state, "plain"];
    var sub = card.querySelector(".ehead .sub");
    if (sub) sub.appendChild(h("span", { class: "state " + st[1] + " opsdisp" }, st[0] + (d.dispatched_at && d.state !== "pending" ? ", " + time(d.dispatched_at) : "")));
    if (d.state === "pending") acts.appendChild(h("button", { class: "btn quiet", type: "button", onclick: opsPost("/api/orders/" + encodeURIComponent(o.id) + "/dispatch", null, "Dukaan ko bata diya: maal nikla") }, "Maal nikla"));
    else if (d.state === "dispatched") acts.appendChild(h("button", { class: "btn quiet", type: "button", onclick: opsPost("/api/orders/" + encodeURIComponent(o.id) + "/delivered", null, "Likh liya: pahunch gaya") }, "Pahunch gaya"));
  }

  function opsPoCard(p) {
    var st = POSTATE[p.state] || [p.state, "plain"];
    var card = h("article", { class: "entry" + (p.state === "cancelled" ? " off" : "") + (p.state === "closed" ? " done" : ""), "data-po": p.id });
    var via = p.sent_via === "whatsapp" ? "WhatsApp par gaya" : p.sent_via === "owner" ? (p.has_phone ? "WhatsApp band, khud bhejna hai" : "Number nahi, khud bhejna hai") : "";
    card.appendChild(h("div", { class: "ehead" },
      h("h3", null, p.supplier ? p.supplier.display : "Supplier"),
      h("span", { class: "amt" }, rs0(p.total)),
      h("div", { class: "sub" }, h("span", { class: "state " + st[1] }, st[0]), tallyTag(p.tally_status),
        h("span", null, [shortRef(p.ref), via, time(p.created_at)].filter(Boolean).join(", ")))));
    var tb = h("tbody");
    (p.lines || []).forEach(function (l) {
      var got = l.received ? h("small", null, "Aaya " + num(l.received) + " / " + num(l.base_qty) + " pcs") : h("small", null, num(l.base_qty) + " pcs");
      tb.appendChild(h("tr", null, h("td", { class: "item" }, h("b", null, l.item_name)), h("td", { class: "num" }, qtyText(l.qty, l.unit), got), h("td", { class: "num" }, rs(l.amount))));
    });
    card.appendChild(h("table", { class: "lines" }, h("thead", null, h("tr", null, h("th", { scope: "col" }, "Item"),
      h("th", { class: "num", scope: "col" }, "Maatra"), h("th", { class: "num", scope: "col" }, "Rakam"))), tb));
    var foot = h("div", { class: "efoot" }, h("div", { class: "info" }, h("span", null, "Lagbhag ", h("b", null, rs(p.total))),
      p.pdf_url ? h("a", { class: "doc", href: p.pdf_url, target: "_blank", rel: "noopener" }, "PO ka PDF") : null));
    var acts = h("div", { class: "acts" });
    if (p.state === "draft") {
      acts.appendChild(h("button", { class: "btn primary", type: "button", onclick: opsPost("/api/pos/" + encodeURIComponent(p.id) + "/send", null, "PO ban gaya") }, "Haan, bhejo"));
      acts.appendChild(h("button", { class: "btn danger", type: "button", onclick: opsPost("/api/pos/" + encodeURIComponent(p.id) + "/cancel") }, "Cancel"));
    }
    if (p.image_url) acts.appendChild(h("button", { class: "btn quiet", type: "button", onclick: function () { lightbox(p.image_url); } }, "Dekho"));
    if (acts.children.length) foot.appendChild(acts);
    card.appendChild(foot);
    return card;
  }

  function opsReturnCard(r) {
    var st = RSTATE[r.state] || [r.state, "plain"];
    var off = r.state === "cancelled" || r.state === "rejected";
    var card = h("article", { class: "entry" + (r.state === "requested" ? " att" : "") + (off ? " off" : "") + (r.state === "approved" ? " done" : ""), "data-return": r.id });
    var what = r.kind === "damaged" ? "Phata ya kharab" : "Wapas";
    card.appendChild(h("div", { class: "ehead" },
      h("h3", null, r.party ? r.party.display : "Dukaan"),
      h("span", { class: "amt" }, r.credit_total ? rs0(r.credit_total) : "-"),
      h("div", { class: "sub" }, h("span", { class: "state " + st[1] }, st[0]), tallyTag(r.tally_status),
        h("span", null, [r.ref, r.bill_no ? "bill " + r.bill_no : "", time(r.created_at)].filter(Boolean).join(", ")))));
    if (r.phrase) card.appendChild(h("div", { class: "said" }, h("q", { lang: "hi-Latn" }, r.phrase)));
    var line = r.item_name ? what + ": " + r.item_name + ", " + qtyText(r.qty, r.unit) : what + ": item poochh rahe";
    var info = h("div", { class: "info" }, h("span", null, line));
    if (r.state === "approved") info.appendChild(h("span", null, r.bucket === "damaged" ? "Kharab maal mein (bikega nahi)" : "Stock mein wapas"));
    if (r.credit_note) info.appendChild(h("span", null, "Credit note ", h("b", null, r.credit_note)));
    if (r.note && off) info.appendChild(h("small", null, r.note));
    var foot = h("div", { class: "efoot" }, info);
    if (r.state === "requested") {
      foot.appendChild(h("div", { class: "acts" },
        h("button", { class: "btn primary", type: "button", onclick: opsPost("/api/returns/" + encodeURIComponent(r.id) + "/approve", { bucket: "stock" }, "Wapsi pakki, stock mein") }, "Stock mein"),
        h("button", { class: "btn quiet", type: "button", onclick: opsPost("/api/returns/" + encodeURIComponent(r.id) + "/approve", { bucket: "damaged" }, "Wapsi pakki, kharab maal") }, "Kharab maal"),
        h("button", { class: "btn danger", type: "button", onclick: opsPost("/api/returns/" + encodeURIComponent(r.id) + "/reject") }, "Nahi")));
    }
    card.appendChild(foot);
    return card;
  }

  function opsShowPacking() {
    if (MOCK) { toast("Packing list demo data mein nahi hai"); return; }
    api("/api/packing").then(function (p) {
      if (p && p.image_url) lightbox(p.image_url);
      else toast("Aaj pack karne ko kuch nahi");
    }).catch(fail("Packing list nahi bani"));
  }

  // ---------------------------------------------------------------- mock backend (?mock=1)
  var Mock = (function () {
    var seq = 100;
    function id(p) { seq++; return p + seq; }
    function now(offsetMin) { return new Date(Date.now() + (offsetMin || 0) * 60000).toISOString(); }
    function svgThumb(label) {
      var s = '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="160"><rect width="120" height="160" fill="#fdfdf8"/>' +
        '<rect x="8" y="8" width="104" height="16" fill="#cfd5c8"/>' +
        [34, 46, 58, 70, 82, 94, 106].map(function (y) { return '<rect x="8" y="' + y + '" width="' + (60 + (y % 5) * 8) + '" height="5" fill="#9aa3b8"/>'; }).join("") +
        '<text x="8" y="140" font-family="sans-serif" font-size="11" fill="#17203A">' + label + "</text></svg>";
      return "data:image/svg+xml," + encodeURIComponent(s);
    }
    var ITEMS = [
      ["maggi-70", "Maggi Masala 70g", "maggi", "Maggi single 15 wala", 15, null, 12.4, 96, 288, 6],
      ["maggi-4pk", "Maggi Masala 4x70g", "maggi", "Maggi chaar wala pack", 58, null, 48, 24, 48, 2],
      ["maggi-12pk", "Maggi Masala 12x70g", "maggi", "Maggi 12 wala family pack", 168, null, 139, 8, 10, 1.2],
      ["maggi-special", "Maggi Special Masala 70g", "maggi", "Maggi special 20 wala", 20, null, 16.5, 96, 0, 1],
      ["parleg-5-old", "Parle-G 5 (old pack)", "parleg", "Parle-G 5 wala purana", 5, "old", 4.1, 144, 144, 8],
      ["parleg-5-new", "Parle-G 5 (new pack)", "parleg", "Parle-G 5 wala naya", 5, "new", 4.1, 144, 432, 10],
      ["parleg-10", "Parle-G 10", "parleg", "Parle-G 10 wala", 10, null, 8.3, 72, 360, 12],
      ["coke-250", "Coca-Cola 250ml", "coke", "Coca-Cola 250 ml chhoti botal", 20, null, 13.1, 24, 96, 6],
      ["tatasalt-1kg", "Tata Salt 1kg", "tatasalt", "Tata namak ek kilo", 28, null, 24, 25, 150, 5],
      ["sugar-kg", "Sugar Loose", "sugar", "cheeni", 46, null, 42, 50, 500, 20]
    ];
    var db;
    function item(idv) { return ITEMS.find(function (x) { return x[0] === idv; }); }
    function stockRow(it, onHand, reserved) {
      var avg = it[9], rp = avg * 4, avail = onHand - reserved;
      var low = avail <= rp;
      return { item_id: it[0], name: it[1], family: it[2], spoken: it[3], mrp: it[4], mrp_batch: it[5], base_unit: it[2] === "sugar" ? "Kg" : "Pcs",
        on_hand: onHand, reserved: reserved, available: avail, case_unit: it[2] === "sugar" || it[2] === "tatasalt" ? "bora" : "peti", case_size: it[7],
        avg_daily: avg, reorder_point: rp, low: low, suggest_cases: low ? Math.max(1, Math.ceil((rp + avg * 7 - avail) / it[7])) : 0 };
    }
    function line(lid, phrase, iid, qty, unit, base, conf, status, extra) {
      var it = item(iid);
      var o = { id: lid, phrase: phrase, item_id: iid, item_name: it ? it[1] : null, qty: qty, unit: unit, base_qty: base,
        rate: it ? it[6] : null, amount: it ? Math.round(it[6] * base * 100) / 100 : null, confidence: conf, status: status || "ok", options: [], note: null };
      return Object.assign(o, extra || {});
    }
    function total(lines) { return Math.round(lines.reduce(function (a, l) { return a + (l.status === "removed" ? 0 : (l.amount || 0)); }, 0)); }
    function reset() {
      seq = 100;
      db = { stock: {}, moves: {}, msgs: [], orders: [], purchases: [], vouchers: [], mode: "ok", billNo: 41 };
      ITEMS.forEach(function (it) {
        db.stock[it[0]] = { on: it[8], res: 0 };
        db.moves[it[0]] = [{ qty_base: it[8], kind: "opening", ref_type: null, ref_id: null, actor: "seed", at: now(-600) }];
      });
      var l1 = [line("l1", "maggi 12 wala do peti", "maggi-12pk", 2, "peti", 16, "sure", "short", { note: "Sirf 10 bache hain" }),
        line("l2", "parle das wala ek peti", "parleg-10", 1, "peti", 72, "sure")];
      var l2 = [line("l3", "parle g paanch wala ek peti", "parleg-5-old", 1, "peti", 144, "check", "ok", { options: [{ item_id: "parleg-5-old", spoken: "Parle-G 5 wala purana" }, { item_id: "parleg-5-new", spoken: "Parle-G 5 wala naya" }] }),
        line("l4", "namak do bora", "tatasalt-1kg", 2, "bora", 50, "sure")];
      db.orders.push({ id: "o1", ref: "OC-0007", party: { id: "sharma", display: "Sharma General Store" }, state: "needs_attention", total: total(l1),
        attention: ["Maggi 12 wala kam hai: 16 maange, 10 bache", "Udhaar limit ke paas (27,500 / 30,000)"], bill_no: null,
        transcript: "maggi 12 wala do peti aur parle das wala ek peti bhej do", audio_url: null, created_at: now(-12), lines: l1, tally_status: null });
      db.orders.push({ id: "o2", ref: "OC-0006", party: { id: "jaiambe", display: "Jai Ambe Kirana" }, state: "billed", total: total(l2), attention: [], bill_no: 41,
        transcript: "parle g paanch wala ek peti, namak do bora", audio_url: null, created_at: now(-40), lines: l2, tally_status: "created" });
      db.purchases.push({ id: "p1", ref: "PU-0003", supplier: { id: "ganesh", display: "Shree Ganesh Agencies (Nestle)" }, source: "photo", image_url: svgThumb("GANESH AGENCIES"),
        state: "reviewing", total: 9672, printed_total: 9672, total_ok: true, ocr_ms: 2140, created_at: now(-25), tally_status: null,
        lines: [
          { id: "pl1", raw_text: "MAGGI MASALA 12X70G  CS  4  1112.00", item_id: "maggi-12pk", item_name: "Maggi Masala 12x70g", qty: 4, unit: "peti", base_qty: 32, rate: 1112, amount: 4448, confidence: "sure", candidates: [{ item_id: "maggi-12pk", item_name: "Maggi Masala 12x70g", score: 97 }] },
          { id: "pl2", raw_text: "MAGGI 2-MIN NOODLES 70G  CS  4  1190.40", item_id: "maggi-70", item_name: "Maggi Masala 70g", qty: 4, unit: "peti", base_qty: 384, rate: 1190.4, amount: 4761.6, confidence: "check", candidates: [{ item_id: "maggi-70", item_name: "Maggi Masala 70g", score: 84 }, { item_id: "maggi-special", item_name: "Maggi Special Masala 70g", score: 71 }] },
          { id: "pl3", raw_text: "KITKAT 4F 37.3G  BOX  1  462.40", item_id: null, item_name: null, qty: 1, unit: "box", base_qty: null, rate: 462.4, amount: 462.4, confidence: "ask", candidates: [] }
        ] });
      db.vouchers.push({ id: "v1", kind: "Sales", remote_id: "T-1041", status: "created", voucher_no: "41", created_at: now(-39),
        xml: "<ENVELOPE>\n <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>\n <BODY><IMPORTDATA><REQUESTDATA>\n  <TALLYMESSAGE>\n   <VOUCHER VCHTYPE=\"Sales\" ACTION=\"Create\">\n    <PARTYLEDGERNAME>Jai Ambe Kirana</PARTYLEDGERNAME>\n    <VOUCHERNUMBER>41</VOUCHERNUMBER>\n   </VOUCHER>\n  </TALLYMESSAGE>\n </REQUESTDATA></IMPORTDATA></BODY>\n</ENVELOPE>",
        response: "<RESPONSE><CREATED>1</CREATED><ERRORS>0</ERRORS></RESPONSE>" });
      db.msgs.push({ id: "m1", line: "order", sender: "gupta", direction: "out", kind: "text", text: "Namaste Gupta ji. Order ke liye awaaz bhejiye.", audio_url: null, image_url: null, buttons: [], created_at: now(-60) });
      db.msgs.push({ id: "m2", line: "owner", sender: "+910000000001", direction: "out", kind: "text", text: "Maggi 12 wala kam ho raha hai: 10 bache. 2 peti mangwa lijiye.", audio_url: null, image_url: null, buttons: [], created_at: now(-11), alert: true });
    }
    reset();

    function stockList() { return ITEMS.map(function (it) { var s = db.stock[it[0]]; return stockRow(it, s.on, s.res); }); }
    function emit(type, data, delay) { setTimeout(function () { dispatch(type, JSON.parse(JSON.stringify(data))); }, delay || 0); }
    function botSay(line, sender, text, buttons, delay, extra) {
      var m = Object.assign({ id: id("m"), line: line, sender: sender, direction: "out", kind: "text", text: text, audio_url: null, image_url: null, buttons: buttons || [], created_at: now() }, extra || {});
      db.msgs.push(m); emit("message", m, delay);
      return m;
    }
    function move(iid, qty, kind, refType, refId, actor) {
      db.stock[iid].on += qty;
      db.moves[iid].push({ qty_base: qty, kind: kind, ref_type: refType, ref_id: refId, actor: actor, at: now() });
    }
    function bill(o) {
      db.billNo++;
      o.state = "billed"; o.bill_no = db.billNo; o.attention = [];
      o.tally_status = db.mode === "ok" ? "created" : "queued";
      o.lines.forEach(function (l) {
        if (l.status === "removed" || !l.item_id) return;
        db.stock[l.item_id].res = Math.max(0, db.stock[l.item_id].res - l.base_qty);
        move(l.item_id, -l.base_qty, "sale", "order", o.id, o.party.id);
      });
      var v = { id: id("v"), kind: "Sales", remote_id: db.mode === "ok" ? "T-" + (1000 + db.billNo) : null, status: o.tally_status, voucher_no: String(db.billNo), created_at: now(),
        xml: "<ENVELOPE>\n <VOUCHER VCHTYPE=\"Sales\" ACTION=\"Create\">\n  <PARTYLEDGERNAME>" + o.party.display + "</PARTYLEDGERNAME>\n  <VOUCHERNUMBER>" + db.billNo + "</VOUCHERNUMBER>\n </VOUCHER>\n</ENVELOPE>",
        response: db.mode === "ok" ? "<RESPONSE><CREATED>1</CREATED></RESPONSE>" : "" };
      db.vouchers.push(v);
      emit("order", o, 200); emit("tally", v, 500); emit("stock", stockList(), 300);
      botSay("order", o.party.id, "Bill ban gaya, number " + db.billNo + ", kul " + inr0.format(o.total) + " rupaye.", [], 700);
      var low = stockList().filter(function (r) { return r.low && o.lines.some(function (l) { return l.item_id === r.item_id; }); });
      low.forEach(function (r, i) {
        var t = r.name + " kam ho raha hai: " + r.available + " bache. " + r.suggest_cases + " " + r.case_unit + " mangwa lijiye.";
        emit("alert", { text: t, item_id: r.item_id }, 1000 + i * 300);
        botSay("owner", "+910000000001", t, [], 1100 + i * 300, { alert: true });
      });
    }

    function onPost(fd) {
      var line = fd.get("line"), sender = fd.get("sender"), kind = fd.get("kind");
      var text = fd.get("text") || "", sample = fd.get("sample_id"), file = fd.get("file"), bid = fd.get("button_id");
      var m = { id: id("m"), line: line, sender: sender, direction: "in", kind: kind, text: text, audio_url: null, image_url: null, buttons: [], created_at: now() };
      if (kind === "audio") {
        if (file && file.size) m.audio_url = URL.createObjectURL(file);
        m.text = sample ? text || "Bhaiya, Maggi teen packet aur Parle-G das wala do peti bhej do" : "Bhaiya, Maggi teen packet aur Parle-G das wala do peti bhej do";
        if (line === "owner") m.text = sample === "n-owner-2" ? "Maggi kitni bachi hai" : "Aaj Parle-G das wala ki 20 peti aayi, 380 rupaye peti";
        m.transcript_ms = 1400 + Math.round(Math.random() * 900);
      }
      if (kind === "image") m.image_url = file && file.size ? URL.createObjectURL(file) : svgThumb("SAMPLE BILL");
      db.msgs.push(m); emit("message", m, 50);

      if (line === "order") {
        if (kind === "button") {
          var o = db.orders.find(function (x) { return x.party.id === sender && x.state === "awaiting_confirm"; });
          if (o && bid === "yes") bill(o);
          else if (o && bid === "cancel") { o.state = "cancelled"; emit("order", o, 200); botSay("order", sender, "Theek hai, order cancel kar diya.", [], 500); }
          else botSay("order", sender, "Theek hai. Kya badalna hai, boliye.", [], 500);
        } else {
          var ls = [line_("n1", "maggi teen packet", "maggi-70", 3, "packet", 3, "sure"), line_("n2", "parle g das wala do peti", "parleg-10", 2, "peti", 144, "sure")];
          var p = ({ gupta: "Gupta Kirana Store", sharma: "Sharma General Store", jaiambe: "Jai Ambe Kirana", verma: "Verma Provision Store" })[sender] || sender;
          var no = { id: id("o"), ref: "OC-00" + (seq % 100), party: { id: sender, display: p }, state: "awaiting_confirm", total: total(ls), attention: [], bill_no: null,
            transcript: m.text, audio_url: m.audio_url, created_at: now(), lines: ls, tally_status: null };
          db.orders.push(no);
          ls.forEach(function (l) { db.stock[l.item_id].res += l.base_qty; });
          emit("order", no, 700); emit("stock", stockList(), 800);
          botSay("order", sender, "Aapka order:\n1. Maggi single 15 wala, 3 packet\n2. Parle-G 10 wala, 2 peti\nKul " + inr0.format(no.total) + " rupaye. Bhej doon?",
            [{ id: "yes", label: "Haan, bhej do" }, { id: "change", label: "Badlo" }, { id: "cancel", label: "Cancel" }], 900);
        }
      } else if (kind === "button") {
        var last = db.purchases.filter(function (x) { return x.state === "reviewing"; }).pop();
        if (bid === "confirm" && last) confirmPurchase(last, sender);
        else botSay("owner", sender, "Theek hai, nahi joda.", [], 500);
      } else {
        if (kind === "image") {
          var pu = JSON.parse(JSON.stringify(db.purchases[0]));
          pu.id = id("p"); pu.ref = "PU-00" + (seq % 100); pu.state = "reviewing"; pu.created_at = now(); pu.image_url = m.image_url;
          db.purchases.push(pu); emit("purchase", pu, 1200);
          botSay("owner", sender, "Bill padh liya: 3 cheezein, kul 9,672 rupaye. Ek cheez samajh nahi aayi: KITKAT 4F. Desk par chun lijiye ya boliye.", [{ id: "confirm", label: "Haan, jod do" }], 1400);
        } else if (/kitni|stock/i.test(m.text)) {
          var r = stockList().filter(function (x) { return x.family === "maggi"; });
          botSay("owner", sender, r.map(function (x) { return x.spoken + ": " + x.available + " bache"; }).join("\n"), [], 900);
        } else {
          var pv = { id: id("p"), ref: "PU-00" + (seq % 100), supplier: null, source: "voice", image_url: null, state: "reviewing", total: 7600, printed_total: null, total_ok: null,
            ocr_ms: null, created_at: now(), tally_status: null,
            lines: [{ id: id("pl"), raw_text: "parle g das wala ki 20 peti, 380 rupaye peti", item_id: "parleg-10", item_name: "Parle-G 10", qty: 20, unit: "peti", base_qty: 1440, rate: 380, amount: 7600, confidence: "sure", candidates: [] }] };
          db.purchases.push(pv); emit("purchase", pv, 900);
          botSay("owner", sender, "Parle-G 10 wala, 20 peti, 380 rupaye peti, kul 7,600. Stock mein jod doon?", [{ id: "confirm", label: "Haan, jod do" }, { id: "no", label: "Nahi" }], 1000);
        }
      }
      return { message_id: m.id };
    }
    function line_(lid, phrase, iid, qty, unit, base, conf) { return line(id(lid), phrase, iid, qty, unit, base, conf); }
    function confirmPurchase(p, actor) {
      p.state = "confirmed"; p.tally_status = db.mode === "ok" ? "created" : "queued";
      p.lines.forEach(function (l) { if (l.item_id && l.base_qty) move(l.item_id, l.base_qty, "purchase", "purchase", p.id, actor || "owner"); });
      var v = { id: id("v"), kind: "Purchase", remote_id: null, status: p.tally_status, voucher_no: p.ref, created_at: now(), xml: "<ENVELOPE>\n <VOUCHER VCHTYPE=\"Purchase\" ACTION=\"Create\"/>\n</ENVELOPE>", response: "" };
      db.vouchers.push(v);
      emit("purchase", p, 100); emit("stock", stockList(), 200); emit("tally", v, 300);
      botSay("owner", actor || "+910000000001", "Maal stock mein jud gaya.", [], 400);
    }

    function handle(method, path, body) {
      var u = new URL(path, location.href), p = u.pathname, res;
      try {
        if (method === "GET") {
          if (p === "/api/health") res = { stt: "ready", tts: "ready", ocr: "ready", tally: db.mode === "ok" ? "up" : "down" };
          else if (p === "/api/bootstrap") res = {
            name: "OpenCounter", company: "Demo Wholesale Traders",
            parties: [{ id: "gupta", display: "Gupta Kirana Store", spoken: "Gupta ji" }, { id: "sharma", display: "Sharma General Store", spoken: "Sharma ji" },
              { id: "jaiambe", display: "Jai Ambe Kirana" }, { id: "verma", display: "Verma Provision Store" }],
            staff: [{ phone: "+910000000001", name: "Ramesh", role: "owner" }, { phone: "+910000000002", name: "Suresh (munshi)", role: "staff" }],
            samples: {
              notes: [
                { id: "n-order-1", label: "Maggi aur Parle-G", line: "order", text: "Bhaiya, Maggi teen packet aur Parle-G das wala do peti bhej do", audio_url: "x" },
                { id: "n-order-2", label: "Namak do bora", line: "order", text: "Tata namak do bora aur cheeni ek bora", audio_url: "x" },
                { id: "n-order-3", label: "Coke chhoti 2 crate", line: "order", text: "Coke chhoti wali do crate", audio_url: "x" },
                { id: "n-owner-1", label: "Parle-G 20 peti aayi", line: "owner", text: "Aaj Parle-G das wala ki 20 peti aayi, 380 rupaye peti", audio_url: "x" },
                { id: "n-owner-2", label: "Maggi kitni bachi?", line: "owner", text: "Maggi kitni bachi hai", audio_url: "x" }
              ],
              bills: [{ id: "b1", label: "Ganesh", image_url: svgThumb("GANESH") }, { id: "b2", label: "Mahalaxmi", image_url: svgThumb("MAHALAXMI") }]
            },
            settings: { auto_bill: true, high_value_cap: 25000 }
          };
          else if (p === "/api/messages") {
            var line = u.searchParams.get("line"), snd = u.searchParams.get("sender");
            res = db.msgs.filter(function (m) { return m.line === line && m.sender === snd; });
          }
          else if (p === "/api/orders") res = db.orders;
          else if (p === "/api/purchases") res = db.purchases;
          else if (/^\/api\/purchases\/[^/]+$/.test(p)) res = db.purchases.find(function (x) { return x.id === p.split("/")[3]; });
          else if (p === "/api/stock") res = stockList();
          else if (/^\/api\/stock\/[^/]+\/moves$/.test(p)) res = db.moves[decodeURIComponent(p.split("/")[3])] || [];
          else if (p === "/api/tally/vouchers") res = db.vouchers;
          else if (p === "/api/words") res = [];
          else throw new Error("mock: no route " + p);
        } else if (method === "POST") {
          var mo;
          if (p === "/api/messages") res = onPost(body);
          else if ((mo = p.match(/^\/api\/orders\/([^/]+)\/bill$/))) { var o = db.orders.find(function (x) { return x.id === mo[1]; }); bill(o); res = o; }
          else if ((mo = p.match(/^\/api\/orders\/([^/]+)\/cancel$/))) {
            var oc = db.orders.find(function (x) { return x.id === mo[1]; });
            oc.lines.forEach(function (l) { if (db.stock[l.item_id] && oc.state === "awaiting_confirm") db.stock[l.item_id].res = Math.max(0, db.stock[l.item_id].res - l.base_qty); });
            oc.state = "cancelled"; emit("stock", stockList(), 100); res = oc;
          }
          else if ((mo = p.match(/^\/api\/purchases\/([^/]+)\/confirm$/))) { var pc = db.purchases.find(function (x) { return x.id === mo[1]; }); confirmPurchase(pc); res = pc; }
          else if (p === "/api/tally/mode") {
            db.mode = body.mode;
            if (db.mode === "ok") db.vouchers.forEach(function (v) { if (v.status === "queued") { v.status = "created"; emit("tally", v, 300); } });
            emit("health", { stt: "ready", tts: "ready", ocr: "ready", tally: db.mode === "ok" ? "up" : "down" }, 100);
            res = { mode: db.mode };
          }
          else if (p === "/api/demo/reset") { reset(); res = { ok: true }; }
          else throw new Error("mock: no route " + p);
        } else if (method === "PATCH") {
          var mp = p.match(/^\/api\/purchases\/([^/]+)\/lines\/([^/]+)$/);
          if (!mp) throw new Error("mock: no route " + p);
          var pu = db.purchases.find(function (x) { return x.id === mp[1]; });
          var ln = pu.lines.find(function (x) { return x.id === mp[2]; });
          if (body.item_id) { var it = item(body.item_id); ln.item_id = body.item_id; ln.item_name = it ? it[1] : body.item_id; ln.confidence = "sure"; ln.base_qty = it ? it[7] * ln.qty : ln.qty; }
          if (body.qty !== undefined) { ln.qty = body.qty; ln.amount = Math.round(ln.qty * ln.rate * 100) / 100; var it2 = item(ln.item_id); if (it2) ln.base_qty = it2[7] * ln.qty; }
          pu.total = Math.round(pu.lines.reduce(function (a, l) { return a + l.amount; }, 0) * 100) / 100;
          pu.total_ok = pu.printed_total ? Math.abs(pu.total - pu.printed_total) < 1 : null;
          res = pu;
        }
      } catch (e) { return Promise.reject(e); }
      var out = JSON.parse(JSON.stringify(res === undefined ? null : res));
      return new Promise(function (ok) { setTimeout(function () { ok(out); }, 80); });
    }
    return { handle: handle };
  })();

  // Mock reload after reset keeps ?mock=1 because location.reload keeps the query.
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
