// Shared page checks (sweng template). checkPage() = the "look at it" rule, mechanised.
import { expect, test, type Locator, type Page, type TestInfo } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { execFileSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";

/** Screens to actually look at: ~/sweng/reports/<project>/screens/ */
const SCREENS = path.join(process.env.HOME ?? ".", "sweng", "reports",
  path.basename(path.resolve(__dirname, "..")), "screens");

/** Saved logins, one file per copy of the app: a login only counts in the database it was made in. */
const file = (who: string) => `.auth-${who}-${process.env.E2E_PORT ?? 5055}.json`;
export const AUTH = { admin: file("admin"), viewer: file("viewer") };

/** Log in with a shared login (throwaway test passwords, see start-server.sh). */
export async function login(page: Page, who: "admin" | "viewer") {
  await page.goto("/login");
  await page.fill('input[name="username"]', who);
  await page.fill('input[name="password"]', { admin: "e2e-admin-pass", viewer: "e2e-viewer-pass" }[who]);
  await page.click('button[type="submit"]');
  await expect(page).toHaveURL(/calendar/);
}

/** Answers the app's own question box and returns what it asked. */
export async function answer(page: Page, yes: boolean) {
  const box = page.getByRole("alertdialog");
  await expect(box).toBeVisible();
  const title = await box.locator("h2").innerText(), text = title + " " + await box.locator("p").textContent();
  await box.getByRole("button").nth(yes ? 0 : 1).click();
  await expect(box.filter({ hasText: title })).toBeHidden();      // another question may follow at once
  return text;
}

/** Runs SQL in the throwaway database of this test server (a local socket in a temp folder; it can't reach any other). */
export function sql(query: string) {
  const dir = fs.readFileSync(path.join(__dirname, `.db-${process.env.E2E_PORT ?? 5055}`), "utf8").trim();
  execFileSync("psql", ["-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", dir, "-p", "54331", "-U", "test", "-d", "postgres", "-c", query]);
}
/** Takes the orders of a test off every page (the app itself never removes one, it cancels it). */
export function tidyUp(name: string) {
  sql(`UPDATE orders SET deleted_at = 'test', status = 'pending', customer_name = 'tidied up' WHERE customer_name LIKE '${name.replace(/'/g, "''")}%'`);
}
/** Cancels an order behind the page's back, as someone else would. */
export function cancelled(id: string | number) {
  sql(`UPDATE orders SET status = 'cancelled', cancel_reason = 'They backed out' WHERE id = ${Number(id)}`);
}
/** Marks every order of a customer as delivered, without two clicks for each. */
export function deliver(name: string) {
  sql(`UPDATE orders SET status = 'delivered' WHERE customer_name = '${name.replace(/'/g, "''")}'`);
}

/** Lets the order form send something wrong, to see what the server says and how that is shown. */
export async function skipChecks(page: Page) {
  await page.locator("form.order").evaluate((f: HTMLFormElement) => { f.noValidate = true; });
}

/** A locked price box: shows the "not allowed" pointer, and can't be selected. */
export async function expectLocked(page: Page, price: Locator) {
  await expect(price).toHaveCSS("cursor", "not-allowed");
  await price.click();
  await expect(price).not.toBeFocused();
  await price.dblclick();
  await expect(price).not.toBeFocused();
  await price.locator("xpath=..").click({ position: { x: 5, y: 5 } });              // its label
  await expect(price).not.toBeFocused();
  if (test.info().project.use.hasTouch) await price.tap();
  await expect(price).not.toBeFocused();
  await expect(price).toHaveAttribute("tabindex", "-1");
}

/** The parts of the order form that every order needs. */
export async function fillOrder(page: Page | Locator, name: string, price: string) {
  await page.locator('[name="customer_name"]').fill(name);
  await page.locator('[name="contact"]').fill("0917 123 4567");
  await page.locator('[name="product_id"]').selectOption({ label: "Gulaman" });
  await page.locator('[name="price"]').fill(price);
  await page.locator('[name="delivery_fee"]').fill("0");
  await page.locator('[name="down_payment"]').fill("0");
}

/** Address of an order's own page (on the list, a click opens the modal instead). */
export async function orderPage(page: Page, name: string) {
  await page.goto(`/orders?q=${encodeURIComponent(name)}`);
  return (await page.getByRole("link", { name }).first().getAttribute("href"))!;
}

/** Puts a copy in place of each message on the screen: app.js takes away the original after 3 seconds, not the copy. */
export async function holdMessages(page: Page) {
  await page.evaluate(() => document.querySelectorAll(".toast").forEach(t => t.replaceWith(t.cloneNode(true))));
}

/** fullPage: false = only what is on the screen, for the modal. */
export async function checkPage(page: Page, info: TestInfo, name: string,
                                { mask: hide = [], fullPage = true }: { mask?: string[]; fullPage?: boolean } = {}) {
  await holdMessages(page);
  await page.waitForLoadState("networkidle");
  // 1. no sideways scrolling (the classic phone-layout break)
  const overflow = await page.evaluate(() =>
    document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, `${name}: page scrolls sideways by ${overflow}px`).toBeLessThanOrEqual(0);
  // 2. accessibility (WCAG 2.1 A/AA: contrast, labels, names, roles)
  const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const issues = axe.violations.map(v => `${v.id} (${v.impact}): ${v.help} — ${v.nodes.length} element(s): ` +
    v.nodes.slice(0, 3).map(n => n.target.join(" ")).join(", "));
  expect(issues, `${name}: accessibility violations`).toEqual([]);
  // 3. tap targets >= 44px on phone (buttons, links, inputs that are visible)
  if ((page.viewportSize()?.width ?? 1000) < 500) {
    const small = await page.evaluate(() => [...document.querySelectorAll("a, button, input, select, textarea")]
      .filter(e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
        return r.width > 0 && s.visibility !== "hidden" && (e as HTMLInputElement).type !== "hidden" &&
               r.height < 44 && !(e.tagName === "A" && e.closest("p, td, dd, li")); })
      .map(e => `${e.tagName.toLowerCase()}${e.id ? "#" + e.id : ""} "${(e.textContent || (e as HTMLInputElement).name || "").trim().slice(0, 20)}" ${Math.round(e.getBoundingClientRect().height)}px`));
    expect(small, `${name}: tap targets under 44px`).toEqual([]);
  }
  // 4. a screenshot to look at, and 5. comparison with the approved baseline
  const mask = hide.map(s => page.locator(s));
  const dir = path.join(SCREENS, info.project.name);
  fs.mkdirSync(dir, { recursive: true });
  await page.screenshot({ path: path.join(dir, `${name}.png`), fullPage, mask });
  await expect(page).toHaveScreenshot(`${name}.png`, { fullPage, mask });
}
