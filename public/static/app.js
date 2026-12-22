// Form submits: ask first if marked data-confirm, and send only once (kept out of HTML for the CSP).
document.addEventListener("submit", function (e) {
  var msg = e.target.getAttribute("data-confirm");
  if (msg && !window.confirm(msg)) return e.preventDefault();
  // A second tap on Save while the first is still sending would add the order twice.
  // The lock expires by itself, so a failed send can be retried.
  if (e.target.method !== "post") return;
  if (Date.now() - (e.target.sentAt || 0) < 10000) return e.preventDefault();
  e.target.sentAt = Date.now();
});

// Phone fields: keep digits only and space them as 0917 434 9999 while typing or pasting (+63 becomes 0).
// Convenience only; the server checks it again.
document.addEventListener("input", function (e) {
  var f = e.target;
  if (f.type !== "tel") return;
  var before = f.value.slice(0, f.selectionStart).replace(/[^0-9]/g, "").length;
  var n = f.value.replace(/[^0-9]/g, "");
  if (n.startsWith("63")) { n = "0" + n.slice(2); before = Math.max(before - 1, 0); }
  n = n.slice(0, 11);
  var shown = [n.slice(0, 4), n.slice(4, 7), n.slice(7)].filter(Boolean).join(" ");
  if (shown === f.value) return;
  f.value = shown;
  // Put the cursor back after the same digit as before.
  var pos = 0;
  while (before > 0 && pos < shown.length) if (shown[pos++] !== " ") before--;
  f.setSelectionRange(pos, pos);
});

// Money fields: number boxes also accept e, + and - (1e5 = 100,000), so refuse those keys.
document.addEventListener("beforeinput", function (e) {
  if (e.target.type === "number" && e.data && /[^0-9.,]/.test(e.data)) e.preventDefault();
});

document.documentElement.classList.add("js");

// Order form: product rows, prices filled in from the product, and the running total.
// The server works the total out again; this one is only for the person typing.
function setUpOrderForm(form) {
  if (!form) return;
  var rows = form.querySelector("#lines"), sums = form.querySelector(".sums");
  var cents = function (v) { return Math.round((parseFloat(v) || 0) * 100); };
  var peso = function (c) {
    return (c < 0 ? "-" : "") + "₱" + (Math.abs(c) / 100).toLocaleString("en-US", { minimumFractionDigits: 2 });
  };
  function update() {
    var price = 0, chosen = false;
    rows.querySelectorAll(".line").forEach(function (r) {
      if (!r.querySelector("select").value) return;
      chosen = true;
      price += cents(r.querySelector('[name="price"]').value) * (parseInt(r.querySelector('[name="qty"]').value, 10) || 0);
    });
    if (!chosen) price = cents(sums.dataset.oldPrice);
    form.querySelector("#sum-price").textContent = peso(price);
    form.querySelector("#sum-total").textContent =
      peso(price + cents(form.elements.delivery_fee.value) - cents(form.elements.down_payment.value));
  }
  form.addEventListener("change", function (e) {
    if (e.target.name !== "product_id") return;
    e.target.closest(".line").querySelector('[name="price"]').value = e.target.selectedOptions[0].dataset.price || "";
    update();
  });
  form.addEventListener("input", update);
  form.addEventListener("click", function (e) {
    if (e.target.closest("[data-add-line]")) {
      rows.appendChild(form.querySelector("#line-template").content.cloneNode(true));
      rows.lastElementChild.querySelector("select").focus();
    } else if (e.target.closest("[data-remove-line]")) {
      e.target.closest(".line").remove();
      form.querySelector("[data-add-line]").focus();
    } else return;
    update();
  });
  update();
}
setUpOrderForm(document.querySelector("form.order"));

// Orders list: a click anywhere on an order opens it in a modal (admin: to edit, viewer: to read).
// The modal shows the order's normal page, so without JavaScript the link simply goes there.
(function () {
  var modal = document.getElementById("order-modal");
  if (!modal || !modal.showModal) return;       // old browsers: the link opens the page itself
  var body = modal.querySelector(".modal-body"), list = document.querySelector(".listbox");
  // After a save the list comes back where it was, not at the top.
  list.scrollTop = sessionStorage.getItem("listTop") || 0;
  sessionStorage.removeItem("listTop");
  function refresh() {
    sessionStorage.setItem("listTop", list.scrollTop);
    location.reload();
  }
  var opened = 0;       // counts openings, so a slow answer never replaces an order opened after it
  function message(text) {
    var p = document.createElement("p");
    p.className = "flash";
    p.setAttribute("role", "alert");
    p.textContent = text;
    return p;
  }
  // Puts the messages and card of an order page in the modal. False if there is no card (an error page).
  function show(html, url) {
    var page = new DOMParser().parseFromString(html, "text/html");
    if (!page.querySelector("main > .card")) return false;
    body.replaceChildren.apply(body, page.querySelectorAll("main > .flash, main > .card"));
    // A form without an action would post to the list page instead of the order's own page.
    body.querySelectorAll("form:not([action])").forEach(function (f) { f.setAttribute("action", url); });
    setUpOrderForm(body.querySelector("form.order"));
    modal.scrollTop = 0;
    return true;
  }
  function open(url) {
    var mine = ++opened;
    function answer(html) {
      if (mine === opened && !show(html, url))
        body.replaceChildren(message("This order could not be opened. It may have been deleted."));
    }
    body.replaceChildren(message("Loading…"));
    modal.removeAttribute("aria-busy");
    modal.showModal();
    // A redirect means the login has ended: reloading the list goes there.
    fetch(url, { redirect: "manual" }).then(function (r) {
      return r.type === "opaqueredirect" ? refresh() : r.text().then(answer);
    }).catch(function () {
      if (mine === opened) body.replaceChildren(message("No connection. Close this and try again."));
    });
  }
  document.addEventListener("click", function (e) {
    if (e.target.closest("#order-modal [data-close]")) { e.preventDefault(); return modal.close(); }
    var row = e.target.closest("[data-order]");
    // Leave new-tab clicks and text selection alone.
    if (!row || e.ctrlKey || e.metaKey || e.shiftKey || String(window.getSelection())) return;
    e.preventDefault();
    open(row.querySelector("a").href);
  });
  // Save, Delete and "Mark as" inside the modal: success refreshes the list, mistakes are shown in the modal.
  document.addEventListener("submit", function (e) {
    var form = e.target, mine = opened;
    if (e.defaultPrevented || !modal.contains(form)) return;
    e.preventDefault();
    function failed(text) {
      form.sentAt = 0;               // allow another try at once
      body.querySelectorAll(".flash").forEach(function (m) { m.remove(); });
      body.prepend(message(text));
      modal.scrollTop = 0;
    }
    function answer(fill) {
      if (mine !== opened) return;
      modal.removeAttribute("aria-busy");
      if (!modal.open) modal.showModal();      // closed while saving: a failed save must still be seen
      fill();
    }
    modal.setAttribute("aria-busy", "true");
    fetch(form.action, { method: "POST", body: new URLSearchParams(new FormData(form, e.submitter)), redirect: "manual" })
      .then(function (r) {
        if (r.type === "opaqueredirect") {
          // Not while another order is being edited: that would throw away what was typed.
          if (mine === opened || !modal.open) refresh();
          return;
        }
        return r.text().then(function (html) {
          answer(function () {
            if (!show(html, form.action))
              failed(r.status === 404 ? "Not saved: this order no longer exists." : "Not saved: something went wrong. Try again.");
          });
        });
      }).catch(function () {
        answer(function () { failed("Not saved: no connection. Try again."); });
      });
  });
})();
