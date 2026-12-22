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

// Order form: product rows, prices filled in from the product, and the running total.
// The server works the total out again; this one is only for the person typing.
(function () {
  document.documentElement.classList.add("js");
  var form = document.querySelector("form.order");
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
})();
