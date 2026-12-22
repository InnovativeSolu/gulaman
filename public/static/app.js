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
