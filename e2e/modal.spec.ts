// The order modal on the orders list, and the list itself. Orders made here are tidied up again
// (other specs compare screenshots).
import { test, expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { answer, AUTH, checkPage, deliver, expectLocked, fillOrder, orderPage, skipChecks, sql, tidyUp } from "./helpers";

const NAME = "Modal check";
const MASK = [".modal-body dd.muted"];              // when it was made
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
/** Enough orders to fill more than a phone screen. */
async function createMany(request: APIRequestContext) {
  for (let i = 0; i < 9; i++)
    await request.post("/orders/new", { form: { customer_name: NAME, contact: "09171234567", order_date: "2027-02-12",
      product_id: 1, qty: 1, price: 300, delivery_fee: 0, down_payment: 0 } });
}
/** Click the "Order" cell: part of the row, but not a link. */
async function openByRow(page: Page) {
  await row(page).first().locator("td").nth(3).click();
  await expect(modal(page).locator(".card")).toBeVisible();
}
async function openEdit(page: Page, at?: Locator) {
  if (at) await at.locator("td").nth(3).click(); else await openByRow(page);
  await modal(page).getByRole("link", { name: "Edit" }).click();
  await expect(modal(page).locator("form.order")).toBeVisible();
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
  test.use({ storageState: AUTH.admin });
  test.afterEach(async ({ browser }) => {
    const ctx = await browser.newContext({ storageState: AUTH.admin });
    tidyUp(NAME);
    expect(await (await ctx.request.get(LIST)).text()).not.toMatch(/\/orders\/\d/);
    await ctx.close();
  });

  test("looks right, and closes with the button, Cancel and Escape", async ({ page }, info) => {
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    const ana = page.locator("[data-order]", { hasText: "Ana Reyes" });
    await ana.locator("td").nth(3).click();                                       // details first
    await expect(modal(page).getByRole("heading", { level: 1 })).toHaveText("Ana Reyes");
    await expect(modal(page).locator("input:visible, select:visible, textarea:visible")).toHaveCount(0);
    await expect(modal(page).locator(".sums")).toHaveText(/2 × Leche flan at ₱600.00\s*₱1,200.00\s*1 × Gulaman at ₱300.00\s*₱300.00\s*Delivery fee\s*₱150.00\s*Down payment\s*− ₱500.00\s*Total\s*₱1,150.00/);
    await checkPage(page, info, "admin-modal-details", { fullPage: false, mask: MASK });
    await page.keyboard.press("Escape");
    for (const close of [() => modal(page).getByRole("button", { name: "Close" }).click(),
                         () => page.keyboard.press("Escape")]) {
      await openEdit(page, ana);
      await expect(modal(page).locator('[name="customer_name"]')).toHaveValue("Ana Reyes");
      await modal(page).getByRole("link", { name: "Cancel" }).click();                       // back to the details
      await expect(modal(page).getByRole("link", { name: "Edit" })).toBeVisible();
      await close();
      await expect(modal(page)).toBeHidden();
      await expect(page).toHaveURL(/\/orders\?from=2027-01-08&to=2027-01-08$/);
    }
    await openEdit(page, ana);
    await expect(modal(page).locator("#sum-total")).toHaveText("₱1,150.00");       // the form's own script runs
    await expect(modal(page).locator(".sums")).toHaveText(/2 × Leche flan at ₱600.00\s*₱1,200.00\s*1 × Gulaman at ₱300.00\s*₱300.00\s*Special discount\s*− ₱0.00\s*Delivery fee\s*₱150.00\s*Down payment\s*− ₱500.00\s*Total/);
    await expect(modal(page).locator("#sum-discount")).toBeHidden();                 // there is none
    await checkPage(page, info, "admin-modal", { fullPage: false });
  });

  test("edit and save, staying on the list", async ({ page }) => {
    await create(page);
    await openEdit(page);
    await expect(modal(page).locator('[name="price"]')).toHaveAttribute("readonly");
    await modal(page).locator('[name="qty"]').fill("3");
    await modal(page).locator('[name="status"]').selectOption("confirmed");
    await save(page).click();
    await expect(page.locator("main > .flash")).toContainText("order marked as processing.");
    await expect(modal(page)).toBeHidden();
    await expect(page).toHaveURL(new RegExp("/orders\\?q="));
    await expect(row(page)).toContainText("₱300.00");
    await expect(row(page)).toContainText("processing");
  });

  test("asks before closing with unsaved changes, and Back closes only the modal", async ({ page }) => {
    await create(page);
    const question = page.getByRole("alertdialog");
    const note = modal(page).locator('[name="note"]');
    const ways = { X: () => modal(page).getByRole("button", { name: "Close" }).click(),
                   Escape: () => page.keyboard.press("Escape"),
                   Back: () => page.evaluate(() => history.back()) };
    for (const [name, close] of Object.entries(ways)) {
      await openEdit(page);
      await close();                                                            // nothing typed: no question
      await expect(modal(page), name).toBeHidden();
      await expect(question, name).toBeHidden();
      await openEdit(page);
      await note.fill("typed");
      await close();
      expect(await answer(page, false), name).toContain("Close without saving?");
      await expect(modal(page), name).toBeVisible();
      await close();                                                            // Escape and Back on the question itself: no
      await expect(question, name).toBeVisible();
      await (name === "X" ? page.keyboard.press("Escape") : close());
      await expect(question, name).toBeHidden();
      await expect(modal(page), name).toBeVisible();
      await expect(note, name).toHaveValue("typed");
      await close();
      await answer(page, true);
      await expect(modal(page), name).toBeHidden();
      await expect(page, name).toHaveURL(new RegExp("/orders\\?q="));
    }
    await openEdit(page);                                                      // Cancel asks too, then shows the details
    await note.fill("typed");
    await modal(page).getByRole("link", { name: "Cancel" }).click();
    await answer(page, false);
    await expect(note).toHaveValue("typed");
    await modal(page).getByRole("link", { name: "Cancel" }).click();
    await answer(page, true);
    await expect(modal(page).getByRole("link", { name: "Edit" })).toBeVisible();
    await ways.X();
    await openEdit(page);                                                      // typed text shown again after a mistake
    await modal(page).locator('[name="down_payment"]').fill("5000");
    await skipChecks(page);
    await save(page).click();
    await expect(modal(page).locator(".flash")).toBeVisible();
    await ways.X();
    await answer(page, false);
    await modal(page).locator('[name="down_payment"]').fill("5");
    await save(page).click();
    await expect(page.locator("main > .flash")).toContainText("Order updated.");
    await page.goBack();                                                        // no leftover steps: Back leaves the list
    await expect(page).not.toHaveURL(/q=/);
  });

  test("reloading with an order open leaves no extra Back step", async ({ page }) => {
    await page.goto("/calendar");
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    await openEdit(page, page.locator("[data-order]").first());
    await page.reload();
    await expect(modal(page)).toBeHidden();
    await expect.poll(() => page.evaluate(() => history.state)).toBeNull();
    await page.goBack();
    await expect(page).toHaveURL(/\/calendar$/);
  });

  test("Products: asks before one form loses what is typed in the other", async ({ page }) => {
    await page.goto("/products");
    const price = page.getByRole("group", { name: "Gulaman" }).getByLabel("Price");
    await price.fill("77");
    await page.getByLabel("New product").fill("Leche flan");                     // taken, so nothing is ever added
    await page.locator("form.card.product").getByLabel("Price").fill("5");
    await page.getByRole("button", { name: "Add product" }).click();
    expect(await answer(page, false)).toContain("not saved yet");
    await page.getByRole("button", { name: "Save changes" }).click();
    expect(await answer(page, false)).toContain("not added yet");
    const id = "Delete Leche flan";                                             // three questions in a row, "no" at the last one
    await page.getByRole("button", { name: id }).click();
    expect(await answer(page, true)).toContain("Go on without saving?");
    expect(await answer(page, true)).toContain("Go on without adding it?");
    expect(await answer(page, false)).toContain("Delete Leche flan?");
    await page.getByRole("button", { name: id }).click();                        // and asked again from the start
    expect(await answer(page, false)).toContain("Go on without saving?");
    await expect(price).toHaveValue("77");
    await page.getByLabel("New product").fill("");
    await page.locator("form.card.product").getByLabel("Price").fill("");
    await price.fill("0.001");
    await page.evaluate(() => { document.querySelector<HTMLFormElement>("form.products")!.noValidate = true; });
    await page.getByRole("button", { name: "Save changes" }).click();            // refused by the server, shown again
    await expect(page.locator("main > .flash")).toBeVisible();
    await page.getByLabel("New product").fill("Leche flan");
    await page.locator("form.card.product").getByLabel("Price").fill("5");
    await page.getByRole("button", { name: "Add product" }).click();
    await answer(page, false);
    await page.goto("/products");
    await expect(price).toHaveValue("300.00");
  });

  test("a mistake is shown in the modal and keeps what was typed", async ({ page }) => {
    await create(page);
    await openEdit(page);
    await modal(page).locator('[name="note"]').fill("typed before the mistake");
    await modal(page).locator('[name="down_payment"]').fill("5000");
    await skipChecks(page);
    await save(page).click();
    await expect(modal(page).locator(".flash")).toContainText("Down payment is more than price + delivery fee.");
    await expect(modal(page)).not.toHaveAttribute("aria-busy");                    // not greyed out as if still saving
    await expect(modal(page).locator('[name="note"]')).toHaveValue("typed before the mistake");
    await expect(modal(page).locator('[name="down_payment"]')).toHaveValue("5000");
    await skipChecks(page);
    await modal(page).locator('[name="down_payment"]').fill("50");                // and it can be put right
    await save(page).click();
    await expect(row(page)).toContainText("₱50.00");
  });

  test("no connection: says so, keeps what was typed, and can be tried again", async ({ page, context }) => {
    await create(page);
    await openEdit(page);
    await modal(page).locator('[name="qty"]').fill("4");
    await context.setOffline(true);
    await save(page).click();
    await expect(modal(page).locator(".flash")).toContainText("Not saved: no connection.");
    await expect(modal(page).locator('[name="qty"]')).toHaveValue("4");
    await context.setOffline(false);
    await save(page).click();
    await expect(row(page)).toContainText("₱400.00");
  });

  test("an order cancelled meanwhile: says so and keeps what was typed", async ({ page }) => {
    await create(page);
    const href = await row(page).getByRole("link").getAttribute("href");
    await openEdit(page);
    await modal(page).locator('[name="qty"]').fill("7");
    await page.request.post(href + "/cancel", { form: { cancel_reason: "They backed out" } });
    await save(page).click();
    await expect(modal(page).locator(".flash.bad").first()).toContainText("someone else cancelled this order");
    await expect(modal(page).locator('[name="qty"]')).toHaveValue("7");
    await modal(page).getByRole("button", { name: "Close" }).click();
    await answer(page, true);
    await row(page).locator("td").nth(3).click();                               // the list is still the old one
    await expect(modal(page)).toContainText("This order is cancelled.");
    await page.route("**/orders/*", route => route.fulfill({ status: 404, body: "<main>gone</main>", contentType: "text/html" }));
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
    await expect(modal(page).getByRole("heading", { level: 1 })).toHaveText("Ben Santos");
  });

  test("cancelling from the modal needs a reason, and an admin can restore it", async ({ page }, info) => {
    await create(page);
    await openByRow(page);
    const cancel = modal(page).locator("summary", { hasText: "Cancel order" }), reason = modal(page).getByLabel("Reason");
    const yes = modal(page).getByRole("button", { name: "Yes, cancel this order" });
    await expect(yes).toBeHidden();
    await cancel.click();
    await yes.click();
    await expect(modal(page).locator(".error")).toHaveText("Type the reason.");
    await expect(reason).toBeFocused();
    await checkPage(page, info, "admin-modal-cancel", { fullPage: false, mask: MASK });
    await cancel.click();                                                       // changed their mind
    await expect(yes).toBeHidden();
    await cancel.click();
    await reason.fill("They backed out");
    await yes.click();
    await expect(page.locator("main > .flash.cancelled")).toContainText("order marked as cancelled.");
    await expect(modal(page)).toBeHidden();
    await expect(row(page)).toContainText("cancelled");                         // still in the list, with its reason
    await page.locator(".filterbox > summary").click();
    await expect(page.getByLabel("Status").locator("option")).toHaveText(["All statuses", "Pending", "Processing", "Delivered", "Cancelled"]);
    await page.getByLabel("Status").selectOption("cancelled");
    await page.getByRole("button", { name: "Apply" }).click();
    await openByRow(page);
    await expect(modal(page)).toContainText("They backed out");
    await checkPage(page, info, "admin-modal-cancelled", { fullPage: false, mask: MASK });
    await modal(page).getByRole("button", { name: "Restore order" }).click();
    await expect(page.locator("main > .flash.good")).toContainText("Order restored.");
    await page.goto(LIST);
    await expect(row(page)).toContainText("pending");
  });

  test("choosing the status Cancelled in the form asks for the reason too", async ({ page }, info) => {
    await create(page);
    await openEdit(page);
    const status = modal(page).locator('[name="status"]'), reason = modal(page).getByLabel("Reason");
    await expect(reason).toBeHidden();                                          // only there for a cancelled order
    await modal(page).locator('[name="note"]').fill("Gate code 1234");
    await status.selectOption("cancelled");
    await expect(reason).toBeEmpty();
    await save(page).click();
    await expect(modal(page).locator(".error")).toHaveText("Type the reason.");
    await reason.scrollIntoViewIfNeeded();
    await checkPage(page, info, "admin-edit-cancelled", { fullPage: false });
    await status.selectOption("pending");
    await expect(reason).toBeHidden();
    await expect(modal(page).locator(".error")).toHaveCount(0);
    await status.selectOption("cancelled");
    await reason.fill("No show");
    await save(page).click();
    await expect(page.locator("main > .flash.cancelled")).toContainText("order marked as cancelled.");
    await expect(row(page)).toContainText("cancelled");
    await openByRow(page);
    await expect(modal(page)).toContainText("Gate code 1234");                  // the note is still there
    await expect(modal(page)).toContainText("No show");
  });

  test("a long list of products stays on one line, ending in …", async ({ page }) => {
    await page.request.post("/orders/new", { form: { customer_name: NAME, contact: "09171234567", order_date: "2027-02-12",
      product_id: 1, qty: 1, price: 300, delivery_fee: 0, down_payment: 0 } });
    await page.goto(LIST);
    const height = async () => (await row(page).boundingBox())!.height, short = await height();
    if (page.viewportSize()!.width < 600) expect(short).toBeLessThan(100);      // three lines, it was six
    for (const [url, cell] of [[LIST, ".what"], ["/calendar?day=2027-02-12", ".cut"]]) {
      await page.goto(url);
      const before = await height();
      await row(page).locator(cell).evaluate(e => { e.textContent = "12 × Leche flan, ".repeat(20); });
      expect(await height()).toBe(before);
      expect(await row(page).locator(cell).evaluate(e => e.scrollWidth > e.clientWidth && getComputedStyle(e).textOverflow)).toBe("ellipsis");
    }
  });

  test("new order from the calendar, in the same modal", async ({ page }, info) => {
    await page.goto("/calendar?day=2027-02-13");
    const add = page.getByRole("link", { name: "New order" });
    await add.click();
    await expect(modal(page).getByRole("heading", { level: 1 })).toHaveText("New order");
    await expect(modal(page).locator('[name="order_date"]')).toHaveValue("2027-02-13");           // the day tapped
    await checkPage(page, info, "admin-modal-new", { fullPage: false });
    await modal(page).getByRole("link", { name: "Cancel" }).click();                             // nothing typed: closes
    await expect(modal(page)).toBeHidden();
    await add.click();
    await fillOrder(modal(page), NAME, "100");
    await page.keyboard.press("Escape");
    await answer(page, false);
    await modal(page).locator('[name="down_payment"]').fill("5000");
    await skipChecks(page);
    await modal(page).getByRole("button", { name: "Add order" }).click();                          // a mistake stays in the modal
    await expect(modal(page).locator(".flash")).toContainText("Down payment is more than");
    await modal(page).locator('[name="down_payment"]').fill("0");
    await modal(page).locator('[name="order_date"]').fill("2027-02-14");
    await modal(page).getByRole("button", { name: "Add order" }).click();
    await expect(page.locator("main > .flash")).toContainText("Order added.");
    await expect(page).toHaveURL(/calendar\?day=2027-02-14/);                                    // the day it is on
    await expect(page.locator(".dayorders [data-order]")).toContainText(NAME);
    await expect(modal(page)).toBeHidden();
    await page.goto(LIST);
    await expect(row(page)).toHaveCount(1);
  });

  test("Free in an order: price 0, the old price comes back, and paid and free stay apart", async ({ page }, info) => {
    const name = `Free ${info.project.name}`;
    const lines = page.locator(".line"), product = (i: number) => lines.nth(i).locator("select"), price = (i: number) => lines.nth(i).locator('[name="price"]');
    const free = (i: number) => lines.nth(i).getByRole("checkbox", { name: "Free" }), total = page.locator("#sum-total");
    const more = page.getByRole("button", { name: /add another product/i });
    try {
      await page.goto("/orders/new?date=2027-05-10");
      await fillOrder(page, name, "250");
      await free(0).check();
      await expect(price(0)).toHaveValue("0.00");
      await expect(price(0)).toHaveJSProperty("readOnly", true);
      await expect(total).toHaveText("₱0.00");
      await price(0).focus();
      await price(0).blur();
      await expect(page.locator(".error")).toHaveCount(0);                    // 0 is right while Free is ticked
      await expectLocked(page, price(0));
      await free(0).uncheck();
      await expect(price(0)).not.toHaveCSS("cursor", "not-allowed");
      await price(0).click();
      await expect(price(0)).toBeFocused();
      await expect(price(0)).toHaveValue("250");                              // what was typed, not the list price
      await price(0).fill("0");
      await price(0).blur();
      await expect(page.locator(".error")).toHaveText("Tick Free if it costs nothing.");
      await price(0).fill("300");
      await lines.nth(0).locator('[name="qty"]').fill("10");
      await more.click();                                                     // 10 paid, 1 free
      await free(1).check();
      await product(1).selectOption({ label: "Gulaman" });
      await expect(lines).toHaveCount(2);
      await expect(free(1)).toBeChecked();
      await expect(price(1)).toHaveValue("0.00");
      await expect(page.locator(".sums")).toHaveText(/10 × Gulaman at ₱300.00\s*₱3,000.00\s*1 × Gulaman\s*FREE/);
      await expect(total).toHaveText("₱3,000.00");
      await checkPage(page, info, "admin-new-form-free");
      await price(0).fill("250");                                             // Free on the wrong row, and off again: nothing lost
      await free(0).check();
      await free(0).uncheck();
      await expect(lines).toHaveCount(2);
      await expect(price(0)).toHaveValue("250");
      await expect(total).toHaveText("₱2,500.00");
      await price(0).fill("300");
      await page.getByRole("button", { name: "Add order" }).click();
      await expect(page.locator("main > .flash")).toContainText("Order added.");
      // editing: prices are locked, but Free can be ticked and unticked
      await page.goto(await orderPage(page, name));
      await expect(page.locator(".sums")).toHaveText(/1 × Gulaman\s*FREE/);
      await page.getByRole("link", { name: "Edit" }).click();
      await expect(free(0)).not.toBeChecked();
      await expect(free(1)).toBeChecked();
      await expectLocked(page, price(0));
      await lines.nth(0).locator('[name="qty"]').focus();
      await page.keyboard.press("Tab");                                       // passes over the price
      await expect(free(0)).toBeFocused();
      await free(1).uncheck();                                                // both paid: the rows stay, so a slip can be undone
      await expect(total).toHaveText("₱3,300.00");
      await product(1).focus();
      await product(1).blur();
      await page.waitForTimeout(100);
      await expect(lines).toHaveCount(2);
      await free(0).check();
      await expect(total).toHaveText("₱300.00");
      await free(1).check();
      await expect(lines).toHaveCount(2);                                     // saved as one row
      await expect(total).toHaveText("₱0.00");
      await expect(price(0)).toHaveJSProperty("readOnly", true);
      await page.getByRole("button", { name: "Save changes" }).click();
      await expect(page.locator("main > .flash")).toContainText("Order updated.");
      await expect(page.locator(".sums")).toHaveText(/11 × Gulaman\s*FREE/);
      deliver(name);                                                          // and then it is in the analytics
      await page.goto("/analytics?year=2027&month=5");
      const given = page.locator("#free");
      await expect(given.locator("tbody tr")).toHaveText([new RegExp(`05/10/2027\\s*${name}\\s*11 × Gulaman`)]);
      await checkPage(page, info, "admin-analytics-free");
      await given.getByRole("link", { name }).click();
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(name);
    } finally {
      tidyUp(name);
    }
  });

  test("a product that is always free comes ticked, and choosing another one unticks it", async ({ page }, info) => {
    const cups = `Cups ${info.project.name}`;
    sql(`INSERT INTO products (name, price) VALUES ('${cups}', 0)`);
    try {
      await page.goto("/orders/new");
      const row = page.locator(".line"), free = row.getByRole("checkbox", { name: "Free" }), price = row.locator('[name="price"]');
      await row.locator("select").selectOption({ label: cups });
      await expect(free).toBeChecked();
      await expect(price).toHaveValue("0.00");
      await row.locator("select").selectOption({ label: "Gulaman" });
      await expect(free).not.toBeChecked();
      await expect(price).toHaveValue("300.00");
      await page.goto("/orders/1/edit");                                      // when editing it can't get a price
      await page.getByRole("button", { name: /add another product/i }).click();
      await row.last().locator("select").selectOption({ label: cups });
      await expect(row.last().getByRole("checkbox")).toBeChecked();
      await expect(row.last().getByRole("checkbox")).toBeDisabled();
      await expect(row.last().getByRole("checkbox")).toHaveCSS("cursor", "not-allowed");
      await row.last().locator("select").selectOption({ label: "Sago (summer only)" });
      await expect(row.last().getByRole("checkbox")).toBeEnabled();
      await expect(row.last().locator('[name="price"]')).toHaveValue("80.00");
    } finally {
      sql(`DELETE FROM products WHERE name = '${cups}'`);
    }
  });

  test("the same product again adds to its quantity", async ({ page }) => {
    await page.goto("/orders/new");
    const lines = page.locator(".line"), product = (i: number) => lines.nth(i).locator("select"), qty = (i: number) => lines.nth(i).locator('[name="qty"]');
    const more = page.getByRole("button", { name: /add another product/i });
    await product(0).selectOption({ label: "Gulaman" });
    await more.click();
    await qty(1).fill("2");
    await product(1).selectOption({ label: "Gulaman" });
    await expect(lines).toHaveCount(1);
    await expect(qty(0)).toHaveValue("3");
    await expect(page.locator("#merged")).toHaveText("Gulaman was already in the order. Its quantity is now 3. To give one away as well, tick Free on a new row before choosing the product.");
    await expect(page.locator("#sum-total")).toHaveText("₱900.00");
    await more.click();                                                          // keyboard: passing Gulaman is not choosing it
    await product(1).focus();
    await page.keyboard.press("ArrowDown");
    await expect(product(1)).toHaveValue("1");
    await page.waitForTimeout(100);
    await expect(lines).toHaveCount(2);
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("Tab");
    await expect(lines).toHaveCount(2);
    await expect(product(1)).toHaveValue("2");
    await product(1).focus();
    await page.keyboard.press("ArrowUp");
    await page.keyboard.press("Tab");
    await expect(lines).toHaveCount(1);
    await expect(qty(0)).toHaveValue("4");
    await expect(qty(0)).toBeFocused();
  });

  test("delete and restore a product", async ({ page }, info) => {
    const name = "Sago (summer only)", box = page.getByRole("group", { name });
    await page.goto("/products");
    await box.getByLabel("Price").fill("80");
    await box.getByLabel("Price").press("Enter");                                  // Enter saves; it must never delete
    await expect(page.locator("main > .flash")).toContainText("Products saved.");
    await box.getByRole("button", { name: `Delete ${name}` }).click();
    await checkPage(page, info, "admin-question", { fullPage: false });
    expect(await answer(page, false)).toContain(`Delete ${name}?`);
    await expect(box).toBeVisible();
    await box.getByRole("button", { name: `Delete ${name}` }).dblclick();          // a double tap must not say yes
    await expect(page.getByRole("alertdialog")).toBeVisible();
    await answer(page, true);
    await expect(page.locator("main > .flash")).toContainText(`${name} deleted.`);
    await expect(box).toHaveCount(0);
    await page.getByRole("button", { name: `Restore ${name}` }).click();
    await expect(box.getByLabel("Price")).toHaveValue("80.00");
  });

  test("double-clicking Save in the modal saves once", async ({ page }) => {
    await create(page);
    await openEdit(page);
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
    await expect(modal(page).getByRole("heading", { level: 1 })).toHaveText(NAME);
    await modal(page).getByRole("link", { name: "Edit" }).press("Enter");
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
    for (const [qty, offline] of [["7", true], ["8", false]] as const) {
      await page.goto(url);
      await openEdit(page);
      await modal(page).locator('[name="qty"]').fill(qty);
      await page.route("**/orders/*/edit", async route => {
        if (route.request().method() !== "POST") return route.continue();
        await new Promise(r => setTimeout(r, 1000));
        await (offline ? route.abort() : route.continue());
      });
      await save(page).click();
      await expect(modal(page).getByRole("button", { name: "Saving…" })).toBeVisible();
      await page.keyboard.press("Escape");
      await ben.locator("td").nth(3).click();
      await expect(modal(page).getByRole("heading", { level: 1 })).toHaveText("Ben Santos");
      if (offline) await expect(modal(page).locator(".flash")).toContainText(`Not saved: your changes to the order of ${NAME}.`);
      else await page.waitForTimeout(1500);
      await modal(page).getByRole("button", { name: "Close" }).click();
      if (offline) await expect(page.locator("main > .flash")).toContainText("Not saved");
      else await expect(row(page)).toContainText("₱800.00");                       // the list catches up
      await page.unroute("**/orders/*/edit");
    }
  });

  test("closed while saving: a refused save opens the modal again", async ({ page }) => {
    await create(page);
    await openEdit(page);
    await modal(page).locator('[name="down_payment"]').fill("5000");
    await skipChecks(page);
    await slowSaves(page);
    await save(page).click();
    await page.keyboard.press("Escape");
    await expect(modal(page)).toBeHidden();
    await expect(modal(page).locator(".flash")).toBeVisible();
    await expect(modal(page).locator('[name="down_payment"]')).toHaveValue("5000");
    await skipChecks(page);
    await expect(modal(page)).not.toHaveAttribute("aria-busy");
  });

  test("two people edit the same order: the second is told", async ({ page }) => {
    await create(page);
    const href = (await row(page).getByRole("link").getAttribute("href"))!;
    await openEdit(page);
    await modal(page).locator('[name="note"]').fill("my note");
    await page.request.post(href + "/edit", { form: { customer_name: NAME, contact: "09171234567", address: "New street", status: "pending",
      order_date: "2027-02-12", product_id: 1, qty: 1, price: 100, delivery_fee: 0, down_payment: 0 } });
    await save(page).click();
    await expect(modal(page).locator(".flash")).toContainText("someone else changed this order");
    await expect(modal(page).locator(".flash")).toContainText("Delivery address: New street");
    await expect(modal(page).locator('[name="note"]')).toHaveValue("my note");
    await modal(page).locator('[name="address"]').fill("New street");
    await save(page).click();
    await expect(page.locator("main > .flash")).toContainText("Order updated.");
  });

  test("the mouse wheel never changes a number", async ({ page }) => {
    await create(page);
    await openEdit(page);
    for (const [name, value] of [["qty", "10"], ["delivery_fee", "20"], ["down_payment", "50"]]) {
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
    await openEdit(page);
    await modal(page).locator('[name="qty"]').fill("9");
    const cookies = await context.cookies();
    await context.clearCookies();
    await save(page).click();
    await expect(modal(page).locator(".flash")).toContainText("your login has ended");
    await expect(modal(page).getByRole("link", { name: "Log in again" })).toHaveAttribute("target", "_blank");
    await expect(modal(page).locator('[name="qty"]')).toHaveValue("9");
    const other = await browser.newContext({ storageState: AUTH.admin });
    expect(await (await other.request.get(href)).text()).not.toContain("900.00");
    await other.close();
    await context.addCookies(cookies);                          // logged in again: the same save works
    await save(page).click();
    await expect(row(page)).toContainText("₱900.00");
  });

  test("saving as delivered asks first, and after that the order is final", async ({ page }, info) => {
    const name = `Final ${test.info().project.name}`;
    await create(page, name);
    await page.goto(`/orders?q=${encodeURIComponent(name)}`);
    const open = async () => {
      await page.locator("[data-order]").first().locator("td").nth(3).click();
      await expect(modal(page).locator(".card")).toBeVisible();
    };
    await open();
    await modal(page).getByRole("link", { name: "Edit" }).click();
    const status = modal(page).locator('[name="status"]');
    await status.selectOption("delivered");
    await save(page).click();
    expect(await answer(page, false)).toContain("Save this order as delivered? It can't be edited or cancelled after that.");
    await expect(status).toHaveValue("delivered");                                  // still open, nothing sent
    await status.selectOption("confirmed");                                         // another status: no question
    await save(page).click();
    await expect(page.locator("main > .flash")).toContainText("order marked as processing.");
    await open();
    await modal(page).getByRole("link", { name: "Edit" }).click();
    await status.selectOption("delivered");
    await save(page).click();
    await answer(page, true);
    await expect(page.locator("main > .flash")).toContainText("order marked as delivered.");
    await open();
    await expect(modal(page)).toContainText("Delivered orders can't be edited or cancelled.");
    await expect(modal(page).getByRole("link", { name: "Edit" })).toHaveCount(0);
    await expect(modal(page).getByRole("button")).toHaveText(["×"]);
    await checkPage(page, info, "admin-modal-delivered", { fullPage: false, mask: MASK });
  });

  test("delivered by someone else while the form is open: refused, and said", async ({ page, browser }) => {
    const name = `Raced ${test.info().project.name}`;
    await create(page, name);
    await page.goto(`/orders?q=${encodeURIComponent(name)}`);
    const id = (await page.locator("[data-order] a").getAttribute("href"))!.match(/\d+/)![0];
    await page.locator("[data-order]").first().locator("td").nth(3).click();
    await modal(page).getByRole("link", { name: "Edit" }).click();
    await modal(page).locator('[name="note"]').fill("too late");
    const viewer = await browser.newContext({ storageState: AUTH.viewer });
    for (const to of ["confirmed", "delivered"]) await viewer.request.post(`/orders/${id}/status`, { form: { to } });
    await viewer.close();
    await save(page).click();
    await expect(page.locator("main > .flash")).toContainText("this order is delivered, so it can't be edited or cancelled.");
    await page.goto(`/orders/${id}`);
    await expect(page.locator("main")).not.toContainText("too late");
  });

  test("hostile text in the modal never runs", async ({ page }) => {
    let ran = false;
    page.on("dialog", d => { ran = true; void d.dismiss(); });
    const text = `${NAME} "><img src=x onerror=alert(1)><script>alert(1)</script>`;
    await create(page, text);
    await openEdit(page);
    await expect(modal(page).locator('[name="customer_name"]')).toHaveValue(text);
    await modal(page).locator('[name="down_payment"]').fill("5000");           // shown again after a mistake
    await skipChecks(page);
    await save(page).click();
    await expect(modal(page).locator(".flash")).toBeVisible();
    await expect(page.locator('img[src="x"], main script')).toHaveCount(0);
    expect(ran).toBe(false);
  });

  test("phone: after a save the list is still where it was", async ({ page }) => {
    test.skip(page.viewportSize()!.width > 600, "phone only");
    await createMany(page.request);
    await page.goto(LIST);
    const box = page.locator(".listbox"), top = () => box.evaluate(e => e.scrollTop);
    await page.locator("[data-order]").last().scrollIntoViewIfNeeded();
    const before = await top();
    expect(before).toBeGreaterThan(100);
    await page.locator("[data-order] td").last().click();
    await modal(page).getByRole("link", { name: "Edit" }).click();
    await save(page).click();
    await expect(page.locator("main > .flash")).toContainText("Order updated.");
    expect(await top()).toBe(before);
  });

  test("a browser without dialogs opens the order's own page", async ({ page }) => {
    await page.addInitScript(() => { delete (HTMLDialogElement.prototype as any).showModal; });
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    await page.getByRole("link", { name: "Ana Reyes" }).click();
    await expect(page).toHaveURL(/\/orders\/1$/);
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
  test.use({ storageState: AUTH.viewer });

  test("reads an order in the modal, and can only mark it as the next step", async ({ page }, info) => {
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    await page.locator("[data-order]", { hasText: "Ana Reyes" }).locator("td").nth(3).click();
    await expect(modal(page)).toContainText("Gate code 1234");
    await expect(modal(page).locator("input, select, textarea")).toHaveCount(0);
    await expect(modal(page).getByRole("button")).toHaveText(["×", "Mark as delivered"]);
    await expect(modal(page).getByRole("link")).toHaveCount(0);
    await checkPage(page, info, "viewer-modal", { mask: MASK, fullPage: false });
  });

  test("marks an order processing, then delivered, asking first", async ({ page, browser }) => {
    const admin = await browser.newContext({ storageState: AUTH.admin });
    const name = `Steps ${test.info().project.name}`;
    await admin.request.post("/orders/new", { form: { customer_name: name, contact: "09171234567", order_date: "2027-02-20",
      product_id: 1, qty: 1, price: 300, delivery_fee: 0, down_payment: 0 } });
    await page.goto(`/orders?q=${encodeURIComponent(name)}`);
    const row = page.locator("[data-order]"), id = (await row.locator("a").getAttribute("href"))!.match(/\d+/)![0];
    try {
      await row.locator("td").nth(3).click();
      await modal(page).getByRole("button", { name: "Mark as processing" }).click();
      await answer(page, false);
      await expect(modal(page)).toContainText(/pending/i);
      await modal(page).getByRole("button", { name: "Mark as processing" }).click();
      await answer(page, true);
      await expect(page.locator("main > .flash")).toContainText("order marked as processing.");
      await expect(row).toContainText(/processing/i);
      await page.goto(`/orders/${id}`);                                            // and on the order's own page
      await page.getByRole("button", { name: "Mark as delivered" }).click();
      await answer(page, true);
      await expect(page.locator("main > .flash")).toContainText("order marked as delivered.");
      await expect(page.getByRole("button", { name: /mark as/i })).toHaveCount(0);
    } finally {
      tidyUp(name);
      await admin.close();
    }
  });

  test("an old screen cannot repeat a step: the modal says so", async ({ page, browser }) => {
    const admin = await browser.newContext({ storageState: AUTH.admin });
    const name = `Stale ${test.info().project.name}`;
    await admin.request.post("/orders/new", { form: { customer_name: name, contact: "09171234567", order_date: "2027-02-21",
      product_id: 1, qty: 1, price: 300, delivery_fee: 0, down_payment: 0 } });
    await page.goto(`/orders?q=${encodeURIComponent(name)}`);
    const id = (await page.locator("[data-order] a").getAttribute("href"))!.match(/\d+/)![0];
    try {
      await page.locator("[data-order] td").nth(3).click();
      await expect(modal(page).getByRole("button", { name: "Mark as processing" })).toBeVisible();
      await admin.request.post(`/orders/${id}/status`, { form: { to: "confirmed" } });
      await modal(page).getByRole("button", { name: "Mark as processing" }).click();
      await answer(page, true);
      await expect(modal(page)).toContainText("Not changed: this order is already processing.");
      await expect(modal(page).getByRole("button", { name: "Mark as delivered" })).toBeVisible();
    } finally {
      tidyUp(name);
      await admin.close();
    }
  });

  test("phone: the orders scroll in their own box", async ({ page, browser }) => {
    test.skip(page.viewportSize()!.width > 600, "phone only");
    const admin = await browser.newContext({ storageState: AUTH.admin });
    await createMany(admin.request);
    await admin.close();
    await page.goto(LIST);
    const box = page.locator(".listbox");
    const size = await box.evaluate(e => ({ box: e.clientHeight, all: e.scrollHeight, screen: innerHeight }));
    expect(size.all).toBeGreaterThan(size.box);
    expect(size.box).toBeLessThan(size.screen);
    await box.hover();
    await page.mouse.wheel(0, 300);
    await expect.poll(() => box.evaluate(e => e.scrollTop)).toBeGreaterThan(100);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    tidyUp(NAME);
  });
});
