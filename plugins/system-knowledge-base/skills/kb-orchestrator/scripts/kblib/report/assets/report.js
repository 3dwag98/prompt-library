/* Knowledge-base report - interactivity. No external dependencies. */
(function () {
  "use strict";
  var doc = document, root = doc.documentElement;
  function $(sel, el) { return (el || doc).querySelector(sel); }
  function $$(sel, el) { return Array.prototype.slice.call((el || doc).querySelectorAll(sel)); }
  function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } }

  /* ---------------- theme & depth ---------------- */
  var theme = store("kb-theme");
  if (theme) root.setAttribute("data-theme", theme);
  $("#theme").addEventListener("click", function () {
    var dark = root.getAttribute("data-theme") ? root.getAttribute("data-theme") === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    var next = dark ? "light" : "dark";
    root.setAttribute("data-theme", next); store("kb-theme", next);
  });
  function setDepth(d) {
    root.setAttribute("data-depth", d); store("kb-depth", d);
    $$(".depth button").forEach(function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-depth") === d ? "true" : "false"); });
  }
  setDepth(store("kb-depth") || "functional");
  $$(".depth button").forEach(function (b) { b.addEventListener("click", function () { setDepth(b.getAttribute("data-depth")); }); });
  $("#print").addEventListener("click", function () { window.print(); });
  $(".navtoggle").addEventListener("click", function () { doc.body.classList.toggle("nav-open"); });
  $$(".side a").forEach(function (a) { a.addEventListener("click", function () { doc.body.classList.remove("nav-open"); }); });

  /* ---------------- active section in nav ---------------- */
  if ("IntersectionObserver" in window) {
    var links = {};
    $$(".side a").forEach(function (a) { links[a.getAttribute("href").slice(1)] = a; });
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting && links[en.target.id]) {
          $$(".side a.active").forEach(function (x) { x.classList.remove("active"); });
          links[en.target.id].classList.add("active");
        }
      });
    }, { rootMargin: "-20% 0px -70% 0px" });
    $$("section.sec").forEach(function (s) { io.observe(s); });
  }

  /* ---------------- tables ---------------- */
  function initTable(wrap) {
    var tbody = $("tbody", wrap), rows = $$("tr", tbody), pageSize = parseInt(wrap.getAttribute("data-page") || "25", 10);
    var state = { q: "", st: {}, page: 0, all: false, sortCol: -1, dir: 1 };
    var pager = $(".pager", wrap), input = $(".tfilter", wrap);
    function visible() {
      var anySt = Object.keys(state.st).length > 0;
      return rows.filter(function (r) {
        if (anySt && !state.st[r.getAttribute("data-st")]) return false;
        if (state.q) {
          var hay = r.getAttribute("data-q") || "";
          return state.q.split(/\s+/).every(function (t) { return hay.indexOf(t) >= 0; });
        }
        return true;
      });
    }
    function render() {
      var vis = visible(), n = vis.length, pages = Math.max(1, Math.ceil(n / pageSize));
      if (state.page >= pages) state.page = pages - 1;
      var from = state.all ? 0 : state.page * pageSize, to = state.all ? n : Math.min(n, from + pageSize);
      rows.forEach(function (r) { r.hidden = true; });
      vis.forEach(function (r, i) { r.hidden = !(i >= from && i < to); });
      pager.textContent = "";
      if (n <= pageSize && !state.q && !Object.keys(state.st).length) return;
      var info = doc.createElement("span");
      info.textContent = n ? ("Showing " + (from + 1) + "–" + to + " of " + n + (n !== rows.length ? " (filtered from " + rows.length + ")" : "")) : "No matching rows";
      var ctl = doc.createElement("span");
      if (n > pageSize) {
        var prev = btn("‹ Prev", state.all || state.page === 0, function () { state.page--; render(); });
        var next = btn("Next ›", state.all || state.page >= pages - 1, function () { state.page++; render(); });
        var all = btn(state.all ? "Paginate" : "Show all", false, function () { state.all = !state.all; render(); });
        ctl.appendChild(prev); ctl.appendChild(doc.createTextNode(" ")); ctl.appendChild(next); ctl.appendChild(doc.createTextNode(" ")); ctl.appendChild(all);
      }
      pager.appendChild(info); pager.appendChild(ctl);
    }
    function btn(label, disabled, fn) { var b = doc.createElement("button"); b.textContent = label; b.disabled = disabled; b.addEventListener("click", fn); return b; }
    if (input) input.addEventListener("input", function () { state.q = input.value.toLowerCase().trim(); state.page = 0; render(); });
    $$(".fchip", wrap).forEach(function (c) {
      c.addEventListener("click", function () {
        var s = c.getAttribute("data-st");
        if (state.st[s]) { delete state.st[s]; c.setAttribute("aria-pressed", "false"); } else { state.st[s] = 1; c.setAttribute("aria-pressed", "true"); }
        state.page = 0; render();
      });
    });
    $$("th", wrap).forEach(function (th, ci) {
      th.addEventListener("click", function () {
        state.dir = state.sortCol === ci ? -state.dir : 1; state.sortCol = ci;
        $$("th", wrap).forEach(function (x) { x.removeAttribute("aria-sort"); });
        th.setAttribute("aria-sort", state.dir > 0 ? "ascending" : "descending");
        rows.sort(function (a, b) {
          var x = (a.children[ci] && a.children[ci].getAttribute("data-k")) || "", y = (b.children[ci] && b.children[ci].getAttribute("data-k")) || "";
          return x.localeCompare(y, undefined, { numeric: true, sensitivity: "base" }) * state.dir;
        });
        rows.forEach(function (r) { tbody.appendChild(r); });
        render();
      });
    });
    var csv = $(".tcsv", wrap);
    if (csv) csv.addEventListener("click", function () {
      var heads = $$("th", wrap).map(function (th) { return th.offsetParent === null ? null : th.textContent.trim(); });
      var lines = [heads.filter(function (h) { return h !== null; })];
      visible().forEach(function (r) {
        var cells = [];
        Array.prototype.forEach.call(r.children, function (td, i) { if (heads[i] !== null) cells.push(td.innerText.replace(/\s+/g, " ").trim()); });
        lines.push(cells);
      });
      var text = lines.map(function (l) { return l.map(function (c) { return /[",\n]/.test(c) ? '"' + c.replace(/"/g, '""') + '"' : c; }).join(","); }).join("\n");
      var a = doc.createElement("a");
      a.href = URL.createObjectURL(new Blob(["﻿" + text], { type: "text/csv;charset=utf-8" }));
      a.download = (wrap.id || "table").replace(/^t-/, "") + ".csv";
      doc.body.appendChild(a); a.click(); setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 500);
    });
    wrap._showAll = function (on) { state.all = on; render(); };
    render();
  }
  $$(".dt-wrap").forEach(initTable);
  window.addEventListener("beforeprint", function () {
    $$(".dt-wrap").forEach(function (w) { w._showAll && w._showAll(true); });
    $$("details").forEach(function (d) { d.setAttribute("data-was", d.open ? "1" : "0"); d.open = true; });
  });
  window.addEventListener("afterprint", function () {
    $$(".dt-wrap").forEach(function (w) { w._showAll && w._showAll(false); });
    $$("details").forEach(function (d) { d.open = d.getAttribute("data-was") === "1"; });
  });

  /* ---------------- drawer ---------------- */
  var drawer = $("#drawer"), body = $(".dr-body", drawer), crumb = $(".dr-crumb", drawer), history_ = [];
  function openRef(id, push) {
    var tpl = doc.getElementById("d-" + id);
    if (!tpl) return false;
    if (push !== false && drawer.getAttribute("data-cur") && drawer.getAttribute("data-cur") !== id) history_.push(drawer.getAttribute("data-cur"));
    body.textContent = "";
    body.appendChild(tpl.content ? tpl.content.cloneNode(true) : tpl.cloneNode(true));
    body.scrollTop = 0;
    drawer.setAttribute("data-cur", id);
    drawer.classList.add("open"); drawer.setAttribute("aria-hidden", "false");
    crumb.textContent = history_.slice(-3).concat([id]).join("  ›  ");
    $("#dr-back").disabled = history_.length === 0;
    if (location.hash !== "#e/" + id) history.replaceState(null, "", "#e/" + id);
    return true;
  }
  function closeDrawer() {
    drawer.classList.remove("open"); drawer.setAttribute("aria-hidden", "true"); drawer.removeAttribute("data-cur"); history_ = [];
    if (location.hash.indexOf("#e/") === 0) history.replaceState(null, "", location.pathname + location.search);
  }
  $("#dr-close").addEventListener("click", closeDrawer);
  $("#dr-back").addEventListener("click", function () { var p = history_.pop(); if (p) openRef(p, false); });
  doc.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { if ($("#qres").classList.contains("open")) closeSearch(); else closeDrawer(); }
    if (e.key === "Enter" && e.target && e.target.getAttribute && e.target.getAttribute("data-ref") && e.target.tagName !== "A") openRef(e.target.getAttribute("data-ref"));
    if (e.key === "/" && doc.activeElement === doc.body) { e.preventDefault(); $("#q").focus(); }
  });
  doc.addEventListener("click", function (e) {
    var t = e.target.closest ? e.target.closest("[data-ref]") : null;
    if (t) {
      if (openRef(t.getAttribute("data-ref"))) { e.preventDefault(); return; }
    }
    var tr = e.target.closest ? e.target.closest("tr[data-row-ref]") : null;
    if (tr && !e.target.closest("a,button,summary")) openRef(tr.getAttribute("data-row-ref"));
  });
  function fromHash() {
    var h = decodeURIComponent(location.hash || "");
    if (h.indexOf("#e/") === 0) openRef(h.slice(3));
  }
  window.addEventListener("hashchange", fromHash);
  fromHash();

  /* ---------------- search ---------------- */
  var idx = [];
  try { idx = JSON.parse($("#search-index").textContent); } catch (e) { idx = []; }
  idx.forEach(function (r) { r._l = (r[1] || "").toLowerCase(); r._h = (r[0] + " " + r[1] + " " + r[2] + " " + r[3]).toLowerCase(); });
  var q = $("#q"), res = $("#qres"), sel = -1;
  function closeSearch() { res.classList.remove("open"); sel = -1; }
  function runSearch() {
    var s = q.value.toLowerCase().trim();
    res.textContent = ""; sel = -1;
    if (s.length < 2) { closeSearch(); return; }
    var toks = s.split(/\s+/);
    var hits = idx.filter(function (r) { return toks.every(function (t) { return r._h.indexOf(t) >= 0; }); });
    hits.sort(function (a, b) {
      var sa = (a._l.indexOf(s) === 0 ? 0 : a._l.indexOf(s) > 0 ? 1 : 2), sb = (b._l.indexOf(s) === 0 ? 0 : b._l.indexOf(s) > 0 ? 1 : 2);
      return sa - sb || a._l.length - b._l.length;
    });
    hits.slice(0, 14).forEach(function (r) {
      var row = doc.createElement("div"); row.className = "qr"; row.setAttribute("role", "option"); row.setAttribute("data-ref", r[0]);
      var k = doc.createElement("span"); k.className = "qr-k"; k.textContent = r[2];
      var t = doc.createElement("span"); t.className = "qr-t"; t.textContent = r[1];
      var x = doc.createElement("span"); x.className = "qr-x"; x.textContent = r[3];
      row.appendChild(k); row.appendChild(t); row.appendChild(x);
      row.addEventListener("click", function () { closeSearch(); });
      res.appendChild(row);
    });
    if (!hits.length) { var n = doc.createElement("div"); n.className = "qr-none"; n.textContent = "No match. Try fewer words."; res.appendChild(n); }
    else if (hits.length > 14) { var m = doc.createElement("div"); m.className = "qr-none"; m.textContent = (hits.length - 14) + " more - refine the search"; res.appendChild(m); }
    res.classList.add("open");
  }
  q.addEventListener("input", runSearch);
  q.addEventListener("focus", function () { if (q.value.trim().length > 1) runSearch(); });
  q.addEventListener("keydown", function (e) {
    var items = $$(".qr", res);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      sel = Math.max(0, Math.min(items.length - 1, sel + (e.key === "ArrowDown" ? 1 : -1)));
      items.forEach(function (it, i) { it.classList.toggle("sel", i === sel); });
      if (items[sel]) items[sel].scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter") {
      var it = items[sel >= 0 ? sel : 0];
      if (it) { openRef(it.getAttribute("data-ref")); closeSearch(); }
    }
  });
  doc.addEventListener("click", function (e) { if (!e.target.closest(".search")) closeSearch(); });

  /* ---------------- tooltip ---------------- */
  var tip = $("#tip");
  function showTip(el, x, y) { tip.textContent = el.getAttribute("data-tip"); tip.style.display = "block"; tip.style.left = Math.min(x + 12, innerWidth - 330) + "px"; tip.style.top = (y + 14) + "px"; }
  $$("[data-tip]").forEach(function (el) {
    el.addEventListener("pointermove", function (e) { showTip(el, e.clientX, e.clientY); });
    el.addEventListener("pointerleave", function () { tip.style.display = "none"; });
    el.addEventListener("focus", function () { var r = el.getBoundingClientRect(); showTip(el, r.left, r.bottom); });
    el.addEventListener("blur", function () { tip.style.display = "none"; });
  });

  /* ---------------- diagrams: download as a standalone SVG (styles and theme colours inlined) ---------------- */
  function downloadSvg(svg, fig) {
    var clone = svg.cloneNode(true);
    clone.setAttribute("width", svg.getAttribute("viewBox").split(" ")[2]);
    clone.setAttribute("height", svg.getAttribute("viewBox").split(" ")[3]);
    var css = "", root = getComputedStyle(doc.documentElement), vars = [];
    for (var i = 0; i < root.length; i++) { if (root[i].indexOf("--") === 0) vars.push(root[i] + ":" + root.getPropertyValue(root[i])); }
    Array.prototype.forEach.call(doc.styleSheets, function (sh) {
      try { Array.prototype.forEach.call(sh.cssRules, function (r) { if (r.selectorText && /\.kbd|\.node|\.edge|\.lane/.test(r.selectorText)) css += r.cssText + "\n"; }); } catch (e) { }
    });
    var st = doc.createElementNS("http://www.w3.org/2000/svg", "style");
    st.textContent = "svg{" + vars.join(";") + ";font-family:" + root.getPropertyValue("--font") + ";background:" + root.getPropertyValue("--surface") + "}\n" + css;
    clone.insertBefore(st, clone.firstChild);
    var blob = new Blob(['<?xml version="1.0" encoding="UTF-8"?>\n' + new XMLSerializer().serializeToString(clone)], { type: "image/svg+xml" });
    var a = doc.createElement("a"); a.href = URL.createObjectURL(blob);
    a.download = ((fig.id || (svg.getAttribute("aria-label") || "diagram")).replace(/[^\w-]+/g, "-").toLowerCase()) + ".svg";
    doc.body.appendChild(a); a.click(); setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 500);
  }

  /* ---------------- drill-down and dictionary: filter, expand all ---------------- */
  $$(".xtools").forEach(function (bar) {
    var sec = bar.closest("section") || doc;
    var input = $(".xfilter", bar);
    var blocks = function () { return $$("details.xsys, details.xtable", sec); };
    if (input) input.addEventListener("input", function () {
      var q = input.value.toLowerCase().trim();
      blocks().forEach(function (d) {
        if (!q) { d.classList.remove("hidden-by-filter"); $$("details.xep, details.xp", d).forEach(function (x) { x.classList.remove("hidden-by-filter"); }); return; }
        var inner = $$("details.xep, details.xp", d), any = false;
        inner.forEach(function (x) { var hit = x.textContent.toLowerCase().indexOf(q) >= 0; x.classList.toggle("hidden-by-filter", !hit); if (hit) any = true; });
        var self = (d.getAttribute("data-text") || $("summary", d).textContent).toLowerCase().indexOf(q) >= 0;
        if (self) inner.forEach(function (x) { x.classList.remove("hidden-by-filter"); });
        d.classList.toggle("hidden-by-filter", !(self || any));
        if (any && !self) d.open = true;
      });
    });
    $$(".xall", bar).forEach(function (b) {
      b.addEventListener("click", function () { var on = b.getAttribute("data-open") === "1"; $$("details", sec).forEach(function (d) { if (!d.closest("figure")) d.open = on; }); });
    });
  });
  // jump links into the drill-down open the target and its parents
  doc.addEventListener("click", function (e) {
    var a = e.target.closest("a.xjump");
    if (!a) return;
    var t = doc.getElementById(a.getAttribute("href").slice(1));
    if (!t) return;
    e.preventDefault();
    for (var p = t; p; p = p.parentElement) { if (p.tagName === "DETAILS") p.open = true; }
    t.scrollIntoView({ behavior: "smooth", block: "start" });
  });

  /* ---------------- diagrams: zoom, pan, fullscreen, highlight ---------------- */
  $$("figure.diagram").forEach(function (fig) {
    var view = $(".dg-view", fig), svg = $("svg", view);
    if (!svg) return;
    var W = parseFloat(svg.getAttribute("width")), H = parseFloat(svg.getAttribute("height")), scale = 1;
    function apply() { svg.setAttribute("width", Math.round(W * scale)); svg.setAttribute("height", Math.round(H * scale)); }
    // fit to the width, but never shrink text below a readable size: wide diagrams scroll instead
    function fit() { var avail = Math.max(200, view.clientWidth - 20); scale = Math.max(Math.min(1, avail / W), Math.min(1, 0.62)); apply(); }
    fit();
    window.addEventListener("resize", function () { if (scale <= 1) fit(); });
    $$(".dg-tools button", fig).forEach(function (b) {
      b.addEventListener("click", function () {
        var z = b.getAttribute("data-z");
        if (z === "in") { scale = Math.min(4, scale * 1.25); apply(); }
        else if (z === "out") { scale = Math.max(0.15, scale / 1.25); apply(); }
        else if (z === "fit") fit();
        else if (z === "all") { scale = Math.max(0.15, Math.min(1, (view.clientWidth - 20) / W)); apply(); }
        else if (z === "svg") downloadSvg(svg, fig);
        else if (z === "full") {
          if (doc.fullscreenElement) doc.exitFullscreen();
          else if (fig.requestFullscreen) fig.requestFullscreen().then(function () { setTimeout(fit, 60); }).catch(function () { fig.classList.toggle("fs"); fit(); });
          else { fig.classList.toggle("fs"); fit(); }
        }
      });
    });
    view.addEventListener("wheel", function (e) {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault(); scale = Math.max(0.15, Math.min(4, scale * (e.deltaY < 0 ? 1.1 : 0.9))); apply();
    }, { passive: false });
    var drag = null;
    view.addEventListener("pointerdown", function (e) {
      if (e.target.closest("[data-ref]") || e.button !== 0) return;
      drag = { x: e.clientX, y: e.clientY, l: view.scrollLeft, t: view.scrollTop }; view.classList.add("drag");
    });
    window.addEventListener("pointermove", function (e) { if (drag) { view.scrollLeft = drag.l - (e.clientX - drag.x); view.scrollTop = drag.t - (e.clientY - drag.y); } });
    window.addEventListener("pointerup", function () { drag = null; view.classList.remove("drag"); });
    // neighbourhood highlight on graph diagrams
    if (svg.classList.contains("kbd-land") || svg.classList.contains("kbd-msg") || svg.classList.contains("kbd-er") || svg.classList.contains("kbd-sm") || svg.classList.contains("kbd-arch")) {
      $$(".node", svg).forEach(function (n) {
        var id = n.getAttribute("data-node");
        function on() {
          svg.classList.add("hl"); n.classList.add("on");
          $$('.edge, .elabel', svg).forEach(function (e) {
            var s = e.getAttribute("data-src"), d = e.getAttribute("data-dst");
            if (s === id || d === id) {
              e.classList.add("on");
              var other = s === id ? d : s;
              $$('.node', svg).forEach(function (m) { if (m.getAttribute("data-node") === other) m.classList.add("on"); });
            }
          });
        }
        function off() { svg.classList.remove("hl"); $$(".on", svg).forEach(function (x) { x.classList.remove("on"); }); }
        n.addEventListener("pointerenter", on); n.addEventListener("pointerleave", off);
        n.addEventListener("focus", on); n.addEventListener("blur", off);
      });
    }
  });
})();
