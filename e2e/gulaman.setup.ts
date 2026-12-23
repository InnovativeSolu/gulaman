// Runs once before the page checks: log in as each role (saved sessions) and create sample
// orders through the real form. Orders are in January 2027 so calendar screenshots are stable.
import { test as setup, expect } from "@playwright/test";
import { answer, AUTH, login } from "./helpers";

setup("log in and seed orders", async ({ browser }) => {
  const admin = await (await browser.newContext()).newPage();
  await login(admin, "admin");
  await admin.context().storageState({ path: AUTH.admin });
  const orders = [
    { products: [["Leche flan", "2"], ["Gulaman", "1"]], status: "confirmed", fields: {
      customer_name: "Ana Reyes", contact: "0917 123 4567", address: "12 Mabini St, Brgy. San Roque", order_date: "2027-01-08",
      order_time: "10:30", delivery_fee: "150", down_payment: "500", note: "Gate code 1234" } },
    { products: [["Gulaman", "3"]], status: "pending", fields: {
      customer_name: "Ben Santos", contact: "+63 918 765 4321", order_date: "2027-01-08", order_time: "14:00",
      delivery_fee: "0", down_payment: "0" } },
    { products: [["Leche flan", "18"]], status: "delivered", fields: {
      customer_name: "Carla Dizon-Villanueva de los Santos", contact: "0917 812 3456", address: "Very long address line ".repeat(12),
      order_date: "2027-01-22", delivery_fee: "250.50", down_payment: "11050.50", note: "Paid in full" } },
  ];
  for (const [name, price] of [["Gulaman", "300"], ["Leche flan", "600"], ["Sago (summer only)", "80"]]) {
    await admin.goto("/products");
    await admin.locator('form:has-text("New product") [name="name"]').fill(name);
    await admin.locator('form:has-text("New product") [name="price"]').fill(price);
    await admin.click('button:has-text("Add product")');
    await expect(admin.locator("body")).toContainText(`${name} added.`);
  }
  await admin.getByRole("group", { name: "Sago (summer only)" }).getByLabel("Can be ordered").uncheck();
  await admin.getByRole("button", { name: "Save changes" }).click();
  await expect(admin.locator("body")).toContainText("Products saved.");
  for (const o of orders) {
    await admin.goto("/orders/new");
    for (const [k, v] of Object.entries(o.fields)) await admin.fill(`[name="${k}"]`, v);
    for (const [i, [name, qty]] of o.products.entries()) {
      if (i > 0) await admin.click("[data-add-line]");
      await admin.locator('[name="product_id"]').nth(i).selectOption({ label: name });     // fills in the price
      await admin.locator('[name="qty"]').nth(i).fill(qty);
    }
    await admin.click('form.order button[type="submit"]');
    await expect(admin.locator("body")).toContainText("Order added.");
    if (o.status !== "pending") {                                     // new orders always start pending
      await admin.goto(`/orders?q=${encodeURIComponent(o.fields.customer_name)}`);
      await admin.getByRole("link", { name: o.fields.customer_name }).click();
      await admin.locator("#order-modal").getByRole("link", { name: "Edit" }).click();
      await admin.selectOption('form.order [name="status"]', o.status);          // not the list's status filter
      await admin.click('form.order button[type="submit"]');
      if (o.status === "delivered") await answer(admin, true);           // final, so it asks first
      await expect(admin.locator("body")).toContainText("Order updated.");
      await expect(admin.locator("[data-order]")).toContainText(o.status);
    }
  }
  for (const [name, role] of [["ana.cruz", "viewer"], ["ben", "admin"]]) {
    await admin.goto("/accounts");
    await admin.getByLabel("Username").fill(name);
    await admin.getByLabel("Password", { exact: false }).first().fill(`e2e-${name}-pass`);
    await admin.getByLabel("Role").selectOption(role);
    await admin.getByRole("button", { name: "Create account" }).click();
    await expect(admin.locator("body")).toContainText(`Account ${name} created.`);
  }
  await admin.getByRole("region", { name: "ben" }).getByRole("button", { name: "Turn off" }).click();
  await answer(admin, true);
  await expect(admin.locator("body")).toContainText("Account ben is turned off.");
  const viewer = await (await browser.newContext()).newPage();
  await login(viewer, "viewer");
  await viewer.context().storageState({ path: AUTH.viewer });
});
