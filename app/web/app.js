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
    wave: '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M3 10h2v4H3zm4-3h2v10H7zm4-4h2v18h-2zm4 4h2v10h-2zm4 3h2v4h-2z"/></svg>'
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
    document.querySelector(".say") && document.querySelector(".say").classList.remove("hint");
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
    var pct = player.duration ? (player.currentTime / player.duration) * 100 : 0;
    document.querySelectorAll('[data-pkey="' + cssEsc(playing.key) + '"] .bar i').forEach(function (i) { i.style.width = pct + "%"; });
  });
  function cssEsc(s) { return String(s).replace(/["\\]/g, "\\$&"); }
  function syncPlayButtons() {
    document.querySelectorAll("[data-pkey]").forEach(function (box) {
      var on = box.getAttribute("data-pkey") === playing.key && !player.paused;
      var b = box.querySelector(".pp");
      if (b) { b.innerHTML = on ? ICON.pause : ICON.play; b.setAttribute("aria-label", on ? "Roko (pause)" : "Suno (play)"); }
      if (!on) { var i = box.querySelector(".bar i"); if (i && box.getAttribute("data-pkey") !== playing.key) i.style.width = "0"; }
    });
  }
  function audioBox(cls, key, url, durText) {
    var btn = h("button", { class: "pp", type: "button", "aria-label": "Suno (play)", html: ICON.play,
      onclick: function () { playKey(key, url); } });
    return h("div", { class: cls, "data-pkey": key }, btn, h("div", { class: "bar" }, h("i")),
      h("span", { class: cls === "vn" ? "dur" : "t" }, durText || ""));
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
      if (!t) { t = h("div", { class: "typing" }, "Sun raha hai..."); chat.appendChild(t); }
      chat.scrollTop = chat.scrollHeight;
      clearTimeout(typingTimers[line]);
      typingTimers[line] = setTimeout(function () { showTyping(line, false); }, 20000);
    } else if (t) t.remove();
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

  function renderChat(line) {
    var chat = clear($("chat-" + line));
    var list = S.msgs[line];
    if (!list.length) {
      chat.appendChild(h("div", { class: "empty" }, line === "order"
        ? "Mic dabaa ke order boliye, ya neeche sample awaaz tap kariye."
        : "Maal aaya bataiye, stock poochiye, ya bill ki photo bhejiye."));
      return;
    }
    var lastBtnIdx = -1;
    list.forEach(function (m, i) { if (m.direction === "out") lastBtnIdx = (m.buttons && m.buttons.length) ? i : -1; });
    list.forEach(function (m, i) { chat.appendChild(bubble(line, m, i === lastBtnIdx)); });
    chat.scrollTop = chat.scrollHeight;
  }

  function bubble(line, m, liveButtons) {
    var mine = m.direction === "in";
    var el = h("div", { class: "msg " + (mine ? "me" : "bot") + (m.alert ? " alert" : ""), "data-id": m.id });
    if (m.kind === "image" && m.image_url) {
      el.appendChild(h("img", { src: m.image_url, alt: "Bill ki photo", loading: "lazy", onclick: function () { lightbox(m.image_url); } }));
      if (m.text) el.appendChild(h("div", { class: "txt" }, m.text));
    } else if (m.audio_url) {
      el.appendChild(audioBox("vn", "msg:" + m.id, m.audio_url, mine ? "Awaaz" : "Jawab"));
      if (m.text) el.appendChild(h("div", { class: "txt" }, m.text));
    } else if (m.kind === "audio") {
      el.appendChild(h("div", { class: "vn" }, h("span", { class: "pp", html: ICON.wave }), h("span", { class: "dur" }, "Awaaz")));
      if (m.text) el.appendChild(h("div", { class: "txt" }, m.text));
    } else {
      el.appendChild(h("div", { class: "txt" }, m.text || ""));
    }
    if (m.buttons && m.buttons.length) {
      var wrap = h("div", { class: "mbtns" + (liveButtons ? "" : " stale") });
      m.buttons.forEach(function (b) {
        var bb = h("button", { type: "button", onclick: function () {
          send(line, { kind: "button", button_id: b.id, text: b.label });
        } }, b.label);
        if (!liveButtons) bb.disabled = true;
        wrap.appendChild(bb);
      });
      el.appendChild(wrap);
    }
    var meta = time(m.created_at);
    if (mine && m.kind === "audio" && m.transcript_ms) meta = "Suna " + (m.transcript_ms / 1000).toFixed(1) + "s  " + meta;
    el.appendChild(h("span", { class: "meta" }, meta));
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
    b.textContent = Number(d.seconds).toFixed(1) + "s";
  }

  // ---------------------------------------------------------------- orders
  var STATE = {
    clarifying: ["Pooch rahe hain", "info"],
    awaiting_confirm: ["Haan ka intezaar", "warn"],
    confirmed: ["Pakka hua", "info"],
    billing: ["Bill ban raha hai", "info"],
    needs_attention: ["Dhyan chahiye", "bad"],
    billed: ["Bill ban gaya", "ok"],
    cancelled: ["Cancel hua", ""],
    not_an_order: ["Order nahi", ""]
  };
  var CONF = { sure: "Pakka", check: "Dekho", ask: "Poocha" };
  var LSTATUS = { short: ["Kam hai (short)", "bad"], pending: ["Baad mein (pending)", "warn"], removed: ["Hata diya", ""] };
  var TALLY = {
    created: ["Tally mein darj", "ok"], posted: ["Tally mein darj", "ok"], ok: ["Tally mein darj", "ok"], sent: ["Tally ko bheja", "info"],
    queued: ["Tally ke liye ruka (queued)", "warn"], pending: ["Tally baaki", "warn"], failed: ["Tally fail", "bad"], error: ["Tally fail", "bad"]
  };

  function stateTag(st) { var s = STATE[st] || [st || "-", ""]; return h("span", { class: "tag " + s[1] }, s[0]); }
  function confTag(c) { return c ? h("span", { class: "conf " + c }, h("i"), CONF[c] || c) : null; }
  function tallyTag(t) { if (!t) return null; var x = TALLY[t] || [t, ""]; return h("span", { class: "tag " + x[1] }, x[0]); }

  function renderLedger() {
    var all = Array.from(S.orders.values());
    var att = all.filter(function (o) { return o.state === "needs_attention"; }).length;
    var billed = all.filter(function (o) { return o.state === "billed"; });
    var value = billed.reduce(function (a, o) { return a + (Number(o.total) || 0); }, 0);
    var live = all.filter(function (o) { return o.state !== "not_an_order"; }).length;
    var l = clear($("ledger"));
    l.appendChild(h("div", null, h("b", null, String(live)), h("span", null, "Order")));
    l.appendChild(h("div", { class: att ? "warn" : "" }, h("b", null, String(att)), h("span", null, "Dhyan chahiye")));
    l.appendChild(h("div", null, h("b", null, String(billed.length)), h("span", null, "Bill bane")));
    l.appendChild(h("div", null, h("b", null, rs0(value)), h("span", null, "Bikri (billed)")));
  }

  function renderOrders() {
    var box = clear($("orders"));
    var list = Array.from(S.orders.values()).sort(byNewest);
    renderLedger();
    if (!list.length) { box.appendChild(h("div", { class: "empty" }, "Abhi koi order nahi. Order line par ek awaaz bhejiye.")); return; }
    list.forEach(function (o) {
      var card = orderCard(o);
      if (!S.seenOrders.has(o.id)) { if (S.seenOrders.size) card.classList.add("arrive"); S.seenOrders.add(o.id); }
      box.appendChild(card);
    });
  }

  function orderCard(o) {
    var att = o.state === "needs_attention";
    var cls = "card" + (att ? " att" : "") + (o.state === "billed" ? " done" : "") + (o.state === "cancelled" || o.state === "not_an_order" ? " off" : "");
    var party = o.party ? o.party.display : "Party?";
    var card = h("article", { class: cls, "data-id": o.id, "aria-label": "Order, " + party + ", " + rs0(o.total) + ", " + (STATE[o.state] || [o.state])[0] });
    card.appendChild(h("div", { class: "chead" },
      h("h3", null, party),
      h("span", { class: "meta" }, [o.ref, time(o.created_at)].filter(Boolean).join("  ")),
      stateTag(o.state),
      h("span", { class: "amt" }, rs0(o.total))));
    if (o.audio_url) card.appendChild(audioBox("player", "order:" + o.id, o.audio_url, "Asli awaaz"));
    if (o.transcript) card.appendChild(h("p", { class: "said" }, "Suna: ", h("q", { lang: "hi-Latn" }, o.transcript)));

    var lines = (o.lines || []);
    if (lines.length) {
      var tb = h("tbody");
      lines.forEach(function (l) {
        var opts = (l.options || []).map(function (x) { return x.spoken; }).join(" / ");
        var st = LSTATUS[l.status];
        tb.appendChild(h("tr", { class: (l.confidence === "ask" ? "ask " : "") + (l.status === "removed" ? "removed" : "") },
          h("td", { class: "item" },
            h("b", null, l.item_name || (l.confidence === "ask" ? "Poochna hai" : "Pata nahi")),
            l.phrase ? h("small", { lang: "hi-Latn" }, "\"" + l.phrase + "\"") : null,
            opts ? h("small", null, "Vikalp: " + opts) : null,
            l.note ? h("small", null, l.note) : null),
          h("td", { class: "num" }, (l.qty !== null && l.qty !== undefined ? num(l.qty) : "?") + " " + (l.unit || ""),
            l.base_qty && l.base_qty !== l.qty ? h("small", null, num(l.base_qty) + " pcs") : null),
          h("td", { class: "num hide-sm" }, rs(l.rate)),
          h("td", { class: "num" }, rs(l.amount)),
          h("td", null, (l.confidence === "sure" && /^poochh/.test(l.note || "")) ? h("span", { class: "tag ok" }, "Poochh ke pakka") : confTag(l.confidence), st ? h("div", null, h("span", { class: "tag " + st[1] }, st[0])) : null)));
      });
      card.appendChild(h("div", { class: "tablewrap" }, h("table", { class: "lines" },
        h("thead", null, h("tr", null, h("th", null, "Item"), h("th", { class: "num" }, "Maatra"), h("th", { class: "num hide-sm" }, "Rate"),
          h("th", { class: "num" }, "Rakam"), h("th", null, "Bharosa"))), tb)));
    }
    if (o.attention && o.attention.length) {
      card.appendChild(h("div", { class: "attn", role: "note" }, h("b", null, "Kyon ruka: "),
        h("ul", null, o.attention.map(function (a) { return h("li", null, a); }))));
    }
    var foot = h("div", { class: "cfoot" });
    foot.appendChild(h("div", { class: "info" },
      "Kul ", h("b", null, rs(o.total)),
      o.bill_no ? ["  |  Bill no. ", h("b", null, String(o.bill_no))] : null, " ",
      tallyTag(o.tally_status)));
    if (att) {
      foot.appendChild(h("button", { class: "btn primary", type: "button", onclick: function (e) {
        var btn = e.currentTarget;
        btn.disabled = true;
        api("/api/orders/" + encodeURIComponent(o.id) + "/bill", { method: "POST" }).then(function (r) {
          if (r && r.id) upsertOrder(r);
          toast("Bill ban raha hai");
        }).catch(function (err) { btn.disabled = false; fail("Bill nahi bana")(err); });
      } }, "Bill banao"));
    }
    if (o.state !== "billed" && o.state !== "cancelled" && o.state !== "not_an_order" && o.state !== "billing") {
      foot.appendChild(h("button", { class: "btn danger", type: "button", onclick: function (e) {
        var btn = e.currentTarget;
        if (!confirm("Yeh order cancel karein? (" + party + ")")) return;
        btn.disabled = true;
        api("/api/orders/" + encodeURIComponent(o.id) + "/cancel", { method: "POST" }).then(function (r) {
          if (r && r.id) upsertOrder(r);
        }).catch(function (err) { btn.disabled = false; fail("Cancel nahi hua")(err); });
      } }, "Cancel"));
    }
    card.appendChild(foot);
    return card;
  }

  function upsertOrder(o) { S.orders.set(o.id, o); renderOrders(); }

  // ---------------------------------------------------------------- purchases
  var PSTATE = { draft: ["Kaccha (draft)", "warn"], reviewing: ["Jaanch baaki", "warn"], confirmed: ["Pakka, stock badha", "ok"], posted: ["Pakka, Tally mein", "ok"], cancelled: ["Cancel hua", ""] };

  function renderPurchases() {
    var box = clear($("purchases"));
    var list = Array.from(S.purchases.values()).sort(byNewest);
    if (!list.length) { box.appendChild(h("div", { class: "empty" }, "Abhi koi maal nahi aaya. Owner line par bataiye ya bill ki photo bhejiye.")); return; }
    list.forEach(function (p) { box.appendChild(purchaseCard(p)); });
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
    var card = h("article", { class: "card" + (open ? "" : " done"), "data-id": p.id });
    var src = p.source === "photo" ? "Bill ki photo" : p.source === "voice" ? "Awaaz se" : (p.source || "");
    var ps = PSTATE[p.state] || [p.state || "-", ""];
    card.appendChild(h("div", { class: "chead" },
      p.image_url ? h("img", { class: "pthumb", src: p.image_url, alt: "Supplier bill", onclick: function () { lightbox(p.image_url); } }) : null,
      h("div", null,
        h("h3", null, p.supplier ? p.supplier.display : "Supplier pata nahi"),
        h("span", { class: "meta" }, [p.ref, src, time(p.created_at), p.ocr_ms ? "OCR " + (p.ocr_ms / 1000).toFixed(1) + "s" : ""].filter(Boolean).join("  "))),
      h("span", { class: "tag " + ps[1] }, ps[0]),
      h("span", { class: "amt" }, rs0(p.total))));

    var tb = h("tbody");
    (p.lines || []).forEach(function (l) {
      var itemCell;
      var cands = l.candidates || [];
      if (open && (cands.length > 1 || (cands.length && l.confidence !== "sure") || !l.item_id)) {
        var sel = h("select", { "aria-label": "Item chuniye", onchange: function () { if (sel.value) patchLine(p, l, { item_id: sel.value }); } });
        if (!l.item_id) sel.appendChild(h("option", { value: "" }, "Item chuniye"));
        var seen = {};
        cands.forEach(function (c) {
          seen[c.item_id] = 1;
          sel.appendChild(h("option", { value: c.item_id, selected: c.item_id === l.item_id }, (c.item_name || c.item_id) + (c.score ? "  (" + Math.round(c.score) + ")" : "")));
        });
        if (l.item_id && !seen[l.item_id]) sel.insertBefore(h("option", { value: l.item_id, selected: true }, l.item_name || l.item_id), sel.firstChild);
        // Every stock item, for a line OCR got wrong.
        var others = Array.from(S.stock.values()).filter(function (s) { return !seen[s.item_id] && s.item_id !== l.item_id; });
        if (others.length) {
          var g = h("optgroup", { label: "Baaki items" });
          others.forEach(function (s) { g.appendChild(h("option", { value: s.item_id }, s.name)); });
          sel.appendChild(g);
        }
        itemCell = h("td", { class: "item" }, sel, l.raw_text ? h("small", null, l.raw_text) : null);
      } else {
        itemCell = h("td", { class: "item" }, h("b", null, l.item_name || "Pata nahi"), l.raw_text ? h("small", null, l.raw_text) : null);
      }
      var qtyCell = open
        ? h("td", { class: "num" }, h("input", { type: "number", min: "0", step: "any", value: l.qty, "aria-label": "Maatra",
            onchange: function (e) { var v = parseFloat(e.target.value); if (!isNaN(v)) patchLine(p, l, { qty: v }); } }), " " + (l.unit || ""),
            l.base_qty ? h("small", null, num(l.base_qty) + " pcs") : null)
        : h("td", { class: "num" }, num(l.qty) + " " + (l.unit || ""), l.base_qty ? h("small", null, num(l.base_qty) + " pcs") : null);
      tb.appendChild(h("tr", { class: l.confidence === "ask" ? "ask" : "" },
        itemCell, qtyCell, h("td", { class: "num" }, rs(l.amount), h("small", null, "@ " + rs(l.rate))), h("td", null, confTag(l.confidence))));
    });
    card.appendChild(h("div", { class: "tablewrap" }, h("table", { class: "lines" },
      h("thead", null, h("tr", null, h("th", null, "Item"), h("th", { class: "num" }, "Maatra"),
        h("th", { class: "num" }, "Rakam"), h("th", null, "Bharosa"))), tb)));

    var check = null;
    if (p.total_ok === true) check = h("span", { class: "tag ok" }, "Total mila");
    else if (p.total_ok === false) check = h("span", { class: "tag bad" }, "Total nahi mila");
    var foot = h("div", { class: "cfoot" },
      h("div", { class: "info" }, "Kul ", h("b", null, rs(p.total)),
        p.printed_total !== null && p.printed_total !== undefined ? ["  |  Bill par ", h("b", null, rs(p.printed_total))] : null, " ", check, " ", tallyTag(p.tally_status)));
    if (open) {
      foot.appendChild(h("button", { class: "btn primary", type: "button", onclick: function (e) {
        var btn = e.currentTarget;
        btn.disabled = true;
        api("/api/purchases/" + encodeURIComponent(p.id) + "/confirm", { method: "POST" }).then(function (r) {
          if (r && r.id) upsertPurchase(r);
          toast("Maal stock mein jud gaya");
        }).catch(function (err) { btn.disabled = false; fail("Confirm nahi hua")(err); });
      } }, "Confirm"));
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
    if (!rows.length) { box.appendChild(h("div", { class: "empty", style: "padding:16px;color:var(--ink-3)" }, S.stock.size ? "Kuch nahi mila" : "Stock load ho raha hai")); return; }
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
      h("span", null, "Hath mein ", h("b", null, num(r.on_hand))),
      h("span", null, "Rakha (reserved) ", h("b", null, num(r.reserved))),
      r.mrp ? h("span", { class: "tag" }, "MRP \u20B9" + num(r.mrp)) : null,
      r.mrp_batch === "old" ? h("span", { class: "tag warn" }, "Purana MRP") : null,
      r.mrp_batch === "new" ? h("span", { class: "tag info" }, "Naya MRP") : null,
      r.low ? h("span", { class: "tag bad" }, "LOW" + (r.suggest_cases ? ", " + num(r.suggest_cases) + " " + (r.case_unit || "peti") + " mangao" : "")) : null);
    return h("button", { class: "srow", type: "button", "data-item": r.item_id, "aria-expanded": S.openMoves && S.openMoves.id === r.item_id ? "true" : "false",
      onclick: function () { toggleMoves(r.item_id); } },
      h("div", { class: "nm" }, r.name, r.spoken ? h("small", { lang: "hi-Latn" }, r.spoken) : null),
      h("div", { class: "av" + (neg ? " neg" : "") }, h("b", null, num(r.available)), h("small", null, (r.base_unit || "pcs") + (cases(r, r.available) ? ", " + cases(r, r.available) : ""))),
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
    return h("div", { class: "moves" }, h("b", null, "Pichhli entries"), h("table", null, h("tbody", null, rows.map(function (x) {
      var plus = x.qty_base > 0;
      return h("tr", null,
        h("td", null, MOVE[x.kind] || x.kind),
        h("td", { class: "num " + (plus ? "plus" : "minus") }, (plus ? "+" : "") + num(x.qty_base)),
        h("td", { class: "muted" }, [x.ref_type && x.ref_id ? x.ref_type + " " + x.ref_id : "", x.actor || ""].filter(Boolean).join(", ")),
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
    if (!list.length) { box.appendChild(h("div", { class: "vch muted" }, "Abhi koi voucher nahi. Pehla bill banne par yahan dikhega.")); return; }
    list.forEach(function (v) {
      var show = openXml.has(v.id);
      var kind = /purch/i.test(v.kind || "") ? "Purchase" : /sale/i.test(v.kind || "") ? "Sales" : (v.kind || "Voucher");
      box.appendChild(h("div", { class: "vch" },
        h("div", { class: "r1" },
          h("span", { class: "kind" }, kind),
          h("span", { class: "no" }, v.voucher_no || v.remote_id || "-"),
          tallyTag(v.status),
          h("span", { class: "when" }, time(v.created_at))),
        v.xml ? h("button", { class: "xbtn", type: "button", "aria-expanded": show ? "true" : "false", onclick: function () {
          if (openXml.has(v.id)) openXml.delete(v.id); else openXml.add(v.id);
          renderTally();
        } }, show ? "XML chhupao" : "XML dekho") : null,
        show ? h("pre", { class: "xml" }, v.xml) : null,
        show && v.response ? h("pre", { class: "xml" }, "Tally ka jawab:\n" + v.response) : null));
    });
  }

  function renderTallyMode() {
    var on = S.tallyMode !== "off";
    $("tallySwitch").checked = on;
    $("tallySwitchLabel").textContent = on ? "Tally chalu" : "Tally band";
    var up = S.health.tally ? S.health.tally === "up" : on;
    $("tallyState").textContent = up ? "Jud gaya (connected)" : "Band hai, bill queue mein rukenge";
  }

  // ---------------------------------------------------------------- health
  function renderHealth() {
    var hl = S.health || {};
    var box = clear($("health"));
    function pill(label, val, okv) {
      var cls = val === okv || val === "ready" || val === "up" ? "ok" : val === "loading" ? "warn" : val ? "bad" : "";
      var word = { ready: "taiyaar", loading: "load ho raha", off: "band", up: "chalu", down: "band" }[val] || val || "?";
      box.appendChild(h("span", { class: "pill " + cls, title: label + ": " + (val || "unknown") }, h("i"), label + " " + word));
    }
    pill("Sunna (STT)", hl.stt, "ready");
    pill("Bolna (TTS)", hl.tts, "ready");
    pill("OCR", hl.ocr, "ready");
    pill("Tally", hl.tally, "up");
    if (!wsOpen && !MOCK) box.appendChild(h("span", { class: "pill bad" }, h("i"), "Live band, jod rahe hain"));
    if (MOCK) box.appendChild(h("span", { class: "pill warn" }, h("i"), "Mock data"));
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
      case "reset": location.reload(); break;
      default: break;
    }
  }

  // ---------------------------------------------------------------- bootstrap and setup
  function fillSelects() {
    var b = S.boot;
    var ps = $("partySel"), ss = $("staffSel");
    clear(ps); clear(ss);
    (b.parties || []).forEach(function (p) { ps.appendChild(h("option", { value: p.id }, p.display)); });
    (b.staff || []).forEach(function (s) { ss.appendChild(h("option", { value: s.phone }, s.name + (s.role === "owner" ? " (malik)" : s.role ? " (" + s.role + ")" : ""))); });
    var gupta = (b.parties || []).find(function (p) { return /gupta/i.test(p.display || p.id); }) || (b.parties || [])[0];
    var owner = (b.staff || []).find(function (s) { return s.role === "owner"; }) || (b.staff || [])[0];
    if (gupta) { ps.value = gupta.id; S.sender.order = gupta.id; }
    if (owner) { ss.value = owner.phone; S.sender.owner = owner.phone; }
    updateSayParty();
    ps.addEventListener("change", function () { S.sender.order = ps.value; updateSayParty(); loadMessages("order"); });
    ss.addEventListener("change", function () { S.sender.owner = ss.value; loadMessages("owner"); });
  }
  function updateSayParty() {
    var p = (S.boot.parties || []).find(function (x) { return x.id === S.sender.order; });
    $("sayParty").textContent = p ? "Party: " + p.display : "";
  }

  function sampleChip(line, n) {
    return h("button", { class: "chip", type: "button", title: n.text || n.label, onclick: function () {
      send(line, { kind: n.audio_url ? "audio" : "text", sample_id: n.id, text: n.audio_url ? undefined : n.text });
    } }, h("span", { html: ICON.wave }), n.label || n.text);
  }

  function fillSamples() {
    var notes = (S.boot.samples && S.boot.samples.notes) || [];
    var bills = (S.boot.samples && S.boot.samples.bills) || [];
    ["order", "owner"].forEach(function (line) {
      var box = clear($("chips-" + line));
      notes.filter(function (n) { return (n.line || "order") === line; }).forEach(function (n) { box.appendChild(sampleChip(line, n)); });
      if (!box.children.length) box.appendChild(h("span", { class: "muted small" }, "Koi sample nahi"));
    });
    var say = clear($("sayChips"));
    notes.filter(function (n) { return (n.line || "order") === "order"; }).slice(0, 3).forEach(function (n) { say.appendChild(sampleChip("order", n)); });
    var bb = clear($("bills-owner"));
    bills.forEach(function (b) {
      bb.appendChild(h("button", { class: "billthumb", type: "button", title: b.label, onclick: function () {
        send("owner", { kind: "image", sample_id: b.id, text: b.label });
      } }, h("img", { src: b.image_url, alt: "", loading: "lazy" }), b.label));
    });
    if (!bills.length) bb.appendChild(h("span", { class: "muted small" }, "Koi sample bill nahi"));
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
      }).catch(fail("Vouchers load nahi hue"))
    ]);
  }

  function wireStatic() {
    document.querySelectorAll("[data-mic]").forEach(function (b) { if (MIC_OK) wireMic(b); });
    if (!MIC_OK) {
      document.querySelectorAll("[data-mic]").forEach(function (b) { b.hidden = true; });
      document.querySelectorAll("[data-nomic]").forEach(function (p) { p.hidden = false; });
      $("sayHow").hidden = true;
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
    $("resetBtn").addEventListener("click", function () {
      if (!confirm("Demo reset karein? Saare order, purchase aur stock shuru jaisa ho jayega.")) return;
      api("/api/demo/reset", { method: "POST" }).then(function () { location.reload(); }).catch(fail("Reset nahi hua"));
    });
  }

  function start() {
    wireStatic();
    renderHealth();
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
    function rate(idv) { var it = ITEMS.find(function (x) { return x[0] === idv; }); return it ? it[6] : 0; }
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
