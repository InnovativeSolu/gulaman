// Runs once before the page checks: log in as each role (saved sessions) and create sample
// orders through the real form. Orders are in January 2027 so calendar screenshots are stable.
import { test as setup, expect } from "@playwright/test";

const ADMIN = { username: "admin", password: "e2e-admin-pass" };
const VIEWER = { username: "viewer", password: "e2e-viewer-pass" };

async function login(page, who, file) {
  await page.goto("/login");
  await page.fill('input[name="username"]', who.username);
  await page.fill('input[name="password"]', who.password);
  await page.click('button[type="submit"]');
  await expect(page).toHaveURL(/calendar/);
  await page.context().storageState({ path: file });
}

setup("log in and seed orders", async ({ browser }) => {
  const admin = await (await browser.newContext()).newPage();
  await login(admin, ADMIN, ".auth-admin.json");
  const orders = [
    { customer_name: "Ana Reyes", contact: "0917 123 4567", order_date: "2027-01-08", order_time: "10:30",
      items: "2 trays leche flan\n1 gallon buko pandan", total: "1850", delivery_fee: "150", down_payment: "500", status: "confirmed", note: "Gate code 1234" },
    { customer_name: "Ben Santos", contact: "+63 918 765 4321", order_date: "2027-01-08", order_time: "14:00",
      items: "3 trays gulaman", total: "900", delivery_fee: "0", down_payment: "0", status: "pending", note: "" },
    { customer_name: "Carla Dizon-Villanueva de los Santos", contact: "(02) 8123 4567", order_date: "2027-01-22", order_time: "",
      items: "Very long order line ".repeat(12), total: "12500.50", delivery_fee: "250", down_payment: "12750.50", status: "delivered", note: "Paid in full" },
  ];
  for (const o of orders) {
    await admin.goto("/orders/new");
    for (const [k, v] of Object.entries(o)) {
      const el = admin.locator(`[name="${k}"]`);
      if ((await el.evaluate(e => e.tagName)) === "SELECT") await el.selectOption(v); else await el.fill(v);
    }
    await admin.click('form:has([name="items"]) button[type="submit"]');
    await expect(admin.locator("body")).toContainText(o.customer_name.slice(0, 10));
  }
  const viewer = await (await browser.newContext()).newPage();
  await login(viewer, VIEWER, ".auth-viewer.json");
});
