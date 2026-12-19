// Live header refresh + client-side countdowns + album filters. No dependencies.
(function () { try {
  "use strict";

  function fmt(sec) {
    sec = Math.max(0, Math.floor(sec));
    var d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600),
        m = Math.floor(sec % 3600 / 60), s = sec % 60;
    if (d) return d + "d " + h + "h";
    if (h) return h + "h " + String(m).padStart(2, "0") + "m";
    if (m) return m + "m " + String(s).padStart(2, "0") + "s";
    return s + "s";
  }

  function tick() {
    var now = Date.now();
    document.querySelectorAll("[data-until]").forEach(function (el) {
      var t = Number(el.dataset.until);
      if (t) el.textContent = fmt((t - now) / 1000);
    });
    document.querySelectorAll("[data-ago]").forEach(function (el) {
      var t = Number(el.dataset.ago);
      if (t) el.textContent = fmt((now - t) / 1000) + " ago";
    });
  }
  setInterval(tick, 1000);

  var hdr = document.getElementById("hdr");
  function refresh() {
    if (!hdr || document.hidden) return;
    fetch(hdr.dataset.src, { credentials: "same-origin", cache: "no-store" })
      .then(function (r) { return r.ok ? r.text() : null; })
      .then(function (html) { if (html) { hdr.innerHTML = html; tick(); } })
      .catch(function () {});
  }
  setInterval(refresh, 3000);
  document.addEventListener("visibilitychange", refresh);

  // album filters
  var key = "fbdl.filter";
  function applyFilter(f) {
    document.querySelectorAll("table.albums tbody tr").forEach(function (tr) {
      var show = f === "all" ||
        (f === "problem" && tr.dataset.problem === "yes") ||
        (f === tr.dataset.state) ||
        (f === "pending" && tr.dataset.state === "current");
      tr.hidden = !show;
    });
    document.querySelectorAll(".filters button").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.dataset.filter === f));
    });
    try { localStorage.setItem(key, f); } catch (e) {}
  }
  function initFilters() {
    document.querySelectorAll("[data-filter]").forEach(function (el) {
      if (el.dataset.bound) return;
      el.dataset.bound = "1";
      el.addEventListener("click", function (ev) { ev.preventDefault(); applyFilter(el.dataset.filter); });
    });
    if (document.querySelector("table.albums")) {
      var saved = "all";
      try { saved = localStorage.getItem(key) || "all"; } catch (e) {}
      applyFilter(saved);
    }
  }
  initFilters();
  document.addEventListener("fbdl:content", function () { initFilters(); tick(); });
} catch (e) { if (window.console) console.error("fb-dl:", e); } })();

// Copy buttons on command boxes (<pre class="cmd">)
(function () { try {
  "use strict";
  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) {}
    document.body.removeChild(ta);
    return ok;
  }
  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(function () { return true; },
        function () { return fallbackCopy(text); });
    }
    return Promise.resolve(fallbackCopy(text));
  }
  function initCopy() { document.querySelectorAll("pre.cmd").forEach(function (pre) {
    if (pre.parentNode.classList.contains("cmdbox")) return;
    var box = document.createElement("div");
    box.className = "cmdbox";
    pre.parentNode.insertBefore(box, pre);
    box.appendChild(pre);
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "copybtn";
    btn.textContent = "Copy";
    btn.setAttribute("aria-label", "Copy to clipboard");
    btn.addEventListener("click", function () {
      var text = pre.textContent.replace(/\s+$/, "") + (pre.textContent.indexOf("\n") >= 0 ? "\n" : "");
      copy(text).then(function (ok) {
        btn.textContent = ok ? "Copied ✓" : "Select & copy";
        if (!ok) {
          var r = document.createRange(); r.selectNodeContents(pre);
          var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
        }
        setTimeout(function () { btn.textContent = "Copy"; }, 1800);
      });
    });
    box.appendChild(btn);
  }); }
  initCopy();
  document.addEventListener("fbdl:content", initCopy);
} catch (e) { if (window.console) console.error("fb-dl:", e); } })();

// Table header rows stay at the top of the screen while their table scrolls by.
// (CSS sticky cannot: the frame scrolls sideways, which makes it the sticky container.)
(function () { try {
  "use strict";
  var heads = [];
  function collect() {
    heads = Array.prototype.slice.call(document.querySelectorAll(".tablewrap > table > thead"));
  }
  var queued = false;
  function place() {
    queued = false;
    heads.forEach(function (th) {
      var wrap = th.closest(".tablewrap"), r = wrap.getBoundingClientRect(), h = th.offsetHeight;
      var off = Math.max(0, Math.min(-r.top, r.height - h * 2));
      th.style.transform = off > 0 ? "translateY(" + off + "px)" : "";
      th.classList.toggle("pinned", off > 0);
    });
  }
  function soon() { if (!queued) { queued = true; requestAnimationFrame(place); } }
  collect();
  window.addEventListener("scroll", soon, { passive: true });
  window.addEventListener("resize", soon);
  place();
  document.addEventListener("fbdl:content", function () { collect(); place(); });
} catch (e) { if (window.console) console.error("fb-dl:", e); } })();

// Live pages: the content below the status line is fetched again every few
// seconds and swapped in place. Skipped while the tab is hidden, while you
// select text or type, and on pages with forms to fill (they are not live).
(function () { try {
  "use strict";
  var main = document.querySelector("main[data-live]");
  if (!main || !window.DOMParser) return;
  var every = Math.max(3, Number(main.dataset.live) || 10) * 1000;
  var busy = false;
  function userBusy() {
    var sel = window.getSelection && window.getSelection();
    if (sel && String(sel).length) return true;
    var a = document.activeElement;
    if (a && main.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)) return true;
    // something typed or ticked but not sent yet
    return Array.prototype.some.call(main.querySelectorAll("input, textarea"), function (el) {
      return el.type === "checkbox" || el.type === "radio" ? el.checked !== el.defaultChecked
        : el.type !== "hidden" && el.type !== "file" ? el.value !== el.defaultValue : false;
    });
  }
  function swap() {
    if (busy || document.hidden || userBusy()) return;
    busy = true;
    fetch(location.href, { credentials: "same-origin", cache: "no-store", headers: { "X-Live": "1" } })
      .then(function (r) { return r.ok ? r.text() : null; })
      .then(function (html) {
        if (!html || userBusy()) return;
        var doc = new DOMParser().parseFromString(html, "text/html");
        var fresh = doc.querySelector("main"), nav = doc.querySelector("nav.top");
        if (!fresh) return;
        // keep what the reader opened
        var open = Array.prototype.map.call(main.querySelectorAll("details"), function (d) { return d.open; });
        main.innerHTML = fresh.innerHTML;
        main.querySelectorAll("details").forEach(function (d, i) { if (i < open.length) d.open = open[i]; });
        var oldNav = document.querySelector("nav.top");
        if (nav && oldNav) oldNav.innerHTML = nav.innerHTML;
        document.dispatchEvent(new CustomEvent("fbdl:content"));
      })
      .catch(function () {})
      .then(function () { busy = false; });
  }
  setInterval(swap, every);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) swap(); });
} catch (e) { if (window.console) console.error("fb-dl:", e); } })();
