// Every page, as every role, checked by checkPage(): no sideways scroll, accessibility,
// tap targets, a screenshot to look at, and the approved baseline. Plus role/flow checks.
import { test, expect } from "@playwright/test";
import { checkPage, fillOrder } from "./helpers";

const JAN = "/calendar?year=2027&month=1";
const MASK = ["dd.muted"];                        // "Created" timestamp changes every run

test.describe("logged out", () => {
  test("login page and wrong password", async ({ page }, info) => {
    await page.goto("/login");
    await checkPage(page, info, "login");
    await page.fill('input[name="username"]', "admin");
    await page.fill('input[name="password"]', "wrong-password");
    await page.click('button[type="submit"]');
    await expect(page.locator("body")).toContainText(/wrong username or password/i);
    await checkPage(page, info, "login-error");
  });
  test("pages redirect to login", async ({ page }) => {
    for (const url of [JAN, "/orders", "/orders/1", "/orders/new", "/products"]) {
      await page.goto(url);
      await expect(page, url).toHaveURL(/\/login/);
    }
  });
});

test.describe("admin", () => {
  test.use({ storageState: ".auth-admin.json" });

  test("calendar, lists, detail, forms", async ({ page }, info) => {
    await page.goto(JAN);                                      await checkPage(page, info, "admin-calendar");
    await page.goto("/orders");                                await checkPage(page, info, "admin-orders-upcoming");
    await page.goto("/orders?when=past");                      await checkPage(page, info, "admin-orders-past-empty");
    await page.goto("/orders?q=nobody-matches-this");          await checkPage(page, info, "admin-search-empty");
    await page.goto("/orders?date=2027-01-08");                await checkPage(page, info, "admin-orders-day");
    await page.goto("/orders?q=Carla");
    await page.getByRole("link", { name: /Carla/ }).first().click();
    await expect(page).toHaveURL(/\/orders\/\d+$/);            await checkPage(page, info, "admin-detail-long", { mask: MASK });
    await page.goto("/orders/1/edit");                         await checkPage(page, info, "admin-edit-form");
    await page.goto("/orders/new?date=2027-01-15");            await checkPage(page, info, "admin-new-form");
    await page.fill('[name="customer_name"]', "Test");
    await page.selectOption('[name="product_id"]', { label: "Gulaman" });
    await page.locator('[name="price"]').evaluate((e: HTMLInputElement) => { e.value = "-5"; });
    await page.locator('[name="contact"]').evaluate((e: HTMLInputElement) => {           // test the SERVER rule:
      e.removeAttribute("pattern"); e.value = "call me maybe"; });                       // set past the typing filter
    await page.locator('form.order').evaluate((f: HTMLFormElement) => f.noValidate = true);
    await page.click('form.order button[type="submit"]');
    await expect(page.locator("body")).toContainText(/contact number must be an 11-digit mobile number/i);
    await expect(page.locator("body")).toContainText(/price of gulaman must be a number/i);
    await checkPage(page, info, "admin-form-errors");
    await page.goto("/products");                              await checkPage(page, info, "admin-products");
    await page.goto("/orders/999999");
    expect((await page.request.get("/orders/999999")).status()).toBe(404);
  });

  test("contact number keeps digits and spaces them while typing", async ({ page }) => {
    await page.goto("/orders/new");
    const contact = page.locator('[name="contact"]');
    await contact.pressSequentially("hello +63 (9a17) 123-4567x");
    await expect(contact).toHaveValue("0917 123 4567");
    await contact.fill("09174567");
    await expect(contact).toHaveValue("0917 456 7");
    await contact.evaluate((e: HTMLInputElement) => e.setSelectionRange(5, 5));
    await contact.pressSequentially("1b23");                   // the cursor stays put when fixing the middle
    await expect(contact).toHaveValue("0917 123 4567");
  });

  test("money fields ignore letters and signs while typing", async ({ page }) => {
    await page.goto("/orders/new");
    for (const name of ["price", "delivery_fee", "down_payment"]) {
      const field = page.locator(`[name="${name}"]`);
      await field.pressSequentially("-1e5a00.5+0");
      await expect(field, name).toHaveValue("1500.50");
    }
  });

  test("product rows: price fills in, total follows, saved the same", async ({ page }) => {
    const total = page.locator("#sum-total"), price = page.locator("#sum-price");
    const name = `Rows ${test.info().project.name}`;
    await page.goto("/orders/new?date=2027-01-15");
    await expect(page.locator('[name="product_id"] option')).toHaveText(["Choose a product", "Gulaman", "Leche flan"]);   // not the hidden one
    await fillOrder(page, name, "300");
    await page.selectOption('[name="product_id"]', { label: "Leche flan" });
    await expect(page.locator('[name="price"]')).toHaveValue("600.00");
    await page.fill('[name="qty"]', "2");
    await page.getByRole("button", { name: /add another product/i }).click();
    await page.locator('[name="product_id"]').nth(1).selectOption({ label: "Gulaman" });
    await page.locator('[name="price"]').nth(1).fill("0.10");
    await page.locator('[name="qty"]').nth(1).fill("3");
    await page.fill('[name="delivery_fee"]', "50");
    await page.fill('[name="down_payment"]', "200");
    await expect(price).toHaveText("₱1,200.30");
    await expect(total).toHaveText("₱1,050.30");
    await page.getByRole("button", { name: /add another product/i }).click();
    await page.getByRole("button", { name: /remove this product/i }).last().click();
    await expect(page.locator(".line")).toHaveCount(2);
    await page.click('form.order button[type="submit"]');
    await page.getByRole("link", { name }).first().click();
    await expect(page.locator("dl")).toContainText("₱1,200.30");
    await expect(page.locator("dd.bal")).toHaveText("₱1,050.30");              // the server's own sum
    page.once("dialog", d => d.accept());
    await page.getByRole("button", { name: /delete/i }).click();
    await expect(page.locator("body")).toContainText("Order deleted.");
  });

  test("create, edit, delete an order", async ({ page }) => {
    const name = `Flow ${test.info().project.name}`;
    await page.goto("/orders/new?date=2027-01-15");
    await fillOrder(page, name, "100");
    await page.click('form.order button[type="submit"]');
    await expect(page).toHaveURL(/\/orders/);                 // back on the list after saving
    await page.getByRole("link", { name }).first().click();
    await expect(page).toHaveURL(/\/orders\/\d+$/);
    await page.getByRole("link", { name: /edit/i }).click();
    await page.fill('[name="price"]', "250");
    await page.click('form.order button[type="submit"]');
    await expect(page.locator("body")).toContainText("250.00");
    page.once("dialog", d => d.accept());                      // the delete confirmation
    await page.getByRole("button", { name: /delete/i }).click();
    await expect(page.locator("body")).not.toContainText(name);
  });
});

test.describe("viewer", () => {
  test.use({ storageState: ".auth-viewer.json" });

  test("read-only pages and no write access", async ({ page }, info) => {
    await page.goto(JAN);                                      await checkPage(page, info, "viewer-calendar");
    await page.goto("/orders");                                await checkPage(page, info, "viewer-orders");
    await page.getByRole("link", { name: "Ana Reyes" }).first().click();         await checkPage(page, info, "viewer-detail", { mask: MASK });
    for (const label of [/edit/i, /delete/i, /new order|add order/i, /products/i])
      await expect(page.getByRole("link", { name: label }).or(page.getByRole("button", { name: label }))).toHaveCount(0);
    expect((await page.request.get("/orders/new")).status()).toBe(403);
    expect((await page.request.get("/products")).status()).toBe(403);
    expect((await page.request.post("/orders/1/delete")).status()).toBe(403);
  });

  test("logout, then Back does not show orders", async ({ page }) => {
    await page.goto("/orders");
    await page.getByRole("button", { name: /logout/i }).click();
    await expect(page).toHaveURL(/\/login/);
    await page.goBack();
    await page.reload();
    await expect(page).toHaveURL(/\/login/);
  });
});
