// Form submits: ask first if marked data-confirm, and send only once (kept out of HTML for the CSP).
document.addEventListener("submit", function (e) {
  if (e.target.sending) return e.preventDefault();
  var form = e.target, d = form.dataset;
  if (d.confirm && !sure(e, d.confirm, d.more, d.yes)) return;
  form.said = [];                          // asked and answered: the next time it asks again
  if (sentByScript(e.target)) return;      // send() below keeps the lock until there is an answer
  // A second tap while the first is still sending would do it twice.
  // The lock expires by itself, so a failed send can be retried.
  if (e.target.method !== "post") return;
  if (Date.now() - (e.target.sentAt || 0) < 10000) return e.preventDefault();
  e.target.sentAt = Date.now();
});

// A question in the app's own look. then(true) = yes, then(false) = Cancel or Escape.
var ownBox = !!window.HTMLDialogElement && !!HTMLFormElement.prototype.requestSubmit;
function ask(question, more, yes, then, no) {
  if (!ownBox) return then(window.confirm(question + " " + (more || "")));      // old browsers: their own box
  var box = document.getElementById("ask");
  if (box && box.open) return;
  if (box) box.remove();
  box = document.createElement("dialog");
  box.id = "ask";
  box.setAttribute("role", "alertdialog");
  box.setAttribute("aria-labelledby", "ask-title");
  box.setAttribute("aria-describedby", "ask-more");
  function add(tag, text, to) {
    var e = document.createElement(tag);
    e.textContent = text;
    to.append(e);
    return e;
  }
  add("h2", question, box).id = "ask-title";
  add("p", more || "", box).id = "ask-more";
  var row = add("div", "", box), go = add("button", yes, row), stay = add("button", no || "Cancel", row);
  row.className = "actions";
  go.type = stay.type = "button";
  stay.className = "btn";
  stay.autofocus = true;
  // The second tap of a double tap must not land on "yes".
  go.disabled = true;
  setTimeout(function () { go.disabled = false; }, 400);
  go.addEventListener("click", function () { box.close("yes"); });
  stay.addEventListener("click", function () { box.close(); });
  box.addEventListener("close", function () { then(box.returnValue === "yes"); });
  document.body.append(box);
  box.showModal();
}
// For a submit: true if the question was already answered with yes. Otherwise stops it, asks, and on yes sends it again.
function sure(e, question, more, yes) {
  var form = e.target, button = e.submitter;
  form.said = form.said || [];
  if (form.said.includes(question)) return true;
  if (!ownBox && window.confirm(question + " " + (more || ""))) return true;
  e.preventDefault();
  e.stopImmediatePropagation();
  if (ownBox) ask(question, more, yes, function (ok) {
    if (ok) form.said.push(question); else form.said = [];
    if (ok && form.isConnected) form.requestSubmit(button);
  });
  return false;
}

// The order form and everything in the order modal are sent by script, so nothing typed is lost when it fails.
function sentByScript(form) {
  return !!form.closest("#order-modal") || (form.matches("form.order") && !!window.fetch);
}
// Sends a form and shows "Saving…" until there is an answer. Then calls one of:
// done(address) = it worked, page(html, status) = the page to show instead, failed(text) = nothing to show.
function send(form, button, done, page, failed) {
  var stop = new AbortController(), timer = setTimeout(function () { stop.abort(); }, 30000);
  var data = new URLSearchParams(new FormData(form, button));      // before the button changes
  var label = button && button.textContent;
  form.sending = true;
  if (button) button.textContent = "Saving…";
  function finish(call) {
    clearTimeout(timer);
    form.sending = false;
    if (button) button.textContent = label;
    call();
  }
  fetch(form.action, { method: "POST", body: data, headers: { "X-Form": "1" }, signal: stop.signal }).then(function (r) {
    var to = r.headers.get("X-Location");
    if (to && new URL(to, location).pathname === "/login")
      return finish(function () { failed("your login has ended.", true); });
    if (to) return finish(function () { done(to); });
    return r.text().then(function (html) { finish(function () { page(html, r.status); }); });
  }).catch(function () {
    finish(function () { failed("no connection. Try again."); });
  });
}
function message(text, login, kind) {
  var p = document.createElement("p");
  p.className = "flash " + (kind || "bad");
  p.setAttribute("role", "alert");
  p.textContent = text;
  if (login) {
    var a = document.createElement("a");
    a.href = "/login"; a.target = "_blank"; a.textContent = "Log in again in a new tab";
    p.append(" ", a, ", then come back here and save.");
  }
  return p;
}
function problem(status) {
  return status === 404 ? "this order no longer exists." : "something went wrong. Try again.";
}

// What worked is said on the screen itself, also when the page is scrolled down, and goes away after 3 seconds.
// It stays while someone points at it, and while the page is in the background. Red ones stay in the page, except about logging in.
(function () {
  var top = 16;
  document.querySelectorAll("main > .flash:not(.bad), main > .flash.brief").forEach(function (said) {
    var x = document.createElement("button");
    x.type = "button"; x.setAttribute("aria-label", "Close message");
    x.addEventListener("click", function () { said.remove(); });
    said.append(x);
    said.classList.add("toast");
    said.style.top = top + "px";
    top += said.offsetHeight + 8;
    (function wait(ms) {
      setTimeout(function () {
        if (document.hidden) document.addEventListener("visibilitychange", function () { wait(3000); }, { once: true });
        else if (said.matches(":hover, :focus-within")) wait(1000);
        else said.remove();
      }, ms);
    })(3000);
  });
})();

// A tap on a number box holding just 0 selects the 0, so typing 50 gives 50 and not 050. (Tab selects by itself.)
document.addEventListener("click", function (e) {
  var box = e.target;
  if (box.type === "number" && !box.readOnly && box.value !== "" && Number(box.value) === 0) box.select();
});

// Turning the mouse wheel over a number box must scroll the page, not change the number.
document.addEventListener("wheel", function (e) {
  if (e.target.type === "number" && e.target === document.activeElement) e.target.blur();
}, { passive: true });

// What a form holds, to notice changes that are not saved yet.
function contents(form) { return new URLSearchParams(new FormData(form)).toString(); }

// Products page: saving one of its two forms reloads the page, so ask before losing changes in the other.
(function () {
  var add = document.querySelector("form.product"), list = document.querySelector("form.products");
  if (!add) return;
  function watch(form, other, question, more, yes) {
    var before = contents(other);
    form.addEventListener("submit", function (e) {
      var changed = "unsaved" in other.dataset || contents(other) !== before;
      if (changed) sure(e, question, more, yes);
    });
  }
  document.querySelectorAll("form.other").forEach(function (form) {                // Delete and Restore
    if (list) watch(form, list, "Go on without saving?", "Your product changes on this page are not saved yet. They will be lost.", "Lose changes");
    watch(form, add, "Go on without adding it?", "The new product above is not added yet. What you typed will be lost.", "Lose it");
  });
  if (!list) return;
  watch(add, list, "Add the new product without saving the rest?", "Your product changes below are not saved yet. They will be lost.", "Add and lose changes");
  list.addEventListener("submit", function (e) {
    var names = Array.from(list.querySelectorAll('[name="past"]:checked'), function (tick) { return tick.closest(".item").getAttribute("aria-label"); });
    if (names.length) sure(e, "Change the cost in orders already made?", "Every order with " + names.join(", ") + " gets the cost on this page, also if it had another one. The net of past months changes, and you can't undo this.", "Change them");
  });
  watch(list, add, "Save without adding the new product?", "The new product above is not added yet. What you typed will be lost.", "Save and lose it");
})();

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

// A locked price can't be selected: not with the keyboard, the mouse or a tap, also not on its label.
// It is not "disabled", because then the browser would not send it.
function lockPrice(box, on) {
  box.readOnly = on;
  box.tabIndex = on ? -1 : 0;
}
["mousedown", "click"].forEach(function (type) {
  document.addEventListener(type, function (e) {
    var label = e.target.closest("label"), box = label && label.control;
    if (box && box.name === "price" && box.readOnly) e.preventDefault();
  });
});

// What is wrong with a box is said under it, in the app's own look instead of the browser's pop-up.
// Said when leaving the box, or on saving. Convenience only; the server checks everything again.
var EMPTY = {
  customer_name: "Type the customer's name.", contact: "Type the contact number.", order_date: "Choose a date.",
  product_id: "Choose a product.", qty: "Type how many.", price: "Type a price, or tick Free.", cost: "Type the cost, or 0 if it costs nothing.",
  delivery_fee: "Type the delivery fee, or 0 if it's free.", down_payment: "Type the down payment, or 0 if there is none yet.",
  name: "Type the product's name.", username: "Type the username.", password: "Type the password.", cancel_reason: "Type the reason."
};
function wrong(f) {
  var v = f.validity, date = f.type === "date";
  if (!v || v.valid) return "";
  if (v.badInput) return date ? "This date is not complete or doesn't exist." : f.type === "time" ? "This time is not complete." : "Type a number, like 150 or 99.50.";
  if (v.valueMissing) return f.name === "price" && f.closest(".product") ? "Type the price." : EMPTY[f.name] || "Fill this in.";
  if (v.tooShort) return "Too short: at least " + f.minLength + " characters.";
  if (v.patternMismatch) return f.type === "tel" ? "Type all 11 digits, like 0917 434 9999." : f.title + ".";
  if (v.rangeUnderflow) return date ? "Too long ago. Check the year." : "At least " + f.min + ".";
  if (v.rangeOverflow) return date ? "Too far ahead. Check the year." : "At most " + Number(f.max).toLocaleString("en-US") + ".";
  if (v.stepMismatch) return f.name === "qty" ? "Whole numbers only." : "At most 2 decimals, like 99.50.";
  return f.validationMessage;                          // set by rules() below
}
// What HTML can't say by itself.
function rules(form) {
  form.querySelectorAll("input, textarea").forEach(function (f) {
    var t = f.value, says = "";
    if (f.name === "customer_name" || (f.name === "name" && f.closest(".product")))
      says = t && !t.trim() ? EMPTY[f.name] : t && !/\p{L}/u.test(t) ? "Use at least one letter." : "";
    else if (f.name === "cancel_reason") says = t && !t.trim() ? EMPTY.cancel_reason : "";
    else if (f.name === "price" && f.closest(".product"))       // one that was free already may stay so
      says = t && !Number(t) && !("wasFree" in f.dataset) ? "More than 0. To give it away, tick Free in the order." : "";
    else if (f.name === "price") says = t && !Number(t) && !f.readOnly ? "Tick Free if it costs nothing." : "";
    else if (f.name === "password" && f.minLength > 0)          // a new password, not the login
      says = t !== t.trim() ? "It can't start or end with a space." :
        t && (/^[0-9]+$/.test(t) || new Set(t).size < 4) ? "Too easy to guess. Mix letters and numbers." : "";
    else return;
    f.setCustomValidity(says);
  });
}
var errors = 0;
function complain(f) {
  var text = wrong(f), spot = f.closest(".secret") || f, says = spot.nextElementSibling;
  if (!says || !says.matches(".error")) says = null;
  if (!text) {
    if (says) says.remove();
    f.removeAttribute("aria-invalid");
    f.removeAttribute("aria-describedby");
    return;
  }
  if (!says) {
    says = document.createElement("span");
    says.className = "error";
    says.id = "error" + (++errors);
    says.setAttribute("aria-hidden", "true");          // read as the box's description, not as part of its name
    spot.after(says);
  }
  if (says.textContent !== text) says.textContent = text;
  f.setAttribute("aria-invalid", "true");
  f.setAttribute("aria-describedby", says.id);
}
function recheck(form) {
  rules(form);
  form.querySelectorAll("[aria-invalid]").forEach(complain);
}
["input", "change"].forEach(function (type) {
  document.addEventListener(type, function (e) { if (e.target.form) recheck(e.target.form); });
});
var pressing = false, firstWrong = null;
document.addEventListener("pointerdown", function () { pressing = true; }, true);
["pointerup", "pointercancel"].forEach(function (type) {
  document.addEventListener(type, function () { pressing = false; }, true);
});
document.addEventListener("focusout", function (e) {
  var f = e.target;
  if (!f.form || f.form.method !== "post" || !f.validity) return;
  function say() {
    // An empty box is only a mistake once you save.
    if (f.isConnected && (f.value || f.validity.badInput)) complain(f);
  }
  // The message moves what is below it. Not while a button is being pressed, or the tap would miss it.
  if (pressing) document.addEventListener("pointerup", function () { setTimeout(say, 50); }, { once: true });
  else say();
});
document.addEventListener("invalid", function (e) {     // on saving, for each wrong box from the top
  e.preventDefault();                                  // no pop-up from the browser
  complain(e.target);
  if (firstWrong) return;
  firstWrong = e.target;
  firstWrong.focus();
  setTimeout(function () { firstWrong = null; });
}, true);

// Login: the eye shows the password while typing. Hidden again on sending.
(function () {
  var eye = document.querySelector(".eye");
  if (!eye) return;
  var box = eye.parentNode.querySelector("input");
  function show(on) {
    box.type = on ? "text" : "password";
    eye.setAttribute("aria-pressed", on);
  }
  eye.addEventListener("click", function () { show(box.type === "password"); });
  box.form.addEventListener("submit", function () { show(false); });
})();

document.documentElement.classList.add("js");

// Order form: product rows, prices filled in from the product, and the running total.
// The server works the total out again; this one is only for the person typing.
function setUpOrderForm(form) {
  if (!form) return;
  var rows = form.querySelector("#lines"), sums = form.querySelector(".sums"), said = form.querySelector("#merged");
  var keyed = null;                            // the product box being used with the keyboard
  var editing = !!form.elements.status;        // then the prices are fixed
  var cents = function (v) { return Math.round((parseFloat(v) || 0) * 100); };
  var peso = function (c) {
    return (c < 0 ? "-" : "") + "₱" + (Math.abs(c) / 100).toLocaleString("en-US", { minimumFractionDigits: 2 });
  };
  // Free = price 0. The price box is locked while it is ticked.
  function priceOf(row) { return row.querySelector('[name="price"]'); }
  function freeOf(row) { return row.querySelector("[data-free]"); }
  function listPrice(row) { return row.querySelector("select").selectedOptions[0].dataset.price || ""; }
  function lock(row) {
    var free = freeOf(row);
    free.disabled = editing && !!listPrice(row) && !Number(listPrice(row));     // it has no other price to go back to
    lockPrice(priceOf(row), editing || free.checked);
    row.querySelector('[name="gift"]').value = free.checked ? "1" : "";
  }
  function readFree() {                        // from the prices the page came with
    rows.querySelectorAll(".line").forEach(function (row) {
      freeOf(row).checked = !!priceOf(row).value && !Number(priceOf(row).value);
      lock(row);
    });
  }
  function tickFree(row) {
    var box = priceOf(row);
    if (freeOf(row).checked) { row.before = box.value; box.value = "0.00"; }
    else box.value = [row.before, listPrice(row)].find(Number) || "";
    lock(row);
    if (!freeOf(row).checked && !box.value && !box.readOnly) box.focus();
  }
  function quantity(row) { return parseInt(row.querySelector('[name="qty"]').value, 10) || 0; }
  function update() {
    var price = 0, fee = cents(form.elements.delivery_fee.value), down = cents(form.elements.down_payment.value);
    sums.querySelectorAll(".product-sum").forEach(function (e) { e.remove(); });
    function line(name, each, amount, free) {
      var dt = document.createElement("dt"), dd = document.createElement("dd"), small = document.createElement("span");
      dt.className = dd.className = "product-sum";
      small.className = "muted";
      small.textContent = each;
      dt.append(name + " ", small);
      dd.textContent = free ? "FREE" : peso(amount);
      sums.insertBefore(dt, form.querySelector("#fee-line"));
      sums.insertBefore(dd, form.querySelector("#fee-line"));
      price += amount;
    }
    rows.querySelectorAll(".line").forEach(function (r) {
      var product = r.querySelector("select"), box = r.querySelector('[name="price"]'), each = cents(box.value);
      if (product.value)
        line(quantity(r).toLocaleString("en-US") + " × " + product.selectedOptions[0].text, each ? "at " + peso(each) : "", each * quantity(r), !!box.value && !each);
    });
    if (!sums.querySelector(".product-sum") && sums.dataset.oldItems) line(sums.dataset.oldItems, "", cents(sums.dataset.oldPrice));
    form.querySelector("#sum-fee").textContent = fee ? peso(fee) : "FREE";
    form.querySelector("#sum-down").textContent = (down ? "− " : "") + peso(down);
    form.querySelector("#sum-total").textContent = peso(price + fee - down);
    var some = sums.querySelector(".product-sum"), most = price + fee;
    form.elements.down_payment.setCustomValidity(some && down > most ?
      "More than the price + delivery fee (" + peso(most) + ")." : "");
    recheck(form);
  }
  // A product that is already in the order: add to the quantity there instead of keeping two rows.
  // Paid and free are kept apart. Only for a product just chosen: ticking Free must never take a row away.
  function merge(row) {
    var product = row.querySelector("select");
    var same = Array.prototype.find.call(rows.querySelectorAll(".line"), function (r) {
      return r !== row && r.querySelector("select").value === product.value && freeOf(r).checked === freeOf(row).checked;
    });
    var chosen = row.chosen;
    row.chosen = false;
    if (!chosen || !product.value || !same || !row.isConnected || row.merged) return;
    row.merged = true;                         // moving the focus below comes back here
    var box = same.querySelector('[name="qty"]');
    box.value = quantity(same) + quantity(row);
    said.textContent = product.selectedOptions[0].text + " was already in the order. Its quantity is now " + box.value + "." +
      (freeOf(row).checked ? "" : " To give one away as well, tick Free on a new row before choosing the product.");
    if (keyed && row.contains(document.activeElement)) box.focus();
    row.remove();
    update();
  }
  form.addEventListener("pointerdown", function () { keyed = null; });
  form.addEventListener("keydown", function (e) { keyed = e.target; });
  // Arrow keys pass over every product on the way, so with the keyboard only look when leaving the box.
  form.addEventListener("focusout", function (e) {
    var row = e.target.name === "product_id" && e.target.closest(".line");
    if (row) setTimeout(function () { merge(row); });
  });
  form.addEventListener("change", function (e) {
    var row = e.target.closest(".line");
    if (!row) return;
    if (e.target.matches("[data-free]")) {
      row.gift = e.target.checked;             // ticked by hand: stays so when another product is chosen
      row.chosen = false;
      tickFree(row);
    } else if (e.target.name === "product_id") {
      var price = listPrice(row);
      row.chosen = true;
      row.before = "";
      freeOf(row).checked = !!row.gift || (!!price && !Number(price));
      priceOf(row).value = freeOf(row).checked ? "0.00" : price;
      lock(row);
    } else return;
    said.textContent = "";
    update();
    if (keyed !== e.target) merge(row);
  });
  // Delivered is final, so ask before saving it. Cancelled needs a reason; its box is only there for that status.
  function askIfFinal() {
    var status = form.elements.status, reason = form.elements.cancel_reason;
    if (!status) return;                       // a new order
    reason.required = status.value === "cancelled";
    reason.disabled = reason.closest("label").hidden = !reason.required;
    if (status.value !== "delivered") { delete form.dataset.confirm; return; }
    form.dataset.confirm = "Save this order as delivered?";
    form.dataset.more = "It can't be edited or cancelled after that.";
    form.dataset.yes = "Save as delivered";
  }
  form.addEventListener("change", askIfFinal);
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
  form.readAgain = function () { readFree(); askIfFinal(); update(); };
  form.readAgain();
}
setUpOrderForm(document.querySelector("form.order"));
window.addEventListener("pageshow", function () {        // Back: the browser puts back what was typed
  var form = document.querySelector("form.order");
  if (form && form.readAgain) form.readAgain();
});

// The order form on its own page (new order, or a browser without modals).
document.addEventListener("submit", function (e) {
  var form = e.target, main = form.closest("main");
  if (e.defaultPrevented || !form.matches("form.order") || form.closest("#order-modal")) return;
  e.preventDefault();
  function failed(text, login) {
    main.querySelectorAll(".flash").forEach(function (m) { m.remove(); });
    main.prepend(message("Not saved: " + text, login));
    window.scrollTo(0, 0);
  }
  send(form, e.submitter, function (to) { location.assign(to); }, function (html, status) {
    var page = new DOMParser().parseFromString(html, "text/html");
    if (!page.querySelector("form.order")) return failed(problem(status));
    main.replaceChildren.apply(main, page.querySelector("main").childNodes);
    setUpOrderForm(main.querySelector("form.order"));
    window.scrollTo(0, 0);
  }, failed);
});

// Analytics plots: pointing at a bar, tapping it, or sliding along with a finger says what it stands for.
document.querySelectorAll(".plot").forEach(function (plot) {
  var svg = plot.querySelector(".bars"), says = plot.querySelector(".says"), groups = svg.querySelectorAll("g");
  function pick(e) {
    var box = svg.getBoundingClientRect(), i = Math.floor((e.clientX - box.left) / box.width * groups.length);
    var now = groups[Math.min(Math.max(i, 0), groups.length - 1)];
    groups.forEach(function (g) { g.classList.toggle("on", g === now); });
    says.textContent = now.dataset.says;
    says.classList.add("on");
  }
  svg.addEventListener("pointerdown", pick);
  svg.addEventListener("pointermove", pick);
  svg.addEventListener("pointerleave", function (e) {
    if (e.pointerType !== "mouse") return;             // after a tap the amount stays
    groups.forEach(function (g) { g.classList.remove("on"); });
    says.textContent = says.dataset.hint;
    says.classList.remove("on");
  });
});

// Analytics: one year of months at a time.
(function () {
  var years = Array.from(document.querySelectorAll(".year"));
  function show(now) { years.forEach(function (y) { y.hidden = y !== now; }); }
  if (years.length) show(document.querySelector(".year[data-now]"));
  years.forEach(function (year, i) {
    year.addEventListener("click", function (e) {
      var by = e.target.dataset.by, now = years[i + +by];
      if (!by || !now) return;
      show(now);
      var same = now.querySelector('[data-by="' + by + '"]');
      (same.disabled ? now.querySelector("a") : same).focus();      // the button that was pressed is hidden now
    });
  });
})();

// Orders and Analytics: one calendar for the first and last day, in place of the two date boxes (which are still sent).
(function () {
  var box = document.querySelector(".range"), panel = document.querySelector(".filterbox");
  if (!box) return;
  var from = box.querySelector('[name="from"]'), to = box.querySelector('[name="to"]');
  var names = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"];
  var start = (from.value || to.value || box.dataset.today).split("-");
  var year = +start[0], month = +start[1] - 1, first = "";     // first = the first day tapped, waiting for the last
  function el(tag, text, cls) {
    var e = document.createElement(tag);
    if (tag === "button") e.type = "button";
    if (cls) e.className = cls;
    e.textContent = text;
    return e;
  }
  function two(n) { return (n < 10 ? "0" : "") + n; }
  function mdy(iso) { var p = iso.split("-"); return p[1] + "/" + p[2] + "/" + p[0]; }
  var head = el("div", "", "rangehead"), days = el("div", "", "days"), foot = el("div", "", "rangetext");
  var back = el("button", "←"), title = el("span", ""), next = el("button", "→");
  var text = el("span", ""), any = el("button", "Any day");
  back.setAttribute("aria-label", "Previous month");
  next.setAttribute("aria-label", "Next month");
  title.setAttribute("aria-live", "polite");
  text.setAttribute("role", "status");
  days.setAttribute("role", "group");
  days.setAttribute("aria-label", "First and last day");
  head.append(back, title, next);
  foot.append(text, any);
  box.append(head, days, foot);
  function paint() {
    var a = from.value, b = to.value;
    days.querySelectorAll("button").forEach(function (d) {
      var iso = d.dataset.day, picked = iso === a || iso === b;
      d.classList.toggle("picked", picked);
      d.classList.toggle("between", !picked && !!a && !!b && iso > a && iso < b);
      d.setAttribute("aria-pressed", picked);
    });
    text.textContent = first ? mdy(first) + ". Tap another day for a range." :
      !a && !b ? "Tap a day, or a first and last day." :
      a === b ? mdy(a) : a && b ? mdy(a) + " – " + mdy(b) : a ? "From " + mdy(a) : "Until " + mdy(b);
    any.hidden = (!a && !b) || "needed" in box.dataset;     // Analytics always has dates
  }
  function draw() {
    title.textContent = names[month] + " " + year;
    days.replaceChildren();
    ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].forEach(function (d) { days.append(el("span", d)); });
    var blanks = new Date(year, month, 1).getDay(), last = new Date(year, month + 1, 0).getDate();
    for (var n = 1; n <= last; n++) {
      var iso = year + "-" + two(month + 1) + "-" + two(n), d = el("button", n, iso === box.dataset.today ? "today" : "");
      d.dataset.day = iso;
      d.setAttribute("aria-label", names[month] + " " + n + ", " + year);
      if (n === 1 && blanks) d.classList.add("after" + blanks);
      days.append(d);
    }
    paint();
  }
  function move(by) {
    var m = new Date(year, month + by, 1);
    year = m.getFullYear(); month = m.getMonth();
    draw();
  }
  back.addEventListener("click", function () { move(-1); });
  next.addEventListener("click", function () { move(1); });
  any.addEventListener("click", function () { 
    from.value = to.value = first = "";
    paint();
    days.querySelector("button").focus();      // this button is now hidden
  });
  days.addEventListener("click", function (e) {
    var day = e.target.dataset.day;
    if (!day) return;
    if (first) {                               // the second tap, in either order
      from.value = day < first ? day : first;
      to.value = day < first ? first : day;
      first = "";
    } else from.value = to.value = first = day;
    paint();
  });
  draw();
  // The products dropdown: its text says what is ticked. Escape closes it before the whole box.
  var pick = panel.querySelector(".pickbox");
  if (pick) {
    pick.addEventListener("change", function () {
      pick.querySelector("summary span").textContent = Array.from(pick.querySelectorAll("input:checked"), function (i) {
        return i.dataset.name;
      }).join(", ") || "All products";
    });
    pick.addEventListener("toggle", function () { if (pick.open) pick.scrollIntoView({ block: "nearest" }); });
  }
  // A tap outside or Escape closes the box.
  document.addEventListener("click", function (e) { if (!panel.contains(e.target)) panel.open = false; });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape" || !panel.open) return;
    var inner = pick && pick.open && pick.contains(document.activeElement) ? pick : panel;
    inner.open = false;
    inner.querySelector("summary").focus();
  });
})();

// Orders: searches while someone types, after a short pause. The filters that are on stay on. Enter still sends the form.
(function () {
  var results = document.getElementById("results"), box = document.querySelector('.filters [name="q"]');
  if (!results || !window.fetch || !window.AbortController) return;
  var timer, asking = null, failed = false, said = document.createElement("p");
  said.className = "unseen";                   // for screen readers
  said.setAttribute("role", "status");
  results.after(said);
  function later() { clearTimeout(timer); timer = setTimeout(search, 300); }
  function search() {
    var modal = document.getElementById("order-modal"), to = new URL(location), q = box.value.trim();
    // An open order has its own step in the browser's history: wait until it is closed.
    if (modal.open || (history.state && history.state.modal)) return later();
    if (q === (to.searchParams.get("q") || "").trim() && !failed) return;
    to.searchParams.delete("page");
    if (q) to.searchParams.set("q", q); else to.searchParams.delete("q");
    history.replaceState(history.state, "", to);         // so Back, reloading and closing an order come back to it
    if (asking) asking.abort();                          // an older answer must not replace a newer one
    var mine = asking = new AbortController();
    var slow = setTimeout(function () { mine.abort(); }, 30000);
    results.setAttribute("aria-busy", "true");
    function finish(problem) {
      clearTimeout(slow);
      if (mine !== asking) return;
      asking = null;
      failed = !!problem;
      results.removeAttribute("aria-busy");
      if (!problem) return;
      results.querySelectorAll(".flash").forEach(function (m) { m.remove(); });
      results.prepend(message("Search did not work: " + problem));
    }
    fetch(to, { redirect: "manual", signal: mine.signal }).then(function (r) {
      if (r.type === "opaqueredirect") return location.reload();                 // the login has ended
      return r.text().then(function (html) {
        if (mine !== asking) return;
        var page = new DOMParser().parseFromString(html, "text/html"), fresh = page.getElementById("results");
        if (!fresh) return finish("something went wrong. Try again.");
        results.replaceChildren.apply(results, fresh.childNodes);
        document.getElementById("clear").href = page.getElementById("clear").getAttribute("href");
        said.textContent = fresh.dataset.count === "1" ? "1 order" : fresh.dataset.count + " orders";
        finish();
      });
    }).catch(function () { finish("no connection. Try again."); });
  }
  box.addEventListener("input", later);
  box.form.addEventListener("submit", function () {      // Enter or Apply: a whole new page comes
    clearTimeout(timer);
    if (!asking) return;
    var old = asking;
    asking = null;
    old.abort();
    failed = true;                                       // coming back to this page: search again
    results.removeAttribute("aria-busy");
  });
  window.addEventListener("pageshow", later);            // Back: the browser may put back what was typed
})();

// Orders list and calendar: a click anywhere on an order opens it in a modal. Its Edit button and the calendar's
// + button (a[data-open]) show their form in the same modal.
// The modal shows the normal page, so without JavaScript the link simply goes there.
(function () {
  var modal = document.getElementById("order-modal");
  if (!modal || !modal.showModal) return;       // old browsers: the link opens the page itself
  var body = modal.querySelector(".modal-body");
  function listBox() { return document.querySelector(".listbox"); }              // a search replaces it
  // After a save the list comes back where it was, not at the top.
  // (The calendar has a short list without a box of its own.)
  if (listBox()) listBox().scrollTop = sessionStorage.getItem("listTop") || 0;
  sessionStorage.removeItem("listTop");
  function refresh(to) {                       // to = another page to show instead
    if (listBox()) sessionStorage.setItem("listTop", listBox().scrollTop);
    if (unsaved) sessionStorage.setItem("unsaved", unsaved);
    stepBack(function () { if (to) location.assign(to); else location.reload(); });
  }
  // Back closes the modal instead of leaving the list: opening it adds a step to the browser's history,
  // closing it takes that step out again.
  var goingBack = false, afterBack = null;
  function atModal() { return !!(history.state && history.state.modal); }
  function reveal() {
    if (!modal.open) modal.showModal();
    if (!atModal() && !goingBack) history.pushState({ modal: true }, "");
  }
  function stepBack(then) {
    if (then) afterBack = then;
    if (goingBack) return;
    if (atModal()) { goingBack = true; history.back(); }
    else if (afterBack) afterBack();
  }
  window.addEventListener("popstate", function () {
    if (goingBack) {
      goingBack = false;
      if (afterBack) return afterBack();
      if (modal.open) reveal();                // another order was opened meanwhile
    } else if (modal.open && !atModal()) {
      var asked = document.getElementById("ask");
      if (asked && asked.open) { asked.close(); return reveal(); }      // Back while a question is open: no
      if (typed()) reveal();                   // stay here while asking
      close();
    } else if (atModal()) stepBack();          // Forward, to an order that was closed: there is nothing to show
  });
  modal.addEventListener("close", function () { if (!modal.open) stepBack(); });
  if (atModal()) stepBack();                   // the page was reloaded with the modal open
  // Ask before throwing away what was typed. Not while saving: then it is on its way.
  var before = null;
  function typed() {
    var form = body.querySelector("form.order");
    return !!form && !form.sending && contents(form) !== before;
  }
  function leave(then) {                       // runs then() unless they choose to stay
    if (!typed()) return then();
    ask("Close without saving?", "What you typed in this order will be lost.", "Close without saving",
        function (ok) { if (ok) then(); }, "Keep editing");
  }
  function close() { leave(function () { modal.close(); }); }
  // Escape. Caught as a key too: browsers let a second Escape through without asking the page.
  modal.addEventListener("cancel", function (e) {
    if (e.target === modal && typed()) { e.preventDefault(); close(); }
  });
  modal.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && typed()) { e.preventDefault(); close(); }
  });
  // An order that failed to save while another one was already open: said there and on the list.
  var unsaved = sessionStorage.getItem("unsaved") || "";
  sessionStorage.removeItem("unsaved");
  if (unsaved) document.querySelector("main").prepend(message(unsaved));
  function tellUnsaved(text) {
    unsaved = text;
    document.querySelector("main").prepend(message(text));
    body.prepend(message(text));
  }
  var opened = 0;       // counts openings, so a slow answer never replaces an order opened after it
  // Puts the messages and card of an order page in the modal. False if there is no card (an error page).
  // typed = the page holds something typed that is not saved.
  function show(html, url, typed) {
    var page = new DOMParser().parseFromString(html, "text/html");
    if (!page.querySelector("main > .card")) return false;
    body.replaceChildren.apply(body, page.querySelectorAll("main > .flash, main > .card"));
    // A form without an action would post to the list page instead of the order's own page.
    body.querySelectorAll("form:not([action])").forEach(function (f) { f.setAttribute("action", url); });
    var form = body.querySelector("form.order");
    setUpOrderForm(form);
    before = form && !typed ? contents(form) : null;
    if (!modal.contains(document.activeElement)) body.focus();      // the link or button used is gone
    modal.scrollTop = 0;
    return true;
  }
  function open(url) {
    var mine = ++opened;
    function answer(html) {
      if (mine === opened && !show(html, url))
        body.replaceChildren(message("This order could not be opened. It may have been deleted."));
    }
    body.replaceChildren(message("Loading…", false, "plain"));
    modal.removeAttribute("aria-busy");
    reveal();
    // A redirect means the login has ended: reloading the list goes there.
    fetch(url, { redirect: "manual" }).then(function (r) {
      return r.type === "opaqueredirect" ? refresh() : r.text().then(answer);
    }).catch(function () {
      if (mine === opened) body.replaceChildren(message("No connection. Close this and try again."));
    });
  }
  document.addEventListener("click", function (e) {
    if (e.target.closest("#order-modal [data-close]")) {
      e.preventDefault();
      close();
      return;
    }
    var link = e.target.closest("a[data-open]"), row = e.target.closest("[data-order]");
    // Leave new-tab clicks and text selection alone.
    if (!(link || row) || e.ctrlKey || e.metaKey || e.shiftKey || (!link && String(window.getSelection()))) return;
    e.preventDefault();
    var to = (link || row.querySelector("a")).href;
    if (modal.open) leave(function () { open(to); }); else open(to);
  });
  // Save, Restore order and "Mark as" inside the modal: success refreshes the list, mistakes are shown in the modal.
  document.addEventListener("submit", function (e) {
    var form = e.target, mine = opened;
    if (e.defaultPrevented || !modal.contains(form)) return;
    e.preventDefault();
    var name = form.elements.customer_name ? form.elements.customer_name.value : "", isNew = !!form.elements.form_id;
    // Runs fill() if this order is still the one in the modal. Otherwise another one was opened meanwhile.
    function answer(fill) {
      if (mine !== opened) return tellUnsaved(isNew ? "Not saved: the new order of " + name + ". Please add it again." :
        "Not saved: your changes to the order" + (name && " of " + name) + ". Open it and try again.");
      modal.removeAttribute("aria-busy");
      reveal();                                // closed while saving: a failed save must still be seen
      fill();
    }
    function failed(text, login) {
      answer(function () {
        body.querySelectorAll(".flash").forEach(function (m) { m.remove(); });
        body.prepend(message("Not saved: " + text, login));
        modal.scrollTop = 0;
      });
    }
    modal.setAttribute("aria-busy", "true");
    send(form, e.submitter, function (to) {
      if (mine === opened || !modal.open) return refresh(isNew && to);      // a new order: the day it is on
      // Another order is open: refreshing now would throw away what was typed there.
      modal.addEventListener("close", function () { refresh(); }, { once: true });
    }, function (html, status) {
      answer(function () { if (!show(html, form.action, true)) failed(problem(status)); });
    }, failed);
  });
})();
