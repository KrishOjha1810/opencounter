// OpenCounter, the distributor's phone app.
// Same server and data as the counter screen; four lists and the owner line, one thumb.
(function () {
  "use strict";
  var S = { tab: "aaj", orders: [], stock: [], udhaar: { parties: [], claims: [], total: 0 },
            ops: { pos: [], returns: [], to_pack: [] }, msgs: [], me: null, name: "",
            lowOnly: false, q: "", hints: [], busy: {}, user: null, auth: null, started: false };
  var view = document.getElementById("view");

  var STATE = {
    clarifying: ["Dukaan se poochh rahe", "warn"], awaiting_confirm: ["Haan ka intezaar", "warn"],
    confirmed: ["Pakka hua", "info"], billing: ["Bill ban raha", "info"],
    needs_attention: ["Aap dekhiye", "bad"], billed: ["Bill gaya", "ok"],
    cancelled: ["Cancel", ""], not_an_order: ["Order nahi tha", ""]
  };
  var TALLY = { created: ["Tally mein", "ok"], posted: ["Tally mein", "ok"], ok: ["Tally mein", "ok"],
    sent: ["Tally ko bheja", "info"], queued: ["Tally band, ruka", "warn"], pending: ["Tally baaki", "warn"],
    failed: ["Tally fail", "bad"], error: ["Tally fail", "bad"] };
  var DISPATCH = { pending: "Pack karna hai", dispatched: "Raste mein", delivered: "Pahunch gaya" };

  // ---------- tiny helpers ----------
  function h(tag, attrs) {
    var el = document.createElement(tag);
    for (var k in attrs || {}) {
      var v = attrs[k];
      if (v === null || v === undefined || v === false) continue;
      if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
      else if (k === "html") el.innerHTML = v;
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (var i = 2; i < arguments.length; i++) add(el, arguments[i]);
    return el;
  }
  function add(el, c) {
    if (c === null || c === undefined || c === false) return;
    if (Array.isArray(c)) return c.forEach(function (x) { add(el, x); });
    el.appendChild(c.nodeType ? c : document.createTextNode(String(c)));
  }
  function rs(n) { return n === null || n === undefined ? "-" : "₹" + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 0 }); }
  function num(n) { return Number(n).toLocaleString("en-IN", { maximumFractionDigits: 2 }); }
  function tag(map, k) { var s = map[k]; return s ? h("span", { class: "tag " + s[1] }, s[0]) : null; }
  function time(t) {
    if (!t) return "";
    var d = new Date(t.replace(" ", "T"));
    return isNaN(d) ? "" : d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
  }
  function today(t) { return t && t.slice(0, 10) === new Date().toISOString().slice(0, 10); }
  var tt;
  function toast(msg) {
    var el = document.getElementById("toast");
    el.textContent = msg; el.hidden = false;
    clearTimeout(tt); tt = setTimeout(function () { el.hidden = true; }, 2600);
  }
  function api(path, opts) {
    opts = opts || {};
    var init = { method: opts.method || "GET", headers: {} };
    if (opts.body instanceof FormData) init.body = opts.body;
    else if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers["Content-Type"] = "application/json"; }
    return fetch(path, init).then(function (r) {
      // session gone (logout elsewhere, or expired): back to the login screen
      if (r.status === 401 && path.indexOf("/api/auth/") !== 0 && path.indexOf("/api/onboarding") !== 0 && S.user) {
        S.user = null; loginScreen("Session khatam, dobara login kariye");
      }
      if (!r.ok) return r.text().then(function (t) {
        var m = t; try { m = JSON.parse(t).detail || t; } catch (e) { /* plain text */ }
        throw new Error(typeof m === "string" ? m : JSON.stringify(m));
      });
      return r.json();
    });
  }
  // a button that posts once, shows it is busy, and says what happened
  function act(label, cls, path, body, done) {
    return h("button", { class: "btn " + cls, type: "button", disabled: S.busy[path] || null, onclick: function () {
      if (S.busy[path]) return;
      S.busy[path] = true; render();
      api(path, { method: "POST", body: body }).then(function () { toast(done); })
        .catch(function (e) { toast("Nahi hua: " + e.message); })
        .then(function () { delete S.busy[path]; refresh(); });
    } }, label);
  }

  // ---------- data ----------
  function refresh() {
    return Promise.all([
      api("/api/orders").then(function (d) { S.orders = d; }),
      api("/api/stock").then(function (d) { S.stock = d; }),
      api("/api/udhaar").then(function (d) { S.udhaar = d; }),
      api("/api/pos").then(function (d) { S.ops.pos = d; }).catch(function () {}),
      api("/api/returns").then(function (d) { S.ops.returns = d; }).catch(function () {})
    ]).then(render).catch(function () { setLive(false); });
  }
  function loadChat() {
    if (!S.me) return Promise.resolve();
    return api("/api/messages?line=owner&sender=" + encodeURIComponent(S.me)).then(function (d) {
      S.msgs = d; if (S.tab === "bolo") render();
    });
  }

  // things only the owner can unblock: these drive the red counts on the tabs
  function needs() {
    var o = S.orders.filter(function (x) { return x.state === "needs_attention"; });
    var pay = (S.udhaar.claims || []).filter(function (c) { return c.state === "pending" && c.amount; });
    var ret = (S.ops.returns || []).filter(function (r) { return r.state === "requested"; });
    var po = (S.ops.pos || []).filter(function (p) { return p.state === "draft"; });
    var low = S.stock.filter(function (s) { return s.low; });
    return { orders: o, pay: pay, ret: ret, po: po, low: low };
  }
  function counts() {
    var n = needs();
    var c = { aaj: n.orders.length + n.pay.length + n.ret.length + n.po.length,
              orders: n.orders.length, stock: n.low.length, udhaar: n.pay.length };
    document.querySelectorAll("[data-count]").forEach(function (el) {
      var v = c[el.getAttribute("data-count")] || 0;
      el.hidden = !v; el.textContent = v;
    });
  }

  // ---------- cards ----------
  function orderCard(o) {
    var att = o.state === "needs_attention";
    var off = o.state === "cancelled" || o.state === "not_an_order";
    var lines = (o.lines || []).filter(function (l) { return l.status !== "removed"; });
    var card = h("article", { class: "card" + (att ? " att" : "") + (off ? " off" : "") },
      h("div", { class: "row" }, h("h3", null, o.party ? o.party.display : "Party pata nahi"), h("span", { class: "amt" }, rs(o.total))),
      h("div", { class: "meta" }, tag(STATE, o.state), o.bill_no ? tag(TALLY, o.tally_status) : null,
        o.dispatch && o.dispatch.state && o.state === "billed" ? h("span", { class: "tag" }, DISPATCH[o.dispatch.state] || o.dispatch.state) : null,
        h("span", null, [o.bill_no ? "Bill " + o.bill_no : null, time(o.created_at)].filter(Boolean).join(", "))),
      o.transcript ? h("p", { class: "said" }, h("q", { lang: "hi-Latn" }, o.transcript)) : null,
      lines.length ? h("ul", { class: "items" }, lines.map(function (l) {
        var ask = l.confidence === "ask" && !l.item_name;
        return h("li", { class: ask ? "ask" : null },
          h("span", null, l.item_name || (ask ? "Kaunsa? (" + (l.phrase || "") + ")" : "Pata nahi")),
          h("span", null, (l.qty !== null ? num(l.qty) : "?") + (l.unit ? " " + l.unit : "") + (l.amount ? ", " + rs(l.amount) : "")));
      })) : null,
      att && o.attention && o.attention.length ? h("p", { class: "why" }, o.attention.join(". ")) : null);
    var acts = h("div", { class: "acts" });
    if (att) acts.appendChild(act("Bill banao", "primary", "/api/orders/" + o.id + "/bill", undefined, "Bill ban raha hai, dukaan ko jayega"));
    if (o.pdf_url) acts.appendChild(h("a", { class: "btn quiet", href: o.pdf_url, target: "_blank", rel: "noopener" }, "Bill dekho"));
    if (o.state === "billed" && o.dispatch) {
      if (o.dispatch.state === "pending") acts.appendChild(act("Maal nikla", "quiet", "/api/orders/" + o.id + "/dispatch", undefined, "Dukaan ko bata diya: maal nikla"));
      else if (o.dispatch.state === "dispatched") acts.appendChild(act("Pahunch gaya", "quiet", "/api/orders/" + o.id + "/delivered", undefined, "Likh liya: pahunch gaya"));
    }
    if (!off && o.state !== "billed" && o.state !== "billing") acts.appendChild(act("Cancel", "danger", "/api/orders/" + o.id + "/cancel", undefined, "Order cancel kiya"));
    if (acts.children.length) card.appendChild(acts);
    return card;
  }
  function payCard(c) {
    var who = (c.party && c.party.display) || "Party";
    return h("article", { class: "card att" },
      h("div", { class: "row" }, h("h3", null, who + " ne paise bheje"), h("span", { class: "amt" }, rs(c.amount))),
      h("div", { class: "meta" }, h("span", { class: "tag bad" }, "Aapka haan chahiye"), h("span", null, [c.mode, time(c.created_at)].filter(Boolean).join(", "))),
      c.text ? h("p", { class: "said" }, h("q", null, c.text)) : null,
      isOwner() ? h("div", { class: "acts" },
        act("Haan, " + rs(c.amount) + " mile", "primary", "/api/payments/" + c.id + "/confirm", { amount_paise: Math.round(Number(c.amount) * 100) }, "Jama kiya, dukaan ko bata diya"),
        act("Nahi mile", "quiet", "/api/payments/" + c.id + "/reject", undefined, "Theek hai, baaki nahi badla")) : ownerNote());
  }
  function returnCard(r) {
    return h("article", { class: "card att" },
      h("div", { class: "row" }, h("h3", null, (r.party ? r.party.display : "Dukaan") + (r.kind === "damaged" ? ": kharab maal" : ": wapsi")), h("span", { class: "amt" }, r.credit_total ? rs(r.credit_total) : "")),
      h("div", { class: "meta" }, h("span", null, (r.item_name || "item poochh rahe") + (r.qty ? ", " + num(r.qty) + " " + (r.unit || "") : ""))),
      isOwner() ? h("div", { class: "acts" },
        act("Stock mein lo", "primary", "/api/returns/" + r.id + "/approve", { bucket: "stock" }, "Wapsi pakki, stock mein"),
        act("Kharab maal", "quiet", "/api/returns/" + r.id + "/approve", { bucket: "damaged" }, "Wapsi pakki, kharab maal"),
        act("Nahi", "danger", "/api/returns/" + r.id + "/reject", undefined, "Wapsi mana kar di")) : ownerNote());
  }
  function poCard(p) {
    return h("article", { class: "card att" },
      h("div", { class: "row" }, h("h3", null, "Supplier order: " + ((p.supplier && p.supplier.display) || "")), h("span", { class: "amt" }, rs(p.total))),
      h("div", { class: "meta" }, h("span", null, (p.lines || []).length + " item, bhejne se pehle dekh lijiye")),
      h("div", { class: "acts" },
        p.pdf_url ? h("a", { class: "btn quiet", href: p.pdf_url, target: "_blank", rel: "noopener" }, "PDF") : null,
        isOwner() ? act("Supplier ko bhejo", "primary", "/api/pos/" + p.id + "/send", undefined, "Supplier ko bhej diya") : null,
        act("Cancel", "danger", "/api/pos/" + p.id + "/cancel", undefined, "PO cancel")));
  }
  function ownerNote() { return h("p", { class: "why" }, "Yeh malik pakka karenge"); }
  function stockCard(s) {
    var cases = s.case_size > 1 ? Math.floor(s.available / s.case_size) : null;
    var pct = s.reorder_point ? Math.min(100, Math.round(100 * s.available / (s.reorder_point * 4))) : 100;
    return h("article", { class: "card" + (s.low ? " low" : "") },
      h("div", { class: "row" },
        h("div", null, h("h3", null, s.name), h("div", { class: "meta" }, h("span", null, "MRP " + rs(s.mrp)),
          s.low ? h("span", { class: "tag bad" }, "Kam hai" + (s.suggest_cases ? ", " + s.suggest_cases + " " + s.case_unit + " mangao" : "")) : null,
          s.reserved ? h("span", null, num(s.reserved) + " order mein ruka") : null)),
        h("div", { class: "qty" }, h("b", null, num(s.available)), h("small", null, "pcs" + (cases !== null ? ", " + cases + " " + s.case_unit : "")))),
      h("div", { class: "bar2", "aria-hidden": "true" }, h("i", { class: s.low ? "hi" : null, style: "width:" + Math.max(3, pct) + "%" })));
  }

  // ---------- tabs ----------
  var TABS = {
    aaj: function () {
      var n = needs();
      var todays = S.orders.filter(function (o) { return today(o.created_at) && o.state === "billed"; });
      var sale = todays.reduce(function (a, o) { return a + (o.total || 0); }, 0);
      var todo = [].concat(n.orders.map(orderCard), n.pay.map(payCard), n.ret.map(returnCard), n.po.map(poCard));
      return [
        h("div", { class: "kpis" },
          kpi(rs(sale), "Aaj ki bikri (" + todays.length + " bill)"),
          kpi(rs(S.udhaar.total), "Bazaar mein udhaar", S.udhaar.total ? "warn" : ""),
          kpi(String(todo.length), "Aapka haan chahiye", todo.length ? "bad" : ""),
          kpi(String(n.low.length), "Item kam hain", n.low.length ? "warn" : "")),
        h("div", { class: "h" }, h("h2", null, "Aapke haath mein"), h("small", null, "baaki sab app khud kar raha hai")),
        todo.length ? todo : h("p", { class: "empty" }, "Kuch nahi ruka. Naye order, payment aur wapsi yahan aayenge."),
        h("div", { class: "h" }, h("h2", null, "Abhi ke orders"), h("small", null, S.orders.length ? "sab dekho Orders mein" : "")),
        S.orders.filter(function (o) { return o.state !== "needs_attention"; }).slice(0, 3).map(orderCard),
        S.orders.length ? null : h("p", { class: "empty" }, "Abhi koi order nahi. Dukaan WhatsApp par bolegi, yahan dikhega.")
      ];
    },
    orders: function () {
      return [h("div", { class: "h" }, h("h2", null, "Orders"), h("small", null, S.orders.length + " haal ke")),
        S.orders.length ? S.orders.map(orderCard) : h("p", { class: "empty" }, "Abhi koi order nahi.")];
    },
    stock: function () {
      var q = S.q.toLowerCase();
      var rows = S.stock.filter(function (s) {
        return (!S.lowOnly || s.low) && (!q || (s.name + " " + (s.spoken || "")).toLowerCase().indexOf(q) >= 0);
      });
      return [
        h("div", { class: "search" },
          h("input", { type: "search", placeholder: "Item dhoondhiye", value: S.q, "aria-label": "Item dhoondhiye", oninput: function (e) {
            S.q = e.target.value; var pos = e.target.selectionStart; render();
            var i = view.querySelector("input[type=search]"); i.focus(); i.setSelectionRange(pos, pos);
          } }),
          h("button", { class: "chip", type: "button", "aria-pressed": S.lowOnly ? "true" : "false", onclick: function () { S.lowOnly = !S.lowOnly; render(); } }, "Sirf kam")),
        h("div", { class: "stock" }, rows.length ? rows.slice().sort(function (a, b) { return (b.low ? 1 : 0) - (a.low ? 1 : 0); }).map(stockCard) : h("p", { class: "empty" }, "Kuch nahi mila."))
      ];
    },
    udhaar: function () {
      var u = S.udhaar, pay = needs().pay;
      return [
        h("div", { class: "kpis" }, kpi(rs(u.total), "Kul lena hai", "warn"), kpi(String((u.parties || []).filter(function (p) { return p.outstanding > 0; }).length), "Dukaanein baaki")),
        pay.length ? [h("div", { class: "h" }, h("h2", null, "Paise aaye, aapka haan chahiye")), pay.map(payCard)] : null,
        h("div", { class: "h" }, h("h2", null, "Kis par kitna"), h("small", null, "limit ke saath")),
        (u.parties || []).slice().sort(function (a, b) { return b.outstanding - a.outstanding; }).map(function (p) {
          var pct = p.credit_limit ? Math.min(100, Math.round(100 * p.outstanding / p.credit_limit)) : 0;
          return h("article", { class: "card" },
            h("div", { class: "row" }, h("h3", null, p.display), h("span", { class: "amt" }, rs(p.outstanding))),
            h("div", { class: "meta" }, h("span", null, "Limit " + rs(p.credit_limit) + ", " + rs(p.room) + " aur de sakte"),
              pct >= 85 ? h("span", { class: "tag bad" }, "Limit ke paas") : null),
            h("div", { class: "bar2", "aria-hidden": "true" }, h("i", { class: pct >= 85 ? "hi" : null, style: "width:" + Math.max(2, pct) + "%" })));
        })
      ];
    },
    bolo: function () {
      var chat = h("div", { class: "chat", role: "log", "aria-live": "polite" },
        h("p", { class: "empty" }, "Bolke kaam kariye: maal aaya, stock kitna, aaj ka hisaab, supplier ko order. Mic dabaa ke boliye, chhodte hi jayega."),
        S.msgs.map(msgEl));
      return [chat, composer()];
    }
  };
  function kpi(v, label, cls) { return h("div", { class: "kpi " + (cls || "") }, h("b", null, v), h("span", null, label)); }

  // ---------- owner line ----------
  function msgEl(m) {
    var mine = m.direction === "in";
    var el = h("div", { class: "msg " + (mine ? "in" : "out") });
    if (m.audio_url) el.appendChild(h("button", { class: "play", type: "button", onclick: function () { new Audio(m.audio_url).play(); } }, "▶ Awaaz suniye"));
    if (m.text) el.appendChild(document.createTextNode(m.text));
    else if (mine && m.kind === "audio") el.appendChild(document.createTextNode("Awaaz bheji"));
    if (m.image_url && !mine) el.appendChild(h("img", { src: m.image_url, alt: "Bill", loading: "lazy" }));
    if (m.document_url) el.appendChild(h("div", null, h("a", { href: m.document_url, target: "_blank", rel: "noopener" }, "PDF kholiye")));
    if (!mine && m.buttons && m.buttons.length) el.appendChild(h("div", { class: "btns" }, m.buttons.map(function (b) {
      return h("button", { type: "button", onclick: function () { send({ kind: "button", button_id: b.id, text: b.label }); } }, b.label);
    })));
    el.appendChild(h("span", { class: "t" }, time(m.created_at)));
    return el;
  }
  var rec = { r: null, chunks: [], on: false };
  function composer() {
    var input = h("input", { type: "text", placeholder: "Likh ke bhejiye", "aria-label": "Likh ke bhejiye", enterkeyhint: "send", autocomplete: "off" });
    var mic = h("button", { class: "mic", type: "button", "aria-label": "Dabaa ke boliye, chhodne par jayega",
      html: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11z"/></svg>' });
    mic.addEventListener("pointerdown", function (e) { e.preventDefault(); startRec(mic); });
    ["pointerup", "pointerleave", "pointercancel"].forEach(function (ev) { mic.addEventListener(ev, function () { stopRec(mic); }); });
    return h("div", { class: "composer" },
      h("p", { class: "reclabel", hidden: true, id: "reclabel" }, "Sun raha hoon, boliye. Chhodne par jayega."),
      h("div", { class: "hints" }, S.hints.map(function (n) {
        return h("button", { type: "button", onclick: function () { send({ sample_id: n.id, text: n.label }); } }, n.label);
      })),
      h("form", { onsubmit: function (e) { e.preventDefault(); var t = input.value.trim(); if (t) { send({ kind: "text", text: t }); input.value = ""; } } }, input, mic));
  }
  function startRec(mic) {
    if (rec.on) return;
    if (!navigator.mediaDevices || !window.MediaRecorder) { toast("Is browser mein mic nahi chalega, likh ke bhejiye"); return; }
    rec.on = true;
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      if (!rec.on) { stream.getTracks().forEach(function (t) { t.stop(); }); return; }
      var type = ["audio/webm", "audio/mp4", "audio/ogg"].filter(function (t) { return MediaRecorder.isTypeSupported(t); })[0];
      rec.r = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
      rec.chunks = []; rec.t0 = Date.now();
      rec.r.ondataavailable = function (e) { if (e.data.size) rec.chunks.push(e.data); };
      rec.r.onstop = function () {
        stream.getTracks().forEach(function (t) { t.stop(); });
        if (Date.now() - rec.t0 < 500) { toast("Thoda der dabaa ke boliye"); return; }
        var blob = new Blob(rec.chunks, { type: rec.r.mimeType || "audio/webm" });
        var fd = new FormData();
        fd.append("file", blob, "note" + (/mp4/.test(blob.type) ? ".m4a" : ".webm"));
        send({ kind: "audio" }, fd);
      };
      rec.r.start();
      mic.classList.add("rec"); var l = document.getElementById("reclabel"); if (l) l.hidden = false;
    }).catch(function () { rec.on = false; toast("Mic ki ijaazat nahi mili. Phone par mic ke liye HTTPS chahiye."); });
  }
  function stopRec(mic) {
    if (!rec.on) return;
    rec.on = false;
    mic.classList.remove("rec"); var l = document.getElementById("reclabel"); if (l) l.hidden = true;
    if (rec.r && rec.r.state === "recording") rec.r.stop();
  }
  function send(o, fd) {
    if (!S.me) return toast("Malik ka number nahi mila");
    fd = fd || new FormData();
    fd.append("line", "owner"); fd.append("sender", S.me);
    fd.append("kind", o.kind || "text");
    if (o.text) fd.append("text", o.text);
    if (o.button_id) fd.append("button_id", o.button_id);
    if (o.sample_id) fd.append("sample_id", o.sample_id);
    api("/api/messages", { method: "POST", body: fd }).then(loadChat).catch(function (e) { toast("Nahi gaya: " + e.message); });
  }

  // ---------- render ----------
  function render() {
    var keepY = window.scrollY;
    view.textContent = "";
    add(view, TABS[S.tab]());
    counts();
    if (S.tab === "bolo") window.scrollTo(0, document.body.scrollHeight);
    else window.scrollTo(0, keepY);
  }
  function go(tab) {
    S.tab = tab;
    document.querySelectorAll(".tabs button").forEach(function (b) {
      if (b.getAttribute("data-tab") === tab) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    try { localStorage.setItem("oc-tab", tab); } catch (e) { /* private mode */ }
    window.scrollTo(0, 0);
    render();
    if (tab === "bolo") loadChat();
  }
  document.querySelectorAll(".tabs button").forEach(function (b) {
    b.addEventListener("click", function () { go(b.getAttribute("data-tab")); });
  });

  // ---------- live updates ----------
  function setLive(ok) {
    var el = document.getElementById("live");
    el.className = "live " + (ok ? "ok" : "bad");
    el.querySelector("em").textContent = ok ? "Live" : "Server se kata";
  }
  var timer;
  function soon() { clearTimeout(timer); timer = setTimeout(refresh, 250); }
  function connect() {
    var ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
    ws.onopen = function () { setLive(true); refresh(); loadChat(); };
    ws.onclose = function () { setLive(false); setTimeout(connect, 2000); };
    ws.onmessage = function (e) {
      var f; try { f = JSON.parse(e.data); } catch (x) { return; }
      if (f.type === "message") {
        var m = f.data;
        if (m.line === "owner" && m.sender === S.me && !S.msgs.some(function (x) { return x.id === m.id; })) {
          S.msgs.push(m);
          if (S.tab === "bolo") { render(); if (m.direction === "out" && m.audio_url) new Audio(m.audio_url).play().catch(function () {}); }
        }
      } else if (f.type === "udhaar") { S.udhaar = f.data; soon(); }
      else if (f.type === "ops") { S.ops = f.data; soon(); }
      else if (f.type === "order" || f.type === "stock" || f.type === "purchase") soon();
    };
  }

  // ---------- install ----------
  var deferred;
  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault(); deferred = e;
    document.getElementById("installBtn").hidden = false;
  });
  document.getElementById("installBtn").addEventListener("click", function () {
    if (!deferred) return;
    deferred.prompt();
    deferred.userChoice.then(function () { deferred = null; document.getElementById("installBtn").hidden = true; });
  });
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(function () {});

  // ---------- login, first-run setup, profile ----------
  function isOwner() { return !!(S.user && S.user.role === "owner"); }
  function gateMode(on) { document.body.classList.toggle("gate", !!on); }
  function field(label, attrs, hint) {
    var id = "f" + Math.random().toString(36).slice(2, 8);
    attrs = attrs || {}; attrs.id = id;
    var tag = attrs.tag, opts = attrs.options;
    delete attrs.tag; delete attrs.options;
    return h("div", { class: "field" }, h("label", { for: id }, label),
      tag === "select" ? h("select", attrs, opts) : h("input", attrs),
      hint ? h("small", null, hint) : null);
  }
  function afterLogin() {
    var n = new URLSearchParams(location.search).get("next");
    if (n && n.charAt(0) === "/" && n.charAt(1) !== "/") { location.href = n; return; }
    start();
  }
  function loginScreen(msg) {
    gateMode(true);
    var a = S.auth || {};
    document.getElementById("shop").textContent = a.company || "OpenCounter";
    document.getElementById("who").textContent = "Login kariye";
    var err = h("p", { class: "err", role: "alert" }, msg || "");
    var phone = h("input", { type: "tel", inputmode: "numeric", autocomplete: "username", placeholder: "98765 43210", id: "lphone", required: true });
    var pin = h("input", { type: "password", inputmode: "numeric", autocomplete: "current-password", maxlength: "6", placeholder: "4 se 6 number", id: "lpin", required: true });
    var btn = h("button", { class: "btn primary big", type: "submit" }, "Login");
    var form = h("form", { class: "auth", onsubmit: function (e) {
      e.preventDefault(); err.textContent = ""; btn.disabled = true;
      api("/api/auth/login", { method: "POST", body: { phone: phone.value, pin: pin.value } })
        .then(afterLogin).catch(function (x) { err.textContent = x.message; pin.value = ""; pin.focus(); })
        .then(function () { btn.disabled = false; });
    } },
      h("h1", null, "Namaste"),
      h("p", { class: "sub" }, "Apna mobile number aur PIN daaliye."),
      h("div", { class: "field" }, h("label", { for: "lphone" }, "Mobile number"), phone),
      h("div", { class: "field" }, h("label", { for: "lpin" }, "PIN"), pin),
      err, btn);
    var demo = a.demo && a.demo_login ? h("section", { class: "demo" },
      h("h2", null, "Demo dukaan taiyaar hai"),
      h("p", null, "Ek tap mein malik ban ke andar jaiye. Sab nakli data hai."),
      h("button", { class: "btn primary big", type: "button", onclick: function (e) {
        e.target.disabled = true;
        api("/api/auth/demo", { method: "POST" }).then(afterLogin)
          .catch(function (x) { e.target.disabled = false; toast("Nahi hua: " + x.message); });
      } }, "Demo mein jaiye"),
      h("p", { class: "creds" }, "Malik: " + a.demo_login.name + ", number " + a.demo_login.phone + ", PIN " + a.demo_login.pin)) : null;
    view.textContent = "";
    add(view, [demo, form]);
    if (!demo) phone.focus();
  }

  var STATES = ["Andhra Pradesh", "Assam", "Bihar", "Chhattisgarh", "Delhi", "Goa", "Gujarat", "Haryana", "Himachal Pradesh",
    "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Odisha", "Punjab", "Rajasthan", "Tamil Nadu",
    "Telangana", "Uttar Pradesh", "Uttarakhand", "West Bengal", "Jammu and Kashmir", "Other"];
  var GSTIN_RE = /^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/;
  function tenDigits(v) { var d = String(v || "").replace(/\D/g, ""); return d.length === 10 || (d.length === 12 && d.slice(0, 2) === "91"); }
  var W = null;
  function wizard() {
    gateMode(true);
    var edit = !!(S.auth && S.auth.user);
    return api("/api/onboarding").then(function (d) {
      if (d.first_run && !d.demo) d.shop.name = "";
      W = { step: 0, edit: edit, shop: d.shop, owner: { name: edit ? S.auth.user.short : "", phone: "", pin: "", pin2: "" },
            staff: [], parties: [], demo_parties: true, tally: d.tally, tallyTouched: !edit, have: d };
      document.getElementById("shop").textContent = edit ? "Dukaan setup" : "Nayi dukaan";
      document.getElementById("who").textContent = edit ? "Badliye aur save kariye" : "Pehli baar, 6 chhote kadam";
      wstep();
    }).catch(function (e) { loginScreen(e.message); });
  }
  var WSTEPS = [
    { t: "Dukaan", body: function () {
      return [
        field("Dukaan / business ka naam", { name: "nm", value: W.shop.name || "", autocomplete: "organization", required: true }),
        field("GSTIN (agar hai)", { name: "gstin", value: W.shop.gstin || "", maxlength: "15", autocapitalize: "characters", placeholder: "27ABCDE1234F1Z5" }, "15 akshar. Nahi hai to khaali chhodiye."),
        field("State", { tag: "select", name: "state", options: [h("option", { value: "" }, "Chuniye")].concat(STATES.map(function (s) {
          return h("option", { value: s, selected: W.shop.state === s || null }, s); })) }),
        field("UPI ID (agar hai)", { name: "upi", value: W.shop.upi || "", placeholder: "dukaan@okbank", autocapitalize: "none" }, "Bill par QR banega, dukaan seedha paise bhej sakegi.")];
    }, save: function (f) {
      var s = { name: f.nm.value.trim(), gstin: f.gstin.value.trim().toUpperCase(), state: f.state.value, upi: f.upi.value.trim() };
      if (!s.name) return "Dukaan ka naam likhiye";
      if (s.gstin && !GSTIN_RE.test(s.gstin)) return "GSTIN theek nahi. 15 akshar, jaise 27ABCDE1234F1Z5";
      if (s.upi && !/^[A-Za-z0-9._-]{2,64}@[A-Za-z0-9.-]{2,32}$/.test(s.upi)) return "UPI ID theek nahi, jaise naam@okbank";
      W.shop = s;
    } },
    { t: "Malik", body: function () {
      return [
        field("Aapka naam", { name: "nm", value: W.owner.name, autocomplete: "name", required: true }),
        W.edit ? null : field("Mobile number", { name: "phone", type: "tel", inputmode: "numeric", value: W.owner.phone, placeholder: "98765 43210", autocomplete: "tel" }, "Isi number se login karenge. Yahi aapka owner line WhatsApp hoga."),
        field(W.edit ? "Naya PIN (badalna ho to)" : "PIN banaiye", { name: "pin", type: "password", inputmode: "numeric", maxlength: "6", autocomplete: "new-password", value: W.owner.pin }, "4 se 6 number. Kisi ko mat bataiye."),
        field("PIN dobara", { name: "pin2", type: "password", inputmode: "numeric", maxlength: "6", autocomplete: "new-password", value: W.owner.pin2 })];
    }, save: function (f) {
      var o = { name: f.nm.value.trim(), phone: f.phone ? f.phone.value.trim() : "", pin: f.pin.value, pin2: f.pin2.value };
      if (!o.name) return "Apna naam likhiye";
      if (!W.edit && !tenDigits(o.phone)) return "Mobile number 10 digit ka likhiye";
      if ((!W.edit || o.pin) && !/^\d{4,6}$/.test(o.pin)) return "PIN 4 se 6 number ka rakhiye";
      if (o.pin !== o.pin2) return "Dono PIN ek jaise nahi hain";
      W.owner = o;
    } },
    { t: "Staff", skip: true, body: function () {
      var have = (W.have.staff || []).filter(function (s) { return s.role === "staff"; });
      return [
        h("p", { class: "sub" }, "Munshi ya counter wale ka apna login. Staff payment pakki, wapsi aur supplier PO nahi kar sakta."),
        list(have.map(function (s) { return [s.name, s.phone, null]; }).concat(W.staff.map(function (s, i) {
          return [s.name, s.phone, function () { W.staff.splice(i, 1); wstep(); }]; }))),
        h("fieldset", null, h("legend", null, "Naya staff"),
          field("Naam", { name: "nm" }), field("Mobile number", { name: "phone", type: "tel", inputmode: "numeric", placeholder: "98765 43210" }),
          field("Unka PIN", { name: "pin", type: "password", inputmode: "numeric", maxlength: "6", autocomplete: "new-password" }),
          field("PIN dobara", { name: "pin2", type: "password", inputmode: "numeric", maxlength: "6", autocomplete: "new-password" }),
          h("button", { class: "btn quiet", type: "button", onclick: addStaff }, "Staff jodiye"))];
    }, save: function (f) { if (f.nm.value.trim()) return addStaff(); } },
    { t: "Dukaanein", skip: true, body: function () {
      return [
        h("p", { class: "sub" }, "Jo retailer aapko WhatsApp par order bhejte hain. Baad mein bhi jod sakte hain."),
        h("button", { class: "btn quiet", type: "button", onclick: function () { W.demo_parties = true; W.step++; wstep(); } }, "Demo data use karo"),
        h("small", { class: "note" }, "Sample dukaanein (Gupta Kirana, Sharma General Store...) pehle se hain, unse demo chala sakte hain."),
        list(W.parties.map(function (p, i) { return [p.name, p.phone + ", limit " + rs(p.credit_limit), function () { W.parties.splice(i, 1); wstep(); }]; })),
        h("fieldset", null, h("legend", null, "Nayi dukaan"),
          field("Dukaan ka naam", { name: "nm" }), field("WhatsApp number", { name: "phone", type: "tel", inputmode: "numeric", placeholder: "98765 43210" }),
          field("Udhaar limit (rupaye)", { name: "limit", type: "number", inputmode: "numeric", min: "0", step: "500", value: "20000" }),
          h("button", { class: "btn quiet", type: "button", onclick: addParty }, "Dukaan jodiye"))];
    }, save: function (f) { if (f.nm.value.trim()) return addParty(); } },
    { t: "Tally", body: function () {
      var out = h("p", { class: "result", role: "status" });
      return [
        h("p", { class: "sub" }, "Jis computer par TallyPrime chalta hai uska address. Tally mein F1 Help, Settings, Connectivity mein port dikhta hai (aksar 9000)."),
        field("Host", { name: "host", value: W.tally.host, autocapitalize: "none", oninput: function () { W.tallyTouched = true; } }),
        field("Port", { name: "port", type: "number", inputmode: "numeric", value: String(W.tally.port || 9000), oninput: function () { W.tallyTouched = true; } }),
        h("button", { class: "btn quiet", type: "button", onclick: function (e) {
          var f = e.target.form; out.textContent = "Dekh rahe hain..."; out.className = "result";
          api("/api/onboarding/tally-test", { method: "POST", body: { host: f.host.value.trim(), port: Number(f.port.value) } })
            .then(function (r) { out.textContent = r.message; out.className = "result " + (r.ok ? "ok" : "bad"); })
            .catch(function (x) { out.textContent = x.message; out.className = "result bad"; });
        } }, "Connection test kariye"), out];
    }, save: function (f) {
      var host = f.host.value.trim(), port = Number(f.port.value);
      if (!/^[A-Za-z0-9.-]+$/.test(host) || !(port > 0 && port < 65536)) return "Host ya port theek nahi";
      W.tally = { host: host, port: port };
    } },
    { t: "WhatsApp", body: function () {
      return [
        h("p", { class: "sub" }, "WhatsApp jodna zaroori nahi. Iske bina bhi counter screen ke phone se poora kaam dekh sakte hain."),
        h("p", { class: "sub" }, "Asli WhatsApp ke liye Meta ka token aur phone ID server ki .env file mein daaliye, phir server dobara chalaiye."),
        h("a", { class: "btn quiet", href: "/docs/WHATSAPP.md", target: "_blank", rel: "noopener" }, "WhatsApp setup guide padhiye")];
    } }
  ];
  function list(rows) {
    if (!rows.length) return null;
    return h("ul", { class: "added" }, rows.map(function (r) {
      return h("li", null, h("span", null, h("b", null, r[0]), " ", r[1]),
        r[2] ? h("button", { type: "button", class: "x", "aria-label": r[0] + " hataiye", onclick: r[2] }, "Hataiye") : null);
    }));
  }
  function addStaff() {
    var f = view.querySelector("form.wiz");
    var s = { name: f.nm.value.trim(), phone: f.phone.value.trim(), pin: f.pin.value, pin2: f.pin2.value };
    var e = !s.name ? "Staff ka naam likhiye" : !tenDigits(s.phone) ? "Staff ka mobile 10 digit ka likhiye"
      : !/^\d{4,6}$/.test(s.pin) ? "Staff ka PIN 4 se 6 number ka" : s.pin !== s.pin2 ? "Staff ke dono PIN ek jaise nahi" : "";
    if (e) { werr(e); return e; }
    W.staff.push(s); wstep();
  }
  function addParty() {
    var f = view.querySelector("form.wiz");
    var p = { name: f.nm.value.trim(), phone: f.phone.value.trim(), credit_limit: Number(f.limit.value || 0) };
    var e = !p.name ? "Dukaan ka naam likhiye" : !tenDigits(p.phone) ? "WhatsApp number 10 digit ka likhiye" : p.credit_limit < 0 ? "Limit minus nahi" : "";
    if (e) { werr(e); return e; }
    W.parties.push(p); W.demo_parties = false; wstep();
  }
  function werr(msg) { var el = view.querySelector(".err"); if (el) el.textContent = msg; }
  function wstep() {
    var st = WSTEPS[W.step], last = W.step === WSTEPS.length - 1;
    var err = h("p", { class: "err", role: "alert" });
    var form = h("form", { class: "wiz auth", novalidate: true, onsubmit: function (e) {
      e.preventDefault();
      var bad = st.save && st.save(form);
      if (bad) { err.textContent = bad; return; }
      if (last) return wsave(err);
      W.step++; wstep();
    } },
      h("ol", { class: "steps", "aria-label": "Kadam" }, WSTEPS.map(function (s, i) {
        return h("li", { class: i < W.step ? "done" : i === W.step ? "now" : null, "aria-current": i === W.step ? "step" : null }, s.t);
      })),
      h("h1", null, (W.step + 1) + ". " + st.t),
      st.body(), err,
      h("div", { class: "nav" },
        W.step ? h("button", { class: "btn quiet", type: "button", onclick: function () { W.step--; wstep(); } }, "Peeche") : null,
        st.skip ? h("button", { class: "btn quiet", type: "button", onclick: function () { W.step++; wstep(); } }, "Chhodiye") : null,
        h("button", { class: "btn primary big", type: "submit" }, last ? (W.edit ? "Save kariye" : "Dukaan shuru kariye") : "Aage")),
      W.edit ? h("button", { class: "btn quiet", type: "button", onclick: function () { location.replace("/app/"); } }, "Bina badle wapas") : null);
    view.textContent = "";
    add(view, form);
    window.scrollTo(0, 0);
  }
  function wsave(err) {
    var body = { shop: W.shop, staff: W.staff, parties: W.parties, demo_parties: W.demo_parties,
                 owner: W.owner, tally: W.tallyTouched ? W.tally : null };
    var b = view.querySelector("button[type=submit]"); b.disabled = true;
    api("/api/onboarding", { method: "POST", body: body }).then(function () {
      toast(W.edit ? "Save ho gaya" : "Dukaan taiyaar hai");
      history.replaceState(null, "", "/app/");
      start();
    }).catch(function (x) { err.textContent = x.message; b.disabled = false; });
  }

  function profile() {
    var u = S.user, btn = document.getElementById("profileBtn");
    btn.hidden = false;
    btn.textContent = (u.short || u.name || "?").trim().charAt(0).toUpperCase();
    btn.setAttribute("aria-label", "Profile: " + u.short);
    btn.onclick = function () {
      var old = document.getElementById("sheet");
      if (old) { old.remove(); return; }
      var sheet = h("div", { class: "sheet", id: "sheet", role: "dialog", "aria-label": "Profile" },
        h("b", null, u.short || u.name),
        h("span", null, (u.role === "owner" ? "Malik" : "Staff") + ", " + u.phone),
        S.auth && S.auth.demo ? h("span", { class: "tag warn" }, "Demo dukaan") : null,
        u.role === "owner" ? h("a", { class: "btn quiet", href: "/app/#setup", onclick: function (e) { e.preventDefault(); location.hash = "setup"; location.reload(); } }, "Dukaan setup") : null,
        h("button", { class: "btn danger", type: "button", onclick: function () {
          api("/api/auth/logout", { method: "POST" }).then(function () { location.replace("/app/"); });
        } }, "Logout"));
      document.body.appendChild(sheet);
    };
  }

  // ---------- start ----------
  try { var t = localStorage.getItem("oc-tab"); if (t && TABS[t]) S.tab = t; } catch (e) { /* private mode */ }
  function start() {
    var sheet = document.getElementById("sheet"); if (sheet) sheet.remove();
    return api("/api/auth/me").then(function (a) {
      S.auth = a;
      if (!a.user) return a.needs_onboarding ? wizard() : loginScreen();
      S.user = a.user;
      if (location.hash === "#setup" && a.user.role === "owner") return wizard();
      openApp();
    }).catch(function () { setLive(false); toast("Server se baat nahi hui"); });
  }
  function openApp() {
    gateMode(false);
    profile();
    S.me = S.user.line_phone || S.user.phone;
    api("/api/bootstrap").then(function (b) {
      document.getElementById("shop").textContent = (b.company && b.company.name) || b.name || "OpenCounter";
      document.getElementById("who").textContent = S.user.short + (isOwner() ? " (malik)" : " (staff)") + (S.auth.demo ? ", demo" : "");
      S.hints = ((b.samples && b.samples.notes) || []).filter(function (n) { return n.line === "owner"; }).slice(0, 6);
    }).catch(function () {}).then(function () {
      go(S.tab);
      if (!S.started) { S.started = true; connect(); } else refresh();
    });
  }
  start();
})();
