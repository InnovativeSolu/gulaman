// The order modal on the orders list, and the list itself. Orders made here are deleted again
// (other specs compare screenshots).
import { test, expect, type Page } from "@playwright/test";
import { checkPage, fillOrder } from "./helpers";

const NAME = "Modal check";
const LIST = `/orders?q=${encodeURIComponent(NAME)}`;
const modal = (page: Page) => page.locator("#order-modal");
const row = (page: Page) => page.locator("[data-order]", { hasText: NAME });
const save = (page: Page) => modal(page).getByRole("button", { name: "Save changes" });

async function create(page: Page, name = NAME) {
  await page.goto("/orders/new?date=2027-02-12");
  await fillOrder(page, name, "100");
  await page.click('form.order button[type="submit"]');
  await expect(page.locator("body")).toContainText("Order added.");
  await page.goto(LIST);
}
/** Click the "Order" cell: part of the row, but not a link. */
async function openByRow(page: Page) {
  await row(page).first().locator("td").nth(3).click();
  await expect(modal(page).locator("form.order, dl").first()).toBeVisible();
}
/** The server answers POSTs late, as on a slow connection. Returns how many were sent. */
async function slowSaves(page: Page) {
  const sent: string[] = [];
  await page.route("**/orders/*/*", async route => {
    if (route.request().method() !== "POST") return route.continue();
    sent.push(route.request().url());
    await new Promise(r => setTimeout(r, 1000));
    await route.continue().catch(() => {});
  });
  return sent;
}

test.describe("admin", () => {
  test.use({ storageState: ".auth-admin.json" });
  test.afterEach(async ({ browser }) => {
    const ctx = await browser.newContext({ storageState: ".auth-admin.json" });
    const html = await (await ctx.request.get(LIST)).text();
    for (const id of new Set([...html.matchAll(/\/orders\/(\d+)/g)].map(m => m[1]))) await ctx.request.post(`/orders/${id}/delete`);
    expect(await (await ctx.request.get(LIST)).text()).not.toMatch(/\/orders\/\d/);
    await ctx.close();
  });

  test("looks right, and closes with the button, Cancel and Escape", async ({ page }, info) => {
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    const ana = page.locator("[data-order]", { hasText: "Ana Reyes" });
    for (const close of [() => modal(page).getByRole("button", { name: "Close" }).click(),
                         () => modal(page).getByRole("link", { name: "Cancel" }).click(),
                         () => page.keyboard.press("Escape")]) {
      await ana.locator("td").nth(3).click();
      await expect(modal(page).locator('[name="customer_name"]')).toHaveValue("Ana Reyes");
      await close();
      await expect(modal(page)).toBeHidden();
      await expect(page).toHaveURL(/\/orders\?from=2027-01-08&to=2027-01-08$/);
    }
    await ana.locator("td").nth(3).click();
    await expect(modal(page).locator("#sum-total")).toHaveText("₱1,150.00");       // the form's own script runs
    await checkPage(page, info, "admin-modal", { fullPage: false });
  });

  test("edit and save, staying on the list", async ({ page }) => {
    await create(page);
    await openByRow(page);
    await modal(page).locator('[name="price"]').fill("250");
    await modal(page).locator('[name="status"]').selectOption("confirmed");
    await save(page).click();
    await expect(page.locator("main > .flash")).toContainText("Order updated.");
    await expect(modal(page)).toBeHidden();
    await expect(page).toHaveURL(new RegExp("/orders\\?q="));
    await expect(row(page)).toContainText("₱250.00");
    await expect(row(page)).toContainText("confirmed");
  });

  test("asks before closing with unsaved changes, and Back closes only the modal", async ({ page }) => {
    await create(page);
    const asked: string[] = [];
    let answer = false;
    page.on("dialog", d => { asked.push(d.message()); void (answer ? d.accept() : d.dismiss()); });
    const note = modal(page).locator('[name="note"]');
    const ways = { X: () => modal(page).getByRole("button", { name: "Close" }).click(),
                   Cancel: () => modal(page).getByRole("link", { name: "Cancel" }).click(),
                   Escape: () => page.keyboard.press("Escape"),
                   Back: () => page.evaluate(() => history.back()) };
    for (const [name, close] of Object.entries(ways)) {
      asked.length = 0;
      await openByRow(page);
      await close();                                                            // nothing typed: no question
      await expect(modal(page), name).toBeHidden();
      expect(asked, name).toEqual([]);
      await openByRow(page);
      await note.fill("typed");
      answer = false;
      await close();
      await expect.poll(() => asked.length, name).toBe(1);
      await expect(modal(page), name).toBeVisible();
      await expect(note, name).toHaveValue("typed");
      answer = true;
      await close();
      await expect(modal(page), name).toBeHidden();
      await expect(page, name).toHaveURL(new RegExp("/orders\\?q="));
    }
    await openByRow(page);                                                      // typed text shown again after a mistake
    await modal(page).locator('[name="down_payment"]').fill("5000");
    await save(page).click();
    await expect(modal(page).locator(".flash")).toBeVisible();
    asked.length = 0; answer = false;
    await ways.X();
    await expect.poll(() => asked.length).toBe(1);
    await modal(page).locator('[name="down_payment"]').fill("5");
    await save(page).click();
    await expect(page.locator("main > .flash")).toContainText("Order updated.");
    await page.goBack();                                                        // no leftover steps: Back leaves the list
    await expect(page).not.toHaveURL(/q=/);
  });

  test("reloading with an order open leaves no extra Back step", async ({ page }) => {
    await page.goto("/calendar");
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    await page.locator("[data-order] td").nth(3).click();
    await expect(modal(page).locator("form.order")).toBeVisible();
    await page.reload();
    await expect(modal(page)).toBeHidden();
    await expect.poll(() => page.evaluate(() => history.state)).toBeNull();
    await page.goBack();
    await expect(page).toHaveURL(/\/calendar$/);
  });

  test("Products: asks before one form loses what is typed in the other", async ({ page }) => {
    const asked: string[] = [];
    page.on("dialog", d => { asked.push(d.message()); void d.dismiss(); });
    await page.goto("/products");
    const price = page.getByRole("group", { name: "Gulaman" }).getByLabel("Price");
    await price.fill("77");
    await page.getByLabel("New product").fill("Leche flan");                     // taken, so nothing is ever added
    await page.locator("form.card.product").getByLabel("Price").fill("5");
    await page.getByRole("button", { name: "Add product" }).click();
    await page.getByRole("button", { name: "Save changes" }).click();
    expect(asked).toEqual([expect.stringContaining("not saved yet"), expect.stringContaining("not added yet")]);
    await expect(price).toHaveValue("77");
    await page.getByLabel("New product").fill("");
    await page.locator("form.card.product").getByLabel("Price").fill("");
    await price.fill("0.001");
    await page.evaluate(() => { document.querySelector<HTMLFormElement>("form.products")!.noValidate = true; });
    await page.getByRole("button", { name: "Save changes" }).click();            // refused by the server, shown again
    await expect(page.locator("main > .flash")).toBeVisible();
    asked.length = 0;
    await page.getByLabel("New product").fill("Leche flan");
    await page.locator("form.card.product").getByLabel("Price").fill("5");
    await page.getByRole("button", { name: "Add product" }).click();
    expect(asked).toHaveLength(1);
    await page.goto("/products");
    await expect(price).toHaveValue("300.00");
  });

  test("a mistake is shown in the modal and keeps what was typed", async ({ page }) => {
    await create(page);
    await openByRow(page);
    await modal(page).locator('[name="note"]').fill("typed before the mistake");
    await modal(page).locator('[name="down_payment"]').fill("5000");
    await save(page).click();
    await expect(modal(page).locator(".flash")).toContainText("Down payment is more than price + delivery fee.");
    await expect(modal(page)).not.toHaveAttribute("aria-busy");                    // not greyed out as if still saving
    await expect(modal(page).locator('[name="note"]')).toHaveValue("typed before the mistake");
    await expect(modal(page).locator('[name="down_payment"]')).toHaveValue("5000");
    await modal(page).locator('[name="down_payment"]').fill("50");                // and it can be put right
    await save(page).click();
    await expect(row(page)).toContainText("₱50.00");
  });

  test("no connection: says so, keeps what was typed, and can be tried again", async ({ page, context }) => {
    await create(page);
    await openByRow(page);
    await modal(page).locator('[name="price"]').fill("260");
    await context.setOffline(true);
    await save(page).click();
    await expect(modal(page).locator(".flash")).toContainText("Not saved: no connection.");
    await expect(modal(page).locator('[name="price"]')).toHaveValue("260");
    await context.setOffline(false);
    await save(page).click();
    await expect(row(page)).toContainText("₱260.00");
  });

  test("an order deleted meanwhile: says so and keeps what was typed", async ({ page }) => {
    await create(page);
    const href = await row(page).getByRole("link").getAttribute("href");
    await openByRow(page);
    await modal(page).locator('[name="price"]').fill("270");
    await page.request.post(href!.replace("/edit", "/delete"));
    await save(page).click();
    await expect(modal(page).locator(".flash")).toContainText("this order no longer exists");
    await expect(modal(page).locator('[name="price"]')).toHaveValue("270");
    page.once("dialog", d => d.accept());                                      // yes, close without saving
    await modal(page).getByRole("button", { name: "Close" }).click();
    await row(page).locator("td").nth(3).click();
    await expect(modal(page)).toContainText("could not be opened");
  });

  test("a slow order never replaces the one opened after it", async ({ page }) => {
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    const slow = (await page.locator("[data-order]", { hasText: "Ana Reyes" }).getByRole("link").getAttribute("href"))!;
    await page.route(`**${slow}`, async route => { await new Promise(r => setTimeout(r, 1000)); await route.continue(); });
    await page.locator("[data-order]", { hasText: "Ana Reyes" }).locator("td").nth(3).click();
    await page.keyboard.press("Escape");
    await page.locator("[data-order]", { hasText: "Ben Santos" }).locator("td").nth(3).click();
    await page.waitForTimeout(1500);
    await expect(modal(page).locator('[name="customer_name"]')).toHaveValue("Ben Santos");
  });

  test("delete from the modal asks first", async ({ page }) => {
    await create(page);
    await openByRow(page);
    page.once("dialog", d => d.dismiss());
    await modal(page).getByRole("button", { name: "Delete order" }).click();
    await expect(modal(page)).toBeVisible();
    page.once("dialog", d => d.accept());
    await modal(page).getByRole("button", { name: "Delete order" }).click();
    await expect(page.locator("main > .flash")).toContainText("Order deleted.");
    await expect(row(page)).toHaveCount(0);
  });

  test("double-clicking Save in the modal saves once", async ({ page }) => {
    await create(page);
    await openByRow(page);
    const sent = await slowSaves(page);
    await save(page).scrollIntoViewIfNeeded();
    const b = (await save(page).boundingBox())!;
    for (let i = 0; i < 3; i++) {                              // raw mouse clicks, not click(), which waits
      await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
      await page.waitForTimeout(150);
    }
    await expect(page.locator("main > .flash")).toContainText("Order updated.");
    expect(sent).toHaveLength(1);
  });

  test("opens from the keyboard", async ({ page }) => {
    await create(page);
    await row(page).getByRole("link").focus();
    await page.keyboard.press("Enter");
    await expect(modal(page).locator('[name="customer_name"]')).toHaveValue(NAME);
    for (let i = 0; i < 40; i++) {                             // Tab never reaches the page behind
      await page.keyboard.press("Tab");
      expect(await page.evaluate(() => !!document.activeElement!.closest("#order-modal, body") &&
                                       !document.activeElement!.closest("header, main > :not(#order-modal)"))).toBe(true);
    }
  });

  test("a save that fails after another order was opened is still told", async ({ page, context }) => {
    await create(page);
    const url = "/orders?from=2027-01-08&to=2027-02-12";                          // Ana's order and this one
    const ben = page.locator("[data-order]", { hasText: "Ben Santos" });
    for (const [price, offline] of [["777", true], ["888", false]] as const) {
      await page.goto(url);
      await openByRow(page);
      await modal(page).locator('[name="price"]').fill(price);
      await page.route("**/orders/*/edit", async route => {
        if (route.request().method() !== "POST") return route.continue();
        await new Promise(r => setTimeout(r, 1000));
        await (offline ? route.abort() : route.continue());
      });
      await save(page).click();
      await expect(modal(page).getByRole("button", { name: "Saving…" })).toBeVisible();
      await page.keyboard.press("Escape");
      await ben.locator("td").nth(3).click();
      await expect(modal(page).locator('[name="customer_name"]')).toHaveValue("Ben Santos");
      if (offline) await expect(modal(page).locator(".flash")).toContainText(`Not saved: your changes to the order of ${NAME}.`);
      else await page.waitForTimeout(1500);
      await modal(page).getByRole("button", { name: "Close" }).click();
      if (offline) await expect(page.locator("main > .flash")).toContainText("Not saved");
      else await expect(row(page)).toContainText("₱888.00");                       // the list catches up
      await page.unroute("**/orders/*/edit");
    }
  });

  test("closed while saving: a refused save opens the modal again", async ({ page }) => {
    await create(page);
    await openByRow(page);
    await modal(page).locator('[name="down_payment"]').fill("5000");
    await slowSaves(page);
    await save(page).click();
    await page.keyboard.press("Escape");
    await expect(modal(page)).toBeHidden();
    await expect(modal(page).locator(".flash")).toBeVisible();
    await expect(modal(page).locator('[name="down_payment"]')).toHaveValue("5000");
    await expect(modal(page)).not.toHaveAttribute("aria-busy");
  });

  test("two people edit the same order: the second is told", async ({ page }) => {
    await create(page);
    const href = (await row(page).getByRole("link").getAttribute("href"))!;
    await openByRow(page);
    await modal(page).locator('[name="note"]').fill("my note");
    await page.request.post(href, { form: { customer_name: NAME, contact: "09171234567", address: "New street", status: "pending",
      order_date: "2027-02-12", product_id: 1, qty: 1, price: 100, delivery_fee: 0, down_payment: 0 } });
    await save(page).click();
    await expect(modal(page).locator(".flash")).toContainText("someone else changed this order");
    await expect(modal(page).locator(".flash")).toContainText("Address: New street");
    await expect(modal(page).locator('[name="note"]')).toHaveValue("my note");
    await modal(page).locator('[name="address"]').fill("New street");
    await save(page).click();
    await expect(page.locator("main > .flash")).toContainText("Order updated.");
  });

  test("the mouse wheel never changes a number", async ({ page }) => {
    await create(page);
    await openByRow(page);
    for (const [name, value] of [["qty", "10"], ["price", "50"], ["delivery_fee", "20"]]) {
      const box = modal(page).locator(`form.order [name="${name}"]`).first();
      await box.fill(value);
      await box.click();
      for (const dy of [100, -100]) { await page.mouse.wheel(0, dy); await page.waitForTimeout(100); }
      await expect(box).toHaveValue(value);
    }
  });

  test("saving after the session ended says so and keeps what was typed", async ({ page, context, browser }) => {
    await create(page);
    const href = (await row(page).getByRole("link").getAttribute("href"))!;
    await openByRow(page);
    await modal(page).locator('[name="price"]').fill("999");
    const cookies = await context.cookies();
    await context.clearCookies();
    await save(page).click();
    await expect(modal(page).locator(".flash")).toContainText("your login has ended");
    await expect(modal(page).getByRole("link", { name: "Log in again" })).toHaveAttribute("target", "_blank");
    await expect(modal(page).locator('[name="price"]')).toHaveValue("999");
    const other = await browser.newContext({ storageState: ".auth-admin.json" });
    expect(await (await other.request.get(href)).text()).not.toContain("999.00");
    await other.close();
    await context.addCookies(cookies);                          // logged in again: the same save works
    await save(page).click();
    await expect(row(page)).toContainText("₱999.00");
  });

  test("hostile text in the modal never runs", async ({ page }) => {
    let ran = false;
    page.on("dialog", d => { ran = true; void d.dismiss(); });
    const text = `${NAME} "><img src=x onerror=alert(1)><script>alert(1)</script>`;
    await create(page, text);
    await openByRow(page);
    await expect(modal(page).locator('[name="customer_name"]')).toHaveValue(text);
    await modal(page).locator('[name="down_payment"]').fill("5000");           // shown again after a mistake
    await save(page).click();
    await expect(modal(page).locator(".flash")).toBeVisible();
    await expect(page.locator('img[src="x"], main script')).toHaveCount(0);
    expect(ran).toBe(false);
  });

  test("phone: after a save the list is still where it was", async ({ page }) => {
    test.skip(page.viewportSize()!.width > 600, "phone only");
    await page.goto("/orders");
    const box = page.locator(".listbox"), top = () => box.evaluate(e => e.scrollTop);
    await page.locator("[data-order]").last().scrollIntoViewIfNeeded();
    const before = await top();
    expect(before).toBeGreaterThan(100);
    await page.locator("[data-order] td").last().click();
    await save(page).click();
    await expect(page.locator("main > .flash")).toContainText("Order updated.");
    expect(await top()).toBe(before);
  });

  test("a browser without dialogs opens the order's own page", async ({ page }) => {
    await page.addInitScript(() => { delete (HTMLDialogElement.prototype as any).showModal; });
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    await page.getByRole("link", { name: "Ana Reyes" }).click();
    await expect(page).toHaveURL(/\/orders\/1\/edit$/);
  });

  test("one Save changes several products", async ({ page }) => {
    const box = (name: string) => page.getByRole("group", { name });
    const set = async (gulaman: string, flan: string) => {
      await page.goto("/products");
      await box("Gulaman").getByLabel("Price").fill(gulaman);
      await box("Leche flan").getByLabel("Price").fill(flan);
      await page.getByRole("button", { name: "Save changes" }).click();
    };
    await page.goto("/products");
    await expect(page.getByRole("button", { name: "Save changes" })).toHaveCount(1);
    await set("310", "0");                                     // the browser itself refuses 0
    await expect(page.locator(".flash")).toHaveCount(0);
    await set("310", "610");
    await expect(page.locator("body")).toContainText("Products saved.");
    await expect(box("Gulaman").getByLabel("Price")).toHaveValue("310.00");
    await expect(box("Leche flan").getByLabel("Price")).toHaveValue("610.00");
    await set("300", "600");                                   // back, for the screenshots
    await expect(page.locator("body")).toContainText("Products saved.");
  });
});

test.describe("viewer", () => {
  test.use({ storageState: ".auth-viewer.json" });

  test("reads an order in the modal, and can only mark it as the next step", async ({ page }, info) => {
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    await page.locator("[data-order]", { hasText: "Ana Reyes" }).locator("td").nth(3).click();
    await expect(modal(page)).toContainText("Gate code 1234");
    await expect(modal(page).locator("input, select, textarea")).toHaveCount(0);
    await expect(modal(page).getByRole("button")).toHaveText(["×", "Mark as delivered"]);
    await expect(modal(page).getByRole("link")).toHaveCount(0);
    await checkPage(page, info, "viewer-modal", { mask: ["dd.muted"], fullPage: false });
  });

  test("marks an order confirmed, then delivered, asking first", async ({ page, browser }) => {
    const admin = await browser.newContext({ storageState: ".auth-admin.json" });
    const name = `Steps ${test.info().project.name}`;
    await admin.request.post("/orders/new", { form: { customer_name: name, contact: "09171234567", order_date: "2027-02-20",
      product_id: 1, qty: 1, price: 300, delivery_fee: 0, down_payment: 0 } });
    await page.goto(`/orders?q=${encodeURIComponent(name)}`);
    const row = page.locator("[data-order]"), id = (await row.locator("a").getAttribute("href"))!.match(/\d+/)![0];
    try {
      await row.locator("td").nth(3).click();
      page.once("dialog", d => d.dismiss());                                       // "no" changes nothing
      await modal(page).getByRole("button", { name: "Mark as confirmed" }).click();
      await expect(modal(page)).toContainText(/pending/i);
      page.once("dialog", d => d.accept());
      await modal(page).getByRole("button", { name: "Mark as confirmed" }).click();
      await expect(page.locator("main > .flash")).toContainText("Order marked as confirmed.");
      await expect(row).toContainText(/confirmed/i);
      await page.goto(`/orders/${id}`);                                            // and on the order's own page
      page.once("dialog", d => d.accept());
      await page.getByRole("button", { name: "Mark as delivered" }).click();
      await expect(page.locator("main > .flash")).toContainText("Order marked as delivered.");
      await expect(page.getByRole("button", { name: /mark as/i })).toHaveCount(0);
    } finally {
      await admin.request.post(`/orders/${id}/delete`);
      await admin.close();
    }
  });

  test("an old screen cannot repeat a step: the modal says so", async ({ page, browser }) => {
    const admin = await browser.newContext({ storageState: ".auth-admin.json" });
    const name = `Stale ${test.info().project.name}`;
    await admin.request.post("/orders/new", { form: { customer_name: name, contact: "09171234567", order_date: "2027-02-21",
      product_id: 1, qty: 1, price: 300, delivery_fee: 0, down_payment: 0 } });
    await page.goto(`/orders?q=${encodeURIComponent(name)}`);
    const id = (await page.locator("[data-order] a").getAttribute("href"))!.match(/\d+/)![0];
    try {
      await page.locator("[data-order] td").nth(3).click();
      await expect(modal(page).getByRole("button", { name: "Mark as confirmed" })).toBeVisible();
      await admin.request.post(`/orders/${id}/status`, { form: { to: "confirmed" } });
      page.once("dialog", d => d.accept());
      await modal(page).getByRole("button", { name: "Mark as confirmed" }).click();
      await expect(modal(page)).toContainText("Not changed: this order is already confirmed.");
      await expect(modal(page).getByRole("button", { name: "Mark as delivered" })).toBeVisible();
    } finally {
      await admin.request.post(`/orders/${id}/delete`);
      await admin.close();
    }
  });

  test("phone: the orders scroll in their own box", async ({ page }) => {
    test.skip(page.viewportSize()!.width > 600, "phone only");
    await page.goto("/orders");
    const box = page.locator(".listbox");
    const size = await box.evaluate(e => ({ box: e.clientHeight, all: e.scrollHeight, screen: innerHeight }));
    expect(size.all).toBeGreaterThan(size.box);
    expect(size.box).toBeLessThan(size.screen);
    await box.hover();
    await page.mouse.wheel(0, 300);
    await expect.poll(() => box.evaluate(e => e.scrollTop)).toBeGreaterThan(100);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  });
});
