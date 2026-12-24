// What someone would try by hand before launch: double clicks, stale tabs, expired sessions,
// Back after logout, hostile text. Orders made here are tidied up again (other specs compare screenshots).
import { test, expect, type Page } from "@playwright/test";
import { AUTH, fillOrder, login, skipChecks, tidyUp } from "./helpers";

const SAVE = 'form.order button[type="submit"]';
const NAME = "Abuse check";

const ids = async (page: Page) => {
  const html = await (await page.request.get(`/orders?q=${encodeURIComponent(NAME)}`)).text();
  return [...new Set([...html.matchAll(/\/orders\/(\d+)/g)].map(m => m[1]))];
};
async function fillNew(page: Page, name = NAME) {
  await page.goto("/orders/new?date=2027-02-10");
  await fillOrder(page, name, "100");
}
async function create(page: Page, name = NAME) {
  await fillNew(page, name);
  await page.click(SAVE);
  await expect(page).toHaveURL(/\/calendar\?day=/);
  return (await ids(page))[0];
}

test.describe("admin", () => {
  test.use({ storageState: AUTH.admin });
  test.afterEach(async ({ browser }) => {
    const ctx = await browser.newContext({ storageState: AUTH.admin });
    const page = await ctx.newPage();
    tidyUp(NAME);
    expect(await ids(page)).toEqual([]);
    await ctx.close();
  });

  test("double-clicking Save adds one order", async ({ page }) => {
    await fillNew(page);
    // The server saves at once but its answer arrives late, as on a slow connection.
    await page.route("**/orders/new*", async route => {
      if (route.request().method() !== "POST") return route.continue();
      const response = await route.fetch({ maxRedirects: 0 });
      await new Promise(r => setTimeout(r, 1000));
      await route.fulfill({ response }).catch(() => {});        // a second click cancels the first request
    });
    // Raw mouse clicks: locator.click() waits for the first save to finish, so it never double-clicks.
    await page.locator(SAVE).scrollIntoViewIfNeeded();
    const b = (await page.locator(SAVE).boundingBox())!;
    for (let i = 0; i < 2; i++) {
      await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
      await page.waitForTimeout(300);
    }
    await page.waitForTimeout(2000);
    expect(await ids(page)).toHaveLength(1);
  });

  test("a new order on a slow or lost connection: says Saving, keeps the form, and is added once", async ({ page, context }) => {
    await fillNew(page);
    await page.fill('[name="note"]', "gate 4");
    let lost = true;
    await page.route("**/orders/new*", async route => {
      if (route.request().method() !== "POST" || !lost) return route.continue();
      await route.fetch({ maxRedirects: 0 });                    // it is saved, but the answer gets lost
      await new Promise(r => setTimeout(r, 500));
      await route.abort();
    });
    await page.click(SAVE);
    await expect(page.locator(SAVE)).toHaveText("Saving…");
    await expect(page.locator("main > .flash")).toContainText("Not saved: no connection. Try again.");
    await expect(page.locator(SAVE)).toHaveText("Add order");
    await expect(page.locator('[name="note"]')).toHaveValue("gate 4");
    lost = false;
    await context.setOffline(true);
    await page.click(SAVE);
    await expect(page.locator(SAVE)).toHaveText("Add order");
    await expect(page.locator('[name="note"]')).toHaveValue("gate 4");
    await context.setOffline(false);
    await page.click(SAVE);
    await expect(page.locator("main > .flash")).toContainText("This order was already added.");
    expect(await ids(page)).toHaveLength(1);
  });

  test("a mistake in a new order is shown and the form still works", async ({ page }) => {
    await fillNew(page);
    await page.fill('[name="down_payment"]', "5000");
    await skipChecks(page);
    await page.click(SAVE);
    await expect(page.locator("main > .flash")).toContainText("Down payment is more than price + delivery fee.");
    await page.fill('[name="down_payment"]', "20");
    await expect(page.locator("#sum-total")).toHaveText("₱80.00");
    await page.click(SAVE);
    await expect(page.locator("main > .flash")).toContainText("Order added.");
    expect(await ids(page)).toHaveLength(1);
  });

  test("saving an order cancelled in another tab does not bring it back", async ({ page }) => {
    const id = await create(page);
    await page.goto(`/orders/${id}/edit`);
    await page.request.post(`/orders/${id}/cancel`, { form: { cancel_reason: "They backed out" } });
    const [res] = await Promise.all([page.waitForResponse(r => r.request().method() === "POST"), page.click(SAVE)]);
    expect(res.status()).toBe(409);
    await expect(page.locator("main > .flash.bad")).toContainText("someone else cancelled this order");
    await expect(page.getByLabel("Reason")).toHaveValue("They backed out");
    await page.goto(`/orders/${id}`);
    await expect(page.locator("main")).toContainText("They backed out");
  });

  test("saving after the session is gone says so, keeps the form, and changes nothing", async ({ page, context, browser }) => {
    const id = await create(page);
    await page.goto(`/orders/${id}/edit`);
    await page.fill('[name="qty"]', "9");
    await context.clearCookies();
    await page.click(SAVE);
    await expect(page.locator("main > .flash")).toContainText("your login has ended");
    await expect(page.locator('[name="qty"]')).toHaveValue("9");
    const other = await browser.newContext({ storageState: AUTH.admin });
    expect(await (await other.request.get(`/orders/${id}`)).text()).not.toContain("900.00");
    await other.close();
  });

  test("hostile text never runs", async ({ page }) => {
    let ran = false;
    page.on("dialog", d => { ran = true; void d.dismiss(); });
    const text = `${NAME} "><img src=x onerror=alert(1)><script>alert(1)</script>`;
    const id = await create(page, text);
    for (const url of ["/orders?from=2027-02-10&to=2027-02-10", `/orders/${id}`, `/orders/${id}/edit`]) {
      await page.goto(url);
      await expect(page.locator('img[src="x"]'), url).toHaveCount(0);
    }
    expect(ran).toBe(false);
  });

  test("Back after logout does not show the order", async ({ page, context }) => {
    await context.clearCookies();                              // a login of its own: logging out ends it for good
    await login(page, "admin");
    const id = await create(page);
    await page.goto(`/orders/${id}`);
    await page.getByRole("button", { name: /logout/i }).click();
    await expect(page).toHaveURL(/\/login/);
    await page.goBack();                                       // no reload: what the person actually sees
    await expect(page.locator("body")).not.toContainText(NAME);
  });
});
