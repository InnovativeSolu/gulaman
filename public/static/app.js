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

// Phone fields: drop anything that can't be in a phone number as it is typed or pasted.
// Convenience only; the server checks it again.
document.addEventListener("input", function (e) {
  var f = e.target, bad = /[^0-9+() -]/g;
  if (f.type !== "tel" || f.value.search(bad) < 0) return;
  var cursor = f.value.slice(0, f.selectionStart).replace(bad, "").length;
  f.value = f.value.replace(bad, "");
  f.setSelectionRange(cursor, cursor);
});

// Money fields: number boxes also accept e, + and - (1e5 = 100,000), so refuse those keys.
document.addEventListener("beforeinput", function (e) {
  if (e.target.type === "number" && e.data && /[^0-9.,]/.test(e.data)) e.preventDefault();
});
