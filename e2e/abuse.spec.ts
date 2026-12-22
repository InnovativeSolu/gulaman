// What someone would try by hand before launch: double clicks, stale tabs, expired sessions,
// Back after logout, hostile text. Orders made here are deleted again (other specs compare screenshots).
import { test, expect, type Page } from "@playwright/test";

const SAVE = 'form:has([name="items"]) button[type="submit"]';
const NAME = "Abuse check";

const ids = async (page: Page) => {
  const html = await (await page.request.get(`/orders?q=${encodeURIComponent(NAME)}`)).text();
  return [...new Set([...html.matchAll(/\/orders\/(\d+)/g)].map(m => m[1]))];
};
async function fillNew(page: Page, name = NAME) {
  await page.goto("/orders/new?date=2027-02-10");
  await page.fill('[name="customer_name"]', name);
  await page.fill('[name="items"]', "1 tray");
  await page.fill('[name="total"]', "100");
}
async function create(page: Page, name = NAME) {
  await fillNew(page, name);
  await page.click(SAVE);
  await expect(page).toHaveURL(/\/orders$/);
  return (await ids(page))[0];
}

test.describe("admin", () => {
  test.use({ storageState: ".auth-admin.json" });
  test.afterEach(async ({ browser }) => {
    const ctx = await browser.newContext({ storageState: ".auth-admin.json" });
    const page = await ctx.newPage();
    for (const id of await ids(page)) await page.request.post(`/orders/${id}/delete`);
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

  test("saving an order deleted in another tab does not bring it back", async ({ page }) => {
    const id = await create(page);
    await page.goto(`/orders/${id}/edit`);
    await page.request.post(`/orders/${id}/delete`);
    const [res] = await Promise.all([page.waitForResponse(r => r.request().method() === "POST"), page.click(SAVE)]);
    expect(res.status()).toBe(404);
    expect(await ids(page)).toEqual([]);
  });

  test("saving after the session is gone goes to login and changes nothing", async ({ page, context, browser }) => {
    const id = await create(page);
    await page.goto(`/orders/${id}/edit`);
    await page.fill('[name="total"]', "999");
    await context.clearCookies();
    await page.click(SAVE);
    await expect(page).toHaveURL(/\/login/);
    const other = await browser.newContext({ storageState: ".auth-admin.json" });
    expect(await (await other.request.get(`/orders/${id}`)).text()).not.toContain("999.00");
    await other.close();
  });

  test("hostile text never runs", async ({ page }) => {
    let ran = false;
    page.on("dialog", d => { ran = true; void d.dismiss(); });
    const text = `${NAME} "><img src=x onerror=alert(1)><script>alert(1)</script>`;
    const id = await create(page, text);
    for (const url of ["/orders?date=2027-02-10", `/orders/${id}`, `/orders/${id}/edit`]) {
      await page.goto(url);
      await expect(page.locator('img[src="x"]'), url).toHaveCount(0);
    }
    expect(ran).toBe(false);
  });

  test("Back after logout does not show the order", async ({ page }) => {
    const id = await create(page);
    await page.goto(`/orders/${id}`);
    await page.getByRole("button", { name: /logout/i }).click();
    await expect(page).toHaveURL(/\/login/);
    await page.goBack();                                       // no reload: what the person actually sees
    await expect(page.locator("body")).not.toContainText(NAME);
  });
});
