// Accounts and the activity log. The accounts are made in gulaman.setup.ts; what changes here is put back.
import { test, expect } from "@playwright/test";
import { answer, AUTH, checkPage, tidyUp } from "./helpers";

const ANA = "ana.cruz", PW = `e2e-${ANA}-pass`;
test.use({ storageState: AUTH.admin });

test("a person logs in with their own account; turning it off or a new password logs them out", async ({ page, browser }, info) => {
  const context = await browser.newContext({ storageState: { cookies: [], origins: [] } }), ana = await context.newPage();
  const login = async (pw: string) => {
    await ana.goto("/login");
    await ana.getByLabel("Username").fill("Ana.Cruz");                              // phones like capitals
    await ana.getByLabel("Password", { exact: true }).fill(pw);
    await ana.getByRole("button", { name: "Log in" }).click();
  };
  const card = page.getByRole("region", { name: ANA });
  const setPassword = async (pw: string) => {
    await card.getByText("New password", { exact: true }).click();
    await card.getByRole("textbox").fill(pw);
    if (pw !== PW) await checkPage(page, info, "admin-accounts-password", { mask: [".made"] });
    await card.getByRole("button", { name: "Save password" }).click();
    await expect(page.locator("main > .flash")).toContainText(`New password set for ${ANA}.`);
  };
  await login(PW);
  await expect(ana).toHaveURL(/calendar/);
  await expect(ana.locator("header")).toContainText(`${ANA} (viewer)`);
  await expect(ana.getByRole("link", { name: "Accounts" })).toHaveCount(0);

  await page.goto("/accounts");
  await card.getByRole("button", { name: "Turn off" }).click();
  await answer(page, false);
  await ana.goto("/orders");
  await expect(ana).toHaveURL(/orders/);                                            // "no" changed nothing
  await card.getByRole("button", { name: "Turn off" }).click();
  await answer(page, true);
  await expect(card).toContainText("Turned off");
  await ana.goto("/orders");
  await expect(ana).toHaveURL(/login/);
  await login(PW);
  await expect(ana.locator("main")).toContainText("Wrong username or password.");
  await card.getByRole("button", { name: "Turn on" }).click();
  await login(PW);
  await expect(ana).toHaveURL(/calendar/);

  await setPassword("another-long-one-5");
  await ana.goto("/orders");
  await expect(ana).toHaveURL(/login/);
  await login("another-long-one-5");
  await expect(ana).toHaveURL(/calendar/);
  await setPassword(PW);
  await context.close();
});

test("refused accounts keep what was typed, except the password", async ({ page }) => {
  await page.goto("/accounts");
  await page.getByLabel("Username").fill("Admin");
  await page.locator(".newaccount").getByLabel("Password").fill("long-enough-5");
  await page.getByLabel("Role").selectOption("admin");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.locator("main > .flash")).toContainText("There is already an account called admin.");
  await expect(page.getByLabel("Username")).toHaveValue("admin");
  await expect(page.getByLabel("Role")).toHaveValue("admin");
  await expect(page.locator(".newaccount").getByLabel("Password")).toHaveValue("");
});

test("activity: says who changed what, and an order opens in the modal", async ({ page }) => {
  const name = `Log ${test.info().project.name}`;
  await page.request.post("/orders/new", { form: { customer_name: name, contact: "09171234567", order_date: "2027-02-22",
    product_id: 1, qty: 1, price: 300, delivery_fee: 0, down_payment: 0 } });
  await page.goto("/activity");
  const first = page.locator(".activity > li").first(), modal = page.locator("#order-modal");
  await expect(first).toContainText(/admin created order\s+#\d+/);
  await expect(first).toContainText(`Customer: ${name}`);
  await first.getByRole("link").click();
  await expect(modal.getByRole("heading", { level: 1 })).toHaveText(name);
  await expect(modal).toContainText("by admin");
  await modal.getByRole("link", { name: "Edit" }).click();
  await modal.locator('[name="delivery_fee"]').fill("50");
  await modal.getByRole("button", { name: "Save changes" }).click();
  await expect(first).toContainText("Delivery fee: ₱0.00 → ₱50.00");
  await first.getByRole("link").click();
  await modal.getByRole("link", { name: "See all changes to this order" }).click();
  await expect(page.locator(".activity > li")).toHaveCount(2);
  await page.locator(".activity a").first().click();
  await modal.getByRole("link", { name: "Edit" }).click();
  await modal.getByLabel("Status").selectOption("cancelled");
  await modal.getByLabel("Reason").fill("Wrong day");
  await modal.getByRole("button", { name: "Save changes" }).click();
  await expect(first).toContainText("admin cancelled order");
  await expect(first).toContainText("Reason: empty → Wrong day");
  tidyUp(name);
});
