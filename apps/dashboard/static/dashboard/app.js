/* Tiny helpers for the shop panel. No dependencies. */
(function () {
  "use strict";

  // 1) "Are you sure?" on risky buttons (forms with data-confirm="...")
  document.addEventListener("submit", function (e) {
    var form = e.target;
    var msg = form.getAttribute && form.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) { e.preventDefault(); return; }
    // 2) stop double-clicks: disable the submit button after the first press
    var btn = form.querySelector && form.querySelector("[data-once]");
    if (btn) { setTimeout(function () { btn.setAttribute("disabled", "disabled"); btn.textContent = "Please wait…"; }, 0); }
  });

  // 3) live red badges + a friendly "new order" toast while the page is open
  var script = document.currentScript || document.querySelector("script[data-counts-url]");
  var url = script && script.getAttribute("data-counts-url");
  if (!url) return;
  var toast = document.getElementById("toast");
  var last = null;

  function setBadge(selector, n) {
    document.querySelectorAll(selector).forEach(function (a) {
      var b = a.querySelector(".badge");
      if (n > 0) {
        if (!b) { b = document.createElement("b"); b.className = "badge"; a.appendChild(b); }
        b.textContent = n;
      } else if (b) { b.remove(); }
    });
  }

  function poll() {
    if (document.hidden) return;
    fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (c) {
        if (!c) return;
        // only the menu items carry data-badge, so buttons and cards elsewhere never grow a badge
        setBadge('[data-badge="orders"]', c.new_orders);
        setBadge('[data-badge="messages"]', c.new_messages);
        setBadge('[data-badge="reviews"]', c.pending_reviews);
        document.title = document.title.replace(/^\(\d+\)\s*/, "");
        if (c.new_orders > 0) document.title = "(" + c.new_orders + ") " + document.title;
        if (last !== null && c.new_orders > last && toast) {
          toast.innerHTML = "🔔 New order received! <a href=\"" + url.replace("counts/", "orders/") + "?tab=new\">Open</a>";
          toast.hidden = false;
          setTimeout(function () { toast.hidden = true; }, 12000);
        }
        last = c.new_orders;
      }).catch(function () { /* offline: try again next time */ });
  }
  poll();
  setInterval(poll, 30000);
  document.addEventListener("visibilitychange", poll);

  // 4) order page waiting for an M-Pesa payment: reload every few seconds until it arrives
  var main = document.getElementById("main");
  var secs = main && parseInt(main.getAttribute("data-autorefresh"), 10);
  if (secs) setTimeout(function () { window.location.reload(); }, secs * 1000);
})();
