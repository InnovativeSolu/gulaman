// Every page, as every role, checked by checkPage(): no sideways scroll, accessibility,
// tap targets, a screenshot to look at, and the approved baseline. Plus role/flow checks.
import { test, expect, type Locator } from "@playwright/test";
import { answer, AUTH, login, checkPage, fillOrder, holdMessages, orderPage, deliver, sql, tidyUp } from "./helpers";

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
    await holdMessages(page);
    await checkPage(page, info, "login-error");
  });
  test("a wrong login is said at the top right of the screen, in red, for 3 seconds", async ({ page }) => {
    await page.goto("/login");
    const said = page.locator("main > .flash"), form = page.locator(".card");
    const before = (await form.boundingBox())!;
    const wrong = async () => {
      await page.fill('input[name="username"]', `nobody ${test.info().project.name}`);
      await page.fill('input[name="password"]', "wrong-password");
      await page.click('button[type="submit"]');
      await expect(said).toHaveText("Wrong username or password.");
    };
    await wrong();
    await expect(said).toHaveCSS("position", "fixed");
    await expect(said).toHaveClass(/bad/);
    const b = (await said.boundingBox())!, wide = page.viewportSize()!.width;
    expect(Math.round(wide - b.x - b.width)).toBe(16);
    expect((await form.boundingBox())!.y).toBeCloseTo(before.y, 0);            // the form does not move
    await expect(said).toHaveCount(0, { timeout: 4500 });
    await wrong();
    await page.getByRole("button", { name: "Close message" }).click();
    await expect(said).toHaveCount(0, { timeout: 500 });
  });
  test("the eye shows the password, and it is hidden again on sending", async ({ page }) => {
    await page.goto("/login");
    const box = page.locator('[name="password"]'), eye = page.getByRole("button", { name: "Show password" });
    await page.fill('[name="username"]', "admin");
    await box.fill("wrong-password");
    await expect(box).toHaveAttribute("type", "password");
    await eye.click();
    await expect(box).toHaveAttribute("type", "text");
    await expect(eye).toHaveAttribute("aria-pressed", "true");
    await expect(box).toHaveValue("wrong-password");
    await eye.click();
    await expect(box).toHaveAttribute("type", "password");
    await eye.click();
    await page.evaluate(() => document.querySelector("form")!.addEventListener("submit", e => e.preventDefault()));
    await box.press("Enter");                                        // sends the form, doesn't press the eye
    await expect(box).toHaveAttribute("type", "password");
  });
  test("pages redirect to login", async ({ page }) => {
    for (const url of [JAN, "/orders", "/orders/1", "/orders/new", "/products", "/analytics"]) {
      await page.goto(url);
      await expect(page, url).toHaveURL(/\/login/);
    }
  });
});

test.describe("admin", () => {
  test.use({ storageState: AUTH.admin });

  test("calendar: the arrows and Today stay in place, whatever the month", async ({ playwright, baseURL }, info) => {
    test.skip(info.project.name !== "chromium-desktop-light", "sets its own widths; colours don't matter");
    // Longest and shortest name; 4, 5 and 6 weeks. A computer's scrollbar takes room, and Playwright hides it unless asked.
    const months = ["2026&month=2", "2026&month=5", "2026&month=8", "2026&month=9"];
    // text = the size set in the browser: 16 is normal, 20 is Chrome's "Large".
    for (const [text, bars, widths] of [[16, false, [320, 360, 390, 430, 600]], [20, false, [390, 430]], [16, true, [601, 768, 1280]], [20, true, [768, 1280]]] as const) {
      const browser = await playwright.chromium.launch({ args: [`--blink-settings=defaultFontSize=${text}`], ignoreDefaultArgs: bars ? ["--hide-scrollbars"] : [] });
      try {
        const page = await browser.newPage({ baseURL, storageState: AUTH.admin });
        for (const width of widths) {
          const at = `at ${width}px, text ${text}`;
          await page.setViewportSize({ width, height: 300 });
          await page.goto(`/calendar?year=${months[0]}`);
          const height = await page.evaluate(() => document.documentElement.scrollHeight);
          await page.setViewportSize({ width, height });                       // four weeks just fit, six do not
          const seen = [];
          for (const month of months) {
            await page.goto(`/calendar?year=${month}`);
            seen.push(await page.evaluate(() => {
              const title = document.querySelector(".calhead h1")!, text = document.createRange(); text.selectNodeContents(title);
              const box = (e: Element) => { const b = e.getBoundingClientRect(); return [b.x, b.y, b.width, b.height].map(Math.round); };
              return { places: [...document.querySelectorAll(".calhead .btn"), document.querySelector(".cal thead")!].map(box),
                       fits: text.getBoundingClientRect().width <= title.clientWidth + 1 && text.getClientRects().length === 1,
                       bar: innerWidth - document.documentElement.clientWidth, long: document.documentElement.scrollHeight > innerHeight };
            }));
          }
          for (const s of seen) expect(s.places, at).toEqual(seen[0].places);
          expect(seen.every((s) => s.fits), `the name of the month fits on one line ${at}`).toBe(true);
          expect(seen.map((s) => s.long), at).toEqual([false, expect.any(Boolean), true, expect.any(Boolean)]);
          expect(seen.every((s) => s.bar > 0 === bars), `a scrollbar in every month ${at}`).toBe(true);
          if (bars) {                                                          // an open order dims the whole page, no strip beside it
            await page.locator("[data-open]").click();
            await expect(page.locator("dialog[open]")).toBeVisible();
            expect(await page.evaluate(() => innerWidth - document.documentElement.getBoundingClientRect().width), at).toBe(0);
          }
        }
      } finally {
        await browser.close();
      }
    }
  });

  test("calendar, lists, detail, forms", async ({ page }, info) => {
    await page.goto(JAN + "&day=2027-01-08");                  await checkPage(page, info, "admin-calendar");
    await page.goto("/calendar?day=2031-05-06");               await checkPage(page, info, "admin-calendar-empty");
    await page.goto("/orders");                                await checkPage(page, info, "admin-orders");
    await page.goto("/orders?product=1&product=2&status=confirmed");
                                                               await checkPage(page, info, "admin-orders-filtered");
    await page.goto("/orders?q=nobody-matches-this");          await checkPage(page, info, "admin-search-empty");
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");                await checkPage(page, info, "admin-orders-day");
    await page.goto("/orders/3");                              await checkPage(page, info, "admin-detail-long", { mask: MASK });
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
  });

  test("order form: what is wrong is said under each box, and goes away once it is right", async ({ page }, info) => {
    let sent = 0;
    page.on("request", r => { if (r.method() === "POST") sent++; });
    await page.goto("/orders/new?date=2027-01-15");
    const box = (name: string) => page.locator(`form.order [name="${name}"]`);
    const error = (name: string) => page.locator(`form.order label:has([name="${name}"]) .error`);
    const save = page.locator('form.order button[type="submit"]');
    await box("customer_name").focus();
    await page.keyboard.press("Tab");
    await expect(page.locator(".error")).toHaveCount(0);              // an empty box is not a mistake yet
    await save.click();
    await expect(error("customer_name")).toHaveText("Type the customer's name.");
    await expect(error("contact")).toHaveText("Type the contact number.");
    await expect(error("product_id")).toHaveText("Choose a product.");
    await expect(box("customer_name")).toBeFocused();
    await expect(box("customer_name")).toHaveAccessibleName("Customer name*");
    await expect(box("customer_name")).toHaveAccessibleDescription("Type the customer's name.");
    const WRONG: [string, string, string][] = [
      ["customer_name", "123", "Use at least one letter."], ["customer_name", "   ", "Type the customer's name."],
      ["contact", "0917 12", "Type all 11 digits, like 0917 434 9999."],
      ["order_date", "2062-01-15", "Too far ahead. Check the year."], ["order_date", "1999-01-15", "Too long ago. Check the year."],
      ["qty", "0", "At least 1."], ["qty", "10001", "At most 10,000."], ["qty", "1.5", "Whole numbers only."],
      ["price", "99.999", "At most 2 decimals, like 99.50."], ["price", "10000001", "At most 10,000,000."],
      ["delivery_fee", "1.234", "At most 2 decimals, like 99.50."],
    ];
    for (const [name, value, says] of WRONG) {
      await box(name).fill(value);
      await box(name).blur();
      await expect(error(name), `${name} = ${value}`).toHaveText(says);
    }
    await checkPage(page, info, "admin-form-messages");
    await box("product_id").selectOption({ label: "Gulaman" });       // also fills in its price
    for (const [name, value] of [["customer_name", "Ana"], ["contact", "09171234567"], ["order_date", "2027-01-15"],
                                 ["qty", "2"], ["price", "300"], ["delivery_fee", "50"]])
      await box(name).fill(value);
    await expect(page.locator(".error")).toHaveCount(0);
    await box("down_payment").fill("651");
    await save.click();
    await expect(error("down_payment")).toHaveText("More than the price + delivery fee (₱650.00).");
    await box("qty").fill("3");                                       // right because another box changed
    await expect(page.locator(".error")).toHaveCount(0);
    await box("qty").fill("2");
    expect(sent).toBe(0);                                             // nothing wrong ever left the page
  });

  test("a message under a box never makes a tap miss its button", async ({ page }) => {
    await page.goto("/orders/new?date=2027-01-15");
    await page.locator('[name="down_payment"]').fill("1.234");
    await page.getByRole("link", { name: "Cancel" }).click({ delay: 300 });
    await expect(page).not.toHaveURL(/new/);
  });

  test("products: a price is needed, and one that was free before can stay", async ({ page }, info) => {
    const cups = `Old cups ${info.project.name}`;
    sql(`INSERT INTO products (name, price) VALUES ('${cups}', 0)`);
    try {
      await page.goto("/products");
      const add = page.locator("form.product"), price = add.locator('[name="price"]');
      await expect(page.getByRole("checkbox", { name: /free/i })).toHaveCount(0);
      await add.locator('[name="name"]').fill("123");
      await price.fill("0");
      await add.getByRole("button").click();
      await expect(add.locator(".error")).toHaveText(["Use at least one letter.", "More than 0. To give it away, tick Free in the order."]);
      await price.fill("");
      await add.getByRole("button").click();
      await expect(add.locator(".error").last()).toHaveText("Type the price.");
      await page.reload();                                                    // else it asks about the new one first
      const old = page.locator(".item", { has: page.locator(`[value="${cups}"]`) });
      await old.locator('[name="name"]').fill(`${cups} big`);                // saved without a word about its 0
      await page.getByRole("button", { name: "Save changes" }).click();
      await expect(page.locator("main > .flash.good")).toHaveText("Products saved.");
    } finally {
      sql(`DELETE FROM products WHERE name LIKE '${cups}%'`);
    }
    await page.goto("/products");
    const add = page.locator("form.product");
    await add.locator('[name="name"]').fill("123");
    await add.locator('[name="price"]').fill("0");
    await add.getByRole("button").click();
    await checkPage(page, info, "admin-products-messages");
  });

  test("calendar: a day turns green when every order is delivered, and the message has the colour of the status", async ({ page: admin, browser }, info) => {
    const name = `Done ${info.project.name}`, colour = (l: Locator) => l.evaluate((e) => getComputedStyle(e).backgroundColor);
    for (const time of ["09:00", "10:00"]) {
      await admin.goto("/orders/new?date=2027-07-14");
      await fillOrder(admin, name, "300");
      await admin.locator('[name="order_time"]').fill(time);
      await admin.getByRole("button", { name: "Add order" }).click();
      await expect(admin.locator("main > .flash")).toContainText("Order added.");
    }
    const viewer = await browser.newContext({ storageState: AUTH.viewer }), page = await viewer.newPage();     // only viewers have "Mark as"
    try {
      const day = page.locator(".daycell", { has: page.locator(".badge") }), flash = page.locator("main > .flash");
      await page.goto("/calendar?day=2027-07-14");
      await expect(day).toHaveText(/14\s*2\s*$/);
      const open = await colour(day);
      const step = async (to: string) => {
        await page.locator(".dayorders [data-order]").first().click();
        await page.locator("#order-modal").getByRole("button", { name: `Mark as ${to}` }).click();
        await answer(page, true);
        await expect(flash).toHaveText(`${name}'s order marked as ${to}.`);
        expect(await colour(flash)).toBe(await colour(page.locator(`.dayorders .pill.${to}`).first()));
      };
      await step("processing");
      await checkPage(page, info, "viewer-calendar-processing");
      await step("delivered");
      expect(await colour(day)).toBe(open);                                  // one of two
      sql(`UPDATE orders SET status = 'delivered' WHERE customer_name = '${name}' AND order_time = '10:00'`);
      await page.reload();
      await expect(day).toHaveText(/14\s*✓ 2\s*$/);
      expect(await colour(day)).not.toBe(open);
      sql(`UPDATE orders SET status = 'confirmed' WHERE customer_name = '${name}' AND order_time = '09:00'`);
      await page.reload();
      await step("delivered");
      await checkPage(page, info, "viewer-calendar-done");
      for (const width of [320, 360]) {                                      // ten or more on a small phone: not cut off
        await page.setViewportSize({ width, height: 740 });
        const spare = await day.locator(".badge").evaluate((b) => {
          b.textContent = "✓ 12";
          return b.closest("td")!.getBoundingClientRect().right - b.getBoundingClientRect().right;
        });
        expect(spare).toBeGreaterThanOrEqual(0);
      }
    } finally {
      await viewer.close();
      tidyUp(name);
    }
  });

  test("messages float on the screen, also far down the page, and go away", async ({ page }, info) => {
    test.setTimeout(60_000);
    const name = `Toast ${info.project.name}`, flash = page.locator("main > .flash"), x = flash.getByRole("button", { name: "Close message" });
    const add = async () => {
      await page.goto("/orders/new?date=2027-08-11");
      await fillOrder(page, name, "300");
      await page.getByRole("button", { name: "Add order" }).click();
      await expect(flash).toHaveText("Order added.");
    };
    try {
      await add();
      const top = (await flash.boundingBox())!.y, title = (await page.locator("main h1, main h2").first().boundingBox())!.y;
      await page.evaluate(() => { document.body.style.minHeight = "3000px"; window.scrollTo(0, 1500); });
      await expect(flash).toBeInViewport({ ratio: 1 });
      const box = (await flash.boundingBox())!;
      expect(box.y).toBe(top);
      expect(await page.evaluate(() => document.documentElement.clientWidth) - box.x - box.width).toBeCloseTo(16, 0);     // top right
      await page.evaluate(() => window.scrollTo(0, 0));
      await x.click();
      await expect(flash).toHaveCount(0);
      expect((await page.locator("main h1, main h2").first().boundingBox())!.y).toBe(title);     // the page doesn't jump
      await add();                                                            // by itself, but not while pointed at
      if (!info.project.use.hasTouch) {
        await flash.hover();
        await page.waitForTimeout(4500);
        await expect(flash).toBeVisible();
        await page.mouse.move(0, 700);
      }
      await expect(flash).toHaveCount(0, { timeout: 4500 });
      await add();                                                            // arrived in the background: 3 seconds from coming back
      const hide = (yes: boolean) => page.evaluate((y) => {
        Object.defineProperty(document, "hidden", { value: y, configurable: true });
        document.dispatchEvent(new Event("visibilitychange"));
      }, yes);
      await hide(true);
      await page.waitForTimeout(4500);
      await hide(false);
      await page.waitForTimeout(1500);
      await expect(flash).toBeVisible();
      await expect(flash).toHaveCount(0, { timeout: 3500 });
      await page.goto("/orders?from=2026-02-30");                             // a mistake stays, in the page
      await expect(page.locator("main > .flash.bad")).toHaveCSS("position", "static");
      await expect(x).toHaveCount(0);
      for (const width of [320, 1280]) {                                      // long, on a small phone
        await page.setViewportSize({ width, height: 700 });
        await add();
        await holdMessages(page);
        await flash.locator("p").evaluate((p) => { p.textContent = "W".repeat(100) + "'s order marked as processing."; });
        const b = (await flash.boundingBox())!;
        expect(b.x).toBeGreaterThanOrEqual(16);
        expect(b.x + b.width).toBeLessThanOrEqual(width - 16);
      }
    } finally {
      tidyUp(name);
    }
  });

  test("accounts: a weak password or a name with a space is said before sending", async ({ page }) => {
    await page.goto("/accounts");
    const form = page.locator("form.newaccount"), pw = form.locator('[name="password"]'), says = form.locator(".error");
    await form.locator('[name="username"]').fill("ana");
    for (const [value, text] of [["ab-12", "Too short: at least 6 characters."], ["1234567890", "Too easy to guess. Mix letters and numbers."],
                                 [" long-enough", "It can't start or end with a space."]]) {
      await pw.fill(""); await pw.pressSequentially(value); await pw.blur();
      await expect(says).toHaveText(text);
    }
    await form.locator('[name="username"]').fill("a b c");
    await form.getByRole("button").click();
    await expect(says.first()).toHaveText("Letters, numbers, dots, dashes and underscores, no spaces.");
  });

  test("products, analytics, accounts, activity, not found", async ({ page }, info) => {
    await page.goto("/products");                              await checkPage(page, info, "admin-products");
    await page.goto("/analytics?year=2027&month=1");           await checkPage(page, info, "admin-analytics");
    await page.goto("/analytics?year=2027&month=11");           await checkPage(page, info, "admin-analytics-empty");
    await page.goto("/accounts");                              await checkPage(page, info, "admin-accounts", { mask: [".made"] });
    await page.goto("/activity?order=1");                      await checkPage(page, info, "admin-activity", { mask: [".when"] });
    await page.goto("/orders/999999");                         await checkPage(page, info, "admin-not-found");
    expect((await page.request.get("/orders/999999")).status()).toBe(404);
  });

  test("filters: one button, one calendar for the days, applied together, and cleared", async ({ page }, info) => {
    const names = page.locator("[data-order] a");
    await page.goto("/orders");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Orders");
    await expect(names).toHaveText(["Carla Dizon-Villanueva de los Santos", "Ben Santos", "Ana Reyes"]);   // newest first
    await expect(page.locator(".totals")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Apply" })).toBeHidden();
    const open = () => page.locator(".filterbox > summary").click();
    const picked = page.locator(".pickbox summary");
    const go = async (month: string, label = "Next month") => {
      for (let i = 0; i < 40 && !(await page.locator(".rangehead").innerText()).includes(month); i++)
        await page.getByRole("button", { name: label }).click();
      await expect(page.locator(".rangehead")).toContainText(month);
    };
    const day = (d: string) => page.locator(".days").getByRole("button", { name: d, exact: true });
    await open();
    await expect(page.locator(".filterpanel .part")).toHaveText(["Delivery date", "Status", "Products"]);   // each part has a label
    await expect(page.getByRole("button", { name: "Any day" })).toBeHidden();
    await go("January 2027");
    await expect(page.locator(".days button")).toHaveCount(31);
    const sunday = (await page.locator(".days span").first().boundingBox())!;
    expect(Math.abs((await day("January 3, 2027").boundingBox())!.x - sunday.x)).toBeLessThan(2);     // Jan 3, 2027 is a Sunday
    await day("January 22, 2027").click();
    await day("January 8, 2027").click();                                                   // last day first: still a range
    await expect(page.locator(".rangetext")).toContainText("01/08/2027 – 01/22/2027");
    await expect(page.locator(".days .between")).toHaveCount(13);
    const colour = (d: string) => day(d).evaluate(e => getComputedStyle(e).backgroundColor);
    expect(await colour("January 8, 2027")).toBe(await colour("January 22, 2027"));          // the day under the pointer is red too
    await page.getByLabel("Status").selectOption("confirmed");
    await expect(picked).toHaveText("All products");
    await expect(page.getByLabel("Gulaman", { exact: true })).toBeHidden();                                   // a dropdown, closed at first
    await picked.click();
    await page.getByLabel("Gulaman", { exact: true }).check();
    await expect(picked).toHaveText("Gulaman");
    await page.getByLabel("Leche flan", { exact: true }).check();
    await expect(picked).toHaveText("Gulaman, Leche flan");
    await page.keyboard.press("Escape");                                                    // closes only the dropdown
    await expect(page.getByLabel("Gulaman", { exact: true })).toBeHidden();
    await expect(page.getByRole("button", { name: "Apply" })).toBeVisible();
    await picked.click();
    await expect(page.getByRole("button", { name: "Apply" })).toBeInViewport({ ratio: 1 });   // no scrolling to find it
    await checkPage(page, info, "admin-filters-open", { fullPage: false });
    await page.getByRole("button", { name: "Apply" }).click();
    await expect(page).toHaveURL(/from=2027-01-08&to=2027-01-22&status=confirmed&product=1&product=2/);
    await expect(names).toHaveText(["Ana Reyes"]);
    await expect(page.locator(".shown")).toHaveText("Showing: 01/08/2027 – 01/22/2027 · Processing · Gulaman, Leche flan");
    await expect(page.locator(".filterbox > summary")).toContainText("3");
    await open();                                                                      // opens on what is chosen
    await expect(page.locator(".rangehead")).toContainText("January 2027");
    await expect(page.locator(".days .picked")).toHaveText(["8", "22"]);
    await expect(picked).toHaveText("Gulaman, Leche flan");
    await page.getByLabel("Status").selectOption("");
    await day("January 8, 2027").click();                                                   // one tap = one day
    await page.getByRole("button", { name: "Apply" }).click();
    await expect(page).toHaveURL(/from=2027-01-08&to=2027-01-08/);
    await expect(names).toHaveText(["Ana Reyes", "Ben Santos"]);                         // one day: by time
    await expect(page.locator(".totals dt")).toHaveText(["Gulaman", "Leche flan"]);
    await expect(page.locator(".totals dd")).toHaveText(["4", "2"]);
    await open();
    await page.getByRole("button", { name: "Any day" }).click();
    await expect(page.locator(".days .picked")).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: "Apply" })).toBeHidden();
    await open();
    await page.locator("h1").click();                                                  // a tap outside closes it
    await expect(page.getByRole("button", { name: "Apply" })).toBeHidden();
    await open();
    await page.getByRole("link", { name: "Clear" }).click();
    await expect(names).toHaveCount(3);
    await page.getByLabel("Search customer or contact").fill("ben");                   // Enter searches
    await page.keyboard.press("Enter");
    await expect(names).toHaveText(["Ben Santos"]);
  });

  test.describe("without JavaScript", () => {
    test.use({ javaScriptEnabled: false });
    test("the filters still work, with two date boxes", async ({ page }) => {
      await page.goto("/orders");
      await page.locator(".filterbox > summary").click();
      await page.getByLabel("From").fill("2027-01-08");
      await page.getByLabel("To", { exact: true }).fill("2027-01-08");
      await page.getByRole("button", { name: "Apply" }).click();
      await expect(page.locator("[data-order] a")).toHaveText(["Ana Reyes", "Ben Santos"]);
    });
  });

  test("the search shows orders while typing, and all of them again when it is cleared", async ({ page }, info) => {
    const box = page.getByLabel("Search customer or contact"), names = page.locator("[data-order] a");
    const asked: string[] = [];
    page.on("request", r => { if (/\/orders\?/.test(r.url()) && r.resourceType() === "fetch") asked.push(new URL(r.url()).search); });
    await page.goto("/orders?from=2027-01-08&to=2027-01-08&page=1");
    await expect(names).toHaveText(["Ana Reyes", "Ben Santos"]);
    await page.evaluate(() => { (window as any).same = true; });
    await box.pressSequentially("ben", { delay: 40 });
    await expect(names).toHaveText(["Ben Santos"]);
    await expect(box).toBeFocused();                                            // typing goes on: the page did not reload
    expect(await page.evaluate(() => (window as any).same)).toBe(true);
    expect(asked).toEqual(["?from=2027-01-08&to=2027-01-08&q=ben"]);            // one question for three letters, filter kept
    await expect(page).toHaveURL(/from=2027-01-08&to=2027-01-08&q=ben$/);
    await expect(page.locator(".unseen")).toHaveText("1 order");
    await page.locator(".filterbox > summary").click();
    await expect(page.getByRole("link", { name: "Clear" })).toHaveAttribute("href", "/orders?q=ben");
    await page.keyboard.press("Escape");
    await names.click();                                                        // found orders open as always
    const modal = page.locator("#order-modal");
    await expect(modal.getByRole("heading", { level: 1 })).toHaveText("Ben Santos");
    await page.keyboard.press("Escape");
    await expect(modal).toBeHidden();
    await expect(page).toHaveURL(/&q=ben$/);
    await box.fill("nobody at all");
    await expect(page.locator(".empty-state")).toContainText("No orders match.");
    await checkPage(page, info, "admin-search-live-empty");
    await box.fill("");
    await expect(names).toHaveText(["Ana Reyes", "Ben Santos"]);
    await expect(page).toHaveURL(/to=2027-01-08$/);
    await box.fill("ana");
    await expect(names).toHaveText(["Ana Reyes"]);
    await page.reload();
    await expect(names).toHaveText(["Ana Reyes"]);
    await expect(box).toHaveValue("ana");
    await page.goto("/analytics");
    await page.goBack();
    await expect(box).toHaveValue("ana");
    await expect(names).toHaveText(["Ana Reyes"]);
  });

  test("search: a slow answer never replaces a newer one, and a lost connection is said", async ({ page, context }) => {
    const box = page.getByLabel("Search customer or contact"), names = page.locator("[data-order] a");
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    await page.route(/[?&]q=ana$/, async route => {
      await new Promise(r => setTimeout(r, 1500));
      await route.continue().catch(() => {});
    });
    await box.fill("ana");
    await expect(page.locator("#results")).toHaveAttribute("aria-busy", "true");
    await box.fill("ben");
    await expect(names).toHaveText(["Ben Santos"]);
    await page.waitForTimeout(1600);
    await expect(names).toHaveText(["Ben Santos"]);
    await expect(page.locator("#results")).not.toHaveAttribute("aria-busy");
    await context.setOffline(true);
    await box.fill("reyes");
    await expect(page.locator("#results .flash.bad")).toHaveText("Search did not work: no connection. Try again.");
    await context.setOffline(false);
    await box.fill("reye");
    await expect(names).toHaveText(["Ana Reyes"]);
    await expect(page.locator("#results .flash")).toHaveCount(0);
  });

  test("search: an order opened right after typing stays open, and Back still closes it", async ({ page }) => {
    const box = page.getByLabel("Search customer or contact"), names = page.locator("[data-order] a"), modal = page.locator("#order-modal");
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    await box.fill("ben");
    await names.first().click();                                                // within the pause: the list has not changed yet
    await expect(modal.getByRole("heading", { level: 1 })).toHaveText("Ana Reyes");
    await page.waitForTimeout(700);
    await expect(names).toHaveCount(2);                                         // waits
    await page.goBack();
    await expect(modal).toBeHidden();
    await expect(names).toHaveText(["Ben Santos"]);                             // and now it searches
    await expect(page).toHaveURL(/\/orders\?from=2027-01-08&to=2027-01-08&q=ben$/);
  });

  test("search: still works after Forward, and after Enter was pressed too early", async ({ page }) => {
    const box = page.getByLabel("Search customer or contact"), names = page.locator("[data-order] a"), modal = page.locator("#order-modal");
    await page.goto("/orders?from=2027-01-08&to=2027-01-08");
    await names.first().click();
    await expect(modal.getByRole("heading", { level: 1 })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(modal).toBeHidden();
    await expect.poll(() => page.evaluate(() => history.state)).toBeNull();
    await page.evaluate(() => history.forward());                               // to the step of the order that was closed
    await page.waitForTimeout(300);
    await box.fill("ben");
    await expect(names).toHaveText(["Ben Santos"]);
    await names.first().click();                                                // opening and Back work as before
    await expect(modal.getByRole("heading", { level: 1 })).toHaveText("Ben Santos");
    await page.goBack();
    await expect(modal).toBeHidden();
    await expect(page).toHaveURL(/\/orders\?.*q=ben$/);
    // Enter while the answer is on its way; the page is then shown again as it was, as Safari and Firefox do on Back.
    await page.route(/[?&]q=ana/, async route => {
      if (route.request().resourceType() === "document") return route.fulfill({ status: 204 });          // stay here
      await new Promise(r => setTimeout(r, 800));
      await route.continue().catch(() => {});
    });
    await box.fill("ana");
    await expect(page.locator("#results")).toHaveAttribute("aria-busy", "true");
    await box.press("Enter");
    await expect(page.locator("#results")).not.toHaveAttribute("aria-busy");
    await page.evaluate(() => dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
    await expect(names).toHaveText(["Ana Reyes"]);
  });

  test("search: a login that has ended goes to the login page", async ({ page, context }) => {
    await page.goto("/orders");
    await context.clearCookies();
    await page.getByLabel("Search customer or contact").fill("ben");
    await expect(page).toHaveURL(/\/login/);
  });

  test("phone: the first orders are on the screen without scrolling", async ({ page }) => {
    test.skip(page.viewportSize()!.width > 600, "phone only");
    for (const [url, share] of [["/orders", 0.5], ["/orders?product=1&product=2", 0.65]] as const) {
      await page.goto(url);
      const top = (await page.locator(".listbox").boundingBox())!.y;
      expect(top, url).toBeLessThan(page.viewportSize()!.height * share);
    }
  });

  test("many orders and products: 20 on a page", async ({ page }, info) => {
    const name = "Pager check", post = (url: string, form: any) => page.request.post(url, { form });
    try {
      for (let i = 0; i < 21; i++)
        await post("/orders/new", { customer_name: name, contact: "09171234567", order_date: "2027-02-15", product_id: 1,
                                    qty: 1, price: 300, delivery_fee: 0, down_payment: 0 });
      await page.goto(`/orders?q=${encodeURIComponent(name)}&product=1`);
      await expect(page.locator("[data-order]")).toHaveCount(20);
      await expect(page.locator(".totals dd")).toHaveText("21");
      await checkPage(page, info, "admin-orders-paged");
      await page.getByRole("link", { name: /next/i }).click();
      await expect(page.locator("[data-order]")).toHaveCount(1);
      await expect(page.locator(".shown")).toHaveText("Showing: Gulaman");                            // the filters are still there
      await page.locator("[data-order] td").nth(3).click();                              // saving comes back to page 2
      await page.locator("#order-modal").getByRole("link", { name: "Edit" }).click();
      await page.locator("#order-modal").getByRole("button", { name: "Save changes" }).click();
      await expect(page.locator("main > .flash")).toContainText("Order updated.");
      await expect(page.locator(".pager")).toContainText("Page 2 of 2");
      await page.getByRole("link", { name: /previous/i }).click();
      await expect(page.locator("[data-order]")).toHaveCount(20);
    } finally {
      tidyUp(name);
    }
  });

  test("filters: the products dropdown stays small with many products", async ({ page }) => {
    await page.goto("/orders");
    await page.locator(".filterbox > summary").click();
    const picks = page.locator(".picks"), picked = page.locator(".pickbox summary");
    await picks.evaluate(e => { for (let i = 0; i < 40; i++) {
      const c = e.firstElementChild!.cloneNode(true) as HTMLElement, box = c.querySelector("input")!;
      box.value = String(1000 + i); box.dataset.name = `A product with quite a long name ${i}`;
      c.lastChild!.textContent = " " + box.dataset.name; e.append(c); } });
    await picked.click();
    const above = async () => {                                                              // the list, not behind Apply
      const list = (await picks.boundingBox())!, bar = (await page.locator(".filterpanel .actions").boundingBox())!;
      return bar.y - list.y - list.height;
    };
    await expect.poll(above).toBeGreaterThanOrEqual(0);
    for (let i = 30; i < 34; i++) await page.getByLabel(`A product with quite a long name ${i}`).check();
    expect((await picks.boundingBox())!.height).toBeLessThan(210);
    expect((await picked.boundingBox())!.height).toBeLessThan(50);                          // many ticked: still one line
    await expect(page.getByRole("button", { name: "Apply" })).toBeInViewport({ ratio: 1 });
    expect(await page.locator(".filterpanel").evaluate(e => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(0);
  });

  test("calendar: a tapped day shows its orders below, which open in the modal", async ({ page }) => {
    await page.goto(JAN);
    const card = page.locator(".dayorders"), modal = page.locator("#order-modal");
    await expect(card.getByRole("heading")).toHaveText("Upcoming orders");
    await page.locator(".daycell", { hasText: "8" }).first().click();
    await expect(card.getByRole("heading")).toHaveText("Orders on 01/08/2027");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("January 2027");
    await expect(page.locator(".daycell[aria-current=date] .dnum")).toHaveText("8");
    await expect(card.getByRole("heading")).toBeInViewport();                           // no scrolling needed to see it
    await expect(card.locator("[data-order] a")).toHaveText(["Ana Reyes", "Ben Santos"]);
    await card.locator(".when").first().click();                                         // anywhere on the order
    await expect(modal.getByRole("heading", { level: 1 })).toHaveText("Ana Reyes");
    await modal.getByRole("link", { name: "Edit" }).click();
    await modal.getByRole("button", { name: "Save changes" }).click();
    await expect(page.locator("main > .flash")).toContainText("Order updated.");
    await expect(card.getByRole("heading")).toHaveText("Orders on 01/08/2027");          // still the same day
    await card.getByRole("link", { name: "New order" }).click();
    await expect(modal.locator('[name="order_date"]')).toHaveValue("2027-01-08");
  });

  test("analytics: months, and a day opens its orders", async ({ page }) => {
    await page.goto("/analytics?year=2027&month=2");
    await page.getByRole("link", { name: "Previous month" }).click();
    await expect(page.locator("#period-name")).toHaveText("January 2027");
    await page.locator("#days > summary").click();
    await page.getByRole("link", { name: "01/22/2027" }).click();
    await expect(page.locator("[data-order] a")).toHaveText(["Carla Dizon-Villanueva de los Santos"]);
    await expect(page.locator(".shown")).toHaveText("Showing: 01/22/2027 · Delivered");
  });

  test("analytics: any month in 3 taps, shortcuts, a whole year, a day or picked dates", async ({ page }, info) => {
    const name = page.locator("#period-name"), sums = page.locator("#period dd"), overall = page.locator("#overall dd");
    const button = page.locator(".datebar .filterbox > summary"), panel = page.locator(".datebar .filterpanel"), year = panel.locator(".year:visible");
    const day = (d: string) => page.locator(".days").getByRole("button", { name: d, exact: true });
    const old = `Old ${info.project.name}`;
    sql(`INSERT INTO orders (customer_name, order_date, items, total, status) VALUES ('${old}', '2024-03-15', 'x', 700, 'delivered')`);
    try {
      await page.goto("/analytics?year=2027&month=1");
      await expect(page.locator("#period dt")).toHaveText(["Gross", "Net", "Cost", "Orders", "Delivery fee"]);
      await expect(sums).toHaveText(["₱10,800", "₱3,591", "₱7,209", "1", "₱250.50"]);                  // 18 × 600, minus 18 × 400.50; the fee is only shown
      await expect(page.locator("#overall dt")).toHaveText(["Gross", "Net", "Cost", "Orders", "Delivery fee"]);
      const all = await overall.allTextContents();
      await button.click();                                                                       // 1
      await expect(year).toHaveCount(1);
      await expect(year.getByRole("link", { name: "Jan" })).toHaveAttribute("aria-current", "true");
      await year.getByRole("button", { name: "Previous year" }).click();                          // 2
      await expect(year.getByRole("button", { name: "Previous year" })).toBeFocused();
      await year.getByRole("link", { name: "Mar" }).click();                                      // 3
      await expect(name).toHaveText("March 2026");
      await button.click();
      for (let n = 0; n < 2; n++) await year.getByRole("button", { name: "Previous year" }).click();
      await expect(year.getByRole("button", { name: "Previous year" })).toBeDisabled();           // nothing was sold before 2024
      await expect(year.getByRole("link", { name: "All of 2024" })).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(name).toHaveText("2024");
      await expect(sums.first()).toHaveText("₱700");
      await button.click();
      await panel.getByRole("link", { name: "Today" }).click();
      await expect(name).toContainText("Today, ");
      await page.goto("/analytics?year=2027&month=1");
      await button.click();
      await panel.getByText("Pick a day or dates").click();
      await expect(panel.locator(".choose")).toBeHidden();
      await expect(page.locator(".days .picked")).toHaveText(["1", "31"]);                         // opens on what is shown
      await expect(page.getByRole("button", { name: "Any day" })).toBeHidden();
      await panel.getByText("← Months").click();
      await expect(year).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(panel).toBeHidden();
      await expect(button).toBeFocused();
      await button.click();
      await panel.getByText("Pick a day or dates").click();
      await day("January 22, 2027").click();
      await page.locator(".rangehead").getByRole("button", { name: "Next month" }).click();
      await day("February 3, 2027").click();
      await page.getByRole("button", { name: "Apply" }).click();
      await expect(page).toHaveURL(/from=2027-01-22&to=2027-02-03$/);
      await expect(name).toHaveText("01/22/2027 – 02/03/2027");
      await expect(sums).toHaveText(["₱10,800", "₱3,591", "₱7,209", "1", "₱250.50"]);
      await expect(overall).toHaveText(all);                                                       // the dates leave these alone
      await expect(page.locator(".plot g")).toHaveCount(13);
      // here, while the order of 2024 is there: the years on offer then don't depend on today
      await page.goto("/analytics?year=2027&month=1");
      await button.click();
      await panel.locator(".quick a").first().evaluate((e) => e.parentElement!.querySelectorAll("a").forEach((a) => a.removeAttribute("aria-current")));   // which one is marked depends on today
      await checkPage(page, info, "admin-analytics-months-open", { fullPage: false });
    } finally {
      tidyUp(old);
    }
    await page.goto("/analytics?from=2027-01-22&to=2027-02-03");
    await checkPage(page, info, "admin-analytics-dates");
    await page.goto("/analytics?from=2027-02-03&to=2027-01-22");
    await expect(page.getByRole("alert")).toContainText("“From” is after “To”. Swap the two dates.");
    await expect(page.getByRole("alert")).toBeInViewport();
  });

  test("analytics: the overall numbers are spaced evenly", async ({ page }) => {
    await page.goto("/analytics");
    const boxes = (part: string) => page.locator(`${part} .numbers div`).evaluateAll((e) => e.map((d) => d.getBoundingClientRect().toJSON()));
    await page.setViewportSize({ width: 390, height: 844 });
    for (const part of ["#overall", "#period"]) {                                                // gross on top, below it two columns of the same width
      const [gross, net, cost, orders, fee] = await boxes(part);
      expect([net.x, orders.x]).toEqual([gross.x, gross.x]);
      expect(fee.x).toBe(cost.x);
      expect([cost.y, fee.y]).toEqual([net.y, orders.y]);
      expect(cost.width).toBeCloseTo(net.width, 0);
      expect(cost.right).toBeCloseTo(gross.right, 0);
    }
    await page.setViewportSize({ width: 1280, height: 800 });                                    // one row, the same gap everywhere, up to the edge
    const all = await boxes("#overall"), edge = (await page.locator("#overall .numbers").boundingBox())!;
    expect(new Set(all.map((b) => b.y)).size).toBe(1);
    const gaps = all.slice(1).map((b, i) => b.x - all[i].right);
    expect(Math.max(...gaps) - Math.min(...gaps)).toBeLessThan(1);
    expect(all[4].right).toBeCloseTo(edge.x + edge.width, 0);
  });

  test("analytics without JavaScript: every year and the two date boxes are there", async ({ browser }, info) => {
    const old = `Plain ${info.project.name}`;
    sql(`INSERT INTO orders (customer_name, order_date, items, total, status) VALUES ('${old}', '2026-03-15', 'x', 700, 'delivered')`);
    try {
      const context = await browser.newContext({ storageState: AUTH.admin, javaScriptEnabled: false }), page = await context.newPage();
      await page.goto("/analytics?year=2027&month=1");
      await page.locator(".datebar .filterbox > summary").click();
      await expect(page.getByRole("link", { name: "All of 2026" })).toBeVisible();
      await expect(page.getByRole("link", { name: "All of 2027" })).toBeVisible();
      await page.getByText("Pick a day or dates").click();
      await page.getByLabel("From").fill("2027-01-22");
      await page.getByLabel("To").fill("2027-01-23");
      await page.getByRole("button", { name: "Apply" }).click();
      await expect(page.locator("#period-name")).toHaveText("01/22/2027 – 01/23/2027");
      await context.close();
    } finally {
      tidyUp(old);
    }
  });

  test("analytics: long lists have pages, and Next stays at the list", async ({ page }, info) => {
    const name = "Days check", post = (url: string, form: any) => page.request.post(url, { form });
    try {
      for (let d = 1; d <= 12; d++)
        await post("/orders/new", { customer_name: name, contact: "09171234567", order_date: `2027-04-${String(d).padStart(2, "0")}`,
                                    product_id: 1, qty: 1, price: 300, delivery_fee: 0, down_payment: 0 });
      deliver(name);
      await page.goto("/analytics?year=2027&month=4");
      const days = page.locator("#days"), rows = days.locator("tbody tr");
      await days.locator("summary").click();
      await expect(rows).toHaveCount(10);
      await checkPage(page, info, "admin-analytics-paged");
      await days.getByRole("link", { name: /next/i }).click();
      await expect(rows).toHaveCount(2);
      await expect(days).toContainText("Page 2 of 2");
      await expect(days.getByRole("heading")).toBeInViewport();                        // not back at the top
      await expect(page.locator(".plot .mark").first()).toBeAttached();
      await expect(page.locator(".plot").first().locator(".mark")).toHaveCount(12);     // the plot shows every day
      await page.locator(".datebar .filterbox > summary").click();                     // new dates: back at the top, at the new numbers
      await page.getByText("Pick a day or dates").click();
      await page.getByRole("button", { name: "Apply" }).click();
      await expect(page).toHaveURL(/from=2027-04-01&to=2027-04-30$/);
      await expect(page.locator("#period dd").first()).toBeInViewport();
      await page.goBack();
      await days.getByRole("link", { name: /previous/i }).click();
      await expect(rows).toHaveCount(10);
    } finally {
      tidyUp(name);
    }
  });

  test("analytics plots: pointing at or tapping a bar says its amount", async ({ page }) => {
    await page.goto("/analytics?year=2027&month=1");
    const plot = page.locator(".plot").first(), svg = plot.locator(".bars"), says = plot.locator(".says");
    await expect(page.locator(".plot")).toHaveCount(1);
    const total = page.locator("#period dd").first();                                    // a big amount stays on one line
    await total.evaluate(e => { e.textContent = "₱12,345,678.00"; });
    expect((await total.boundingBox())!.height).toBeLessThan(40);
    expect(await total.evaluate(e => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(0);     // and inside its box
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    await expect(plot.locator("g")).toHaveCount(31);
    await expect(plot.locator(".mark")).toHaveCount(1);
    await plot.evaluate((e) => e.scrollIntoView({ block: "center" }));                    // on a phone it is below the tiles
    const at = async (day: number) => { const b = (await svg.boundingBox())!; return [b.x + b.width * (day - .5) / 31, b.y + 100] as const; };
    await page.mouse.move(...await at(8));
    await expect(says).toHaveText("01/08/2027: ₱0.00, 0 orders");                        // two orders, not delivered yet
    await page.mouse.move(...await at(22));
    await expect(says).toHaveText("01/22/2027: ₱10,800.00, 1 order");
    await expect(plot.locator("g.on")).toHaveCount(1);
    const mark = (await plot.locator("g.on .mark").boundingBox())!, [x] = await at(22);
    expect(Math.abs(mark.x + mark.width / 2 - x)).toBeLessThan(2);                       // the bar is where one points
    await page.mouse.move(5, 5);
    await expect(says).toHaveText("Tap a bar to see its amount.");
  });

  test("every page fits every phone and tablet, and an iPhone does not zoom in on a box", async ({ page, browser }, info) => {
    test.skip(info.project.name !== "chromium-phone-light", "sets its own sizes: once is enough");
    test.setTimeout(120_000);
    const widths = [320, 360, 375, 390, 412, 430, 600, 744, 768, 820, 1024, 1180];
    const fits = async (p: typeof page, name: string) => {
      for (const width of widths) {
        await p.setViewportSize({ width, height: 800 });
        const wrong = await p.evaluate(() => {
          const wide = document.documentElement.clientWidth, seen = (e: Element) => e.checkVisibility() && e.getBoundingClientRect().width > 0;
          const all = [...document.querySelectorAll("main *, dialog[open] *")].filter(seen), found: string[] = [];
          if (document.documentElement.scrollWidth > wide) found.push("scrolls sideways");
          const open = document.querySelector("dialog[open]");
          if (open && open.scrollWidth > open.clientWidth) found.push("the pop-up scrolls sideways");
          for (const e of all) {
            const r = e.getBoundingClientRect(), what = `${e.tagName} ${(e as HTMLInputElement).name || e.className}`;
            if (!e.closest("svg, .unseen") && (r.right > wide + 1 || r.left < -1)) found.push(`${what} is outside`);
            if (!e.matches("input, select, textarea") || e.matches("[type=checkbox], [type=radio]")) continue;
            if (parseFloat(getComputedStyle(e).fontSize) < 16) found.push(`${what} has text under 16px`);      // the iPhone's limit
            if (e.matches("[type=date], [type=time]") && getComputedStyle(e).appearance !== "none") found.push(`${what} has the phone's own size`);
          }
          for (const t of document.querySelectorAll(".stats table"))
            if (t.getBoundingClientRect().right > t.parentElement!.getBoundingClientRect().right + 1) found.push(`the table in ${t.parentElement!.id || "a card"} is too wide`);
          for (const svg of document.querySelectorAll(".bars")) {
            const edge = getComputedStyle(svg).overflow === "visible" ? svg.closest(".card")! : svg;
            for (const t of svg.querySelectorAll("text")) if (t.getBoundingClientRect().right > edge.getBoundingClientRect().right) found.push(`the label ${t.textContent} is cut off`);
          }
          for (const dd of document.querySelectorAll(".numbers dd")) if (dd.scrollWidth > dd.clientWidth + 1) found.push("an amount is wider than its box");
          for (const a of document.querySelectorAll(".money-table th a, .quick a, .months a, #period-name")) {
            if (!seen(a)) continue;                                  // in a closed panel
            const text = document.createRange();
            text.selectNodeContents(a);
            if (new Set([...text.getClientRects()].map((r) => Math.round(r.top))).size > 1) found.push(`${a.textContent} is split`);
          }
          return found;
        });
        expect(wrong, `${name} at ${width}px`).toEqual([]);
      }
    };
    const out = await browser.newContext({ storageState: { cookies: [], origins: [] } });
    const login = await out.newPage();
    await login.goto("/login");
    await fits(login, "login");
    await out.close();
    for (const path of ["/calendar?day=2027-01-08", "/orders", "/orders/new", "/orders/1", "/orders/1/edit", "/products", "/analytics?year=2027&month=1", "/analytics?year=2027&month=4", "/analytics?from=2026-12-15&to=2027-12-15",
                        "/accounts", "/activity"]) {
      await page.goto(path);
      if (path === "/orders" || path.startsWith("/analytics?from")) await page.locator(".filterbox > summary").click();
      await page.locator("details.stats:not([open]) > summary").evaluateAll((e) => e.forEach((s) => (s as HTMLElement).click()));
      await expect(page.locator("main")).toBeVisible();
      await page.locator(".money-table td:not(:nth-child(2)), .numbers dd").evaluateAll((e) => e.forEach((td) => { td.textContent = "₱1,253,880.00"; }));      // a good year
      await fits(page, path);
    }
    await page.goto("/orders?q=Ana");
    await page.getByRole("link", { name: "Ana Reyes" }).first().click();
    await expect(page.locator("dialog[open]")).toContainText("Ana Reyes");
    await fits(page, "an order in the pop-up");
    await page.locator("dialog[open]").getByRole("link", { name: /edit/i }).click();
    await expect(page.locator("dialog[open] form.order")).toBeVisible();
    await fits(page, "the edit form in the pop-up");
  });

  test("the word on the Restore button is never split", async ({ page }) => {
    const name = `10oz Plastic Cups ${test.info().project.name}`;
    sql(`INSERT INTO products (name, price, deleted_at) VALUES ('${name}', 5, '2027-01-01T10:00')`);
    try {
      for (const width of [320, 375, 390, 430]) {
        await page.setViewportSize({ width, height: 800 });
        await page.goto("/products");
        const button = page.getByRole("button", { name: `Restore ${name}` });
        expect((await button.boundingBox())!.height, `at ${width}px`).toBeLessThan(50);      // one line
      }
    } finally {
      sql(`DELETE FROM products WHERE name = '${name}'`);
    }
  });

  test("product cost: the net says what is missing, the first cost fills it in, and a wrong one can be corrected", async ({ page }, info) => {
    const name = `Halo ${info.project.name}`, tile = (t: string) => page.locator("#period dl > div", { hasText: t }).locator("dd");
    const item = page.locator(".item", { has: page.locator(`[name="name"][value="${name}"]`) }), cost = item.getByLabel("Cost ₱");
    const past = item.getByRole("checkbox", { name: "Use this cost in orders already made too" });
    const month = "/analytics?year=2028&month=2", note = page.locator("#no-cost");
    const save = async () => { await page.getByRole("button", { name: "Save changes" }).click(); await expect(page.locator(".toast")).toContainText("Products saved."); };
    try {
      await page.goto("/products");
      const add = page.locator("form.product");
      await add.getByLabel("New product").fill(name);
      await add.getByLabel("Price ₱").fill("100");
      await add.getByRole("button", { name: "Add product" }).click();                        // the cost may be left out
      await expect(item).toBeVisible();
      await expect(past).toHaveCount(0);
      await page.goto("/orders/new?date=2028-02-03");
      await fillOrder(page, name, "100");
      await page.selectOption('[name="product_id"]', { label: name });
      await page.fill('[name="qty"]', "5");
      await page.click('form.order button[type="submit"]');
      await expect(page).toHaveURL(/calendar/);
      deliver(name);
      await page.goto(month);
      await expect(tile("Net")).toHaveText("₱500");
      await expect(note).toContainText(`The net, overall and for February 2028, is too high. There is no cost yet for: ${name}.`);
      await page.waitForTimeout(3500);                                                       // it is no message that goes away
      await checkPage(page, info, "admin-analytics-no-cost");
      await note.getByRole("link").click();
      await cost.fill("1.234");
      await page.getByRole("button", { name: "Save changes" }).click();
      await expect(item.locator(".error")).toHaveText("At most 2 decimals, like 99.50.");
      const tops = await item.locator(".money input").evaluateAll((e) => e.map((i) => i.getBoundingClientRect().top));
      expect(tops[0]).toBe(tops[1]);                                                         // the message moves neither box
      await cost.fill("60");
      await save();
      await page.goto(month);
      await expect(note).toHaveCount(0);
      await expect(tile("Cost")).toHaveText("₱300");
      await expect(tile("Net")).toHaveText("₱200");
      await page.goto("/products");
      await cost.fill("70");
      await save();
      await page.goto(month);
      await expect(tile("Net")).toHaveText("₱200");                           // a new cost is for new orders
      await page.goto("/products");
      await past.check();
      const send = page.getByRole("button", { name: "Save changes" });
      await send.click();
      expect(await answer(page, false)).toContain(`Change the cost in orders already made? Every order with ${name} gets the cost on this page`);
      await expect(past).toBeChecked();                                                      // "no" saved nothing
      await send.click();
      await answer(page, true);
      await expect(page.locator(".toast")).toContainText("Products saved.");
      await expect(past).not.toBeChecked();
      await page.goto(month);
      await expect(tile("Net")).toHaveText("₱150");
      await page.goto("/products");
      await cost.fill("");                                                                   // known once: 0 or more, not empty
      await page.getByRole("button", { name: "Save changes" }).click();
      await expect(item.locator(".error")).toHaveText("Type the cost, or 0 if it costs nothing.");
    } finally {
      tidyUp(name);
      sql(`DELETE FROM order_items USING products p WHERE p.id = product_id AND p.name = '${name}'; DELETE FROM products WHERE name = '${name}'`);
    }
  });

  test("the browser offers to install the app", async ({ page }) => {
    await page.goto("/calendar");
    const cdp = await page.context().newCDPSession(page);
    const { installabilityErrors } = await cdp.send("Page.getInstallabilityErrors");
    // Test windows are private ones, where nothing can be installed; that is the only allowed reason.
    expect(installabilityErrors.map(e => e.errorId).filter(id => id !== "in-incognito")).toEqual([]);
    const { errors, data } = await cdp.send("Page.getAppManifest");
    expect(errors).toEqual([]);
    expect(JSON.parse(data!).name).toBe("Gulaman Express");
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
      if (name === "price") await field.fill("");
      else { await expect(field, name).toHaveValue("0"); await (page.viewportSize()!.width < 600 ? field.tap() : field.click()); }                // the 0 is replaced, not added to
      await field.pressSequentially("-1e5a00.5+0");
      await expect(field, name).toHaveValue("1500.50");
    }
  });

  test("product rows: price fills in, total follows, saved the same", async ({ page }) => {
    const total = page.locator("#sum-total"), sums = page.locator(".sums dd:visible");
    const name = `Rows ${test.info().project.name}`;
    await page.goto("/orders/new?date=2027-01-15");
    await expect(page.locator('[name="product_id"] option')).toHaveText(["Choose a product", "Gulaman", "Leche flan", "Sago (summer only)"]);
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
    await expect(sums).toHaveText(["₱1,200.00", "₱0.30", "₱50.00", "− ₱200.00", "₱1,050.30"]);
    await expect(total).toHaveText("₱1,050.30");
    await page.getByRole("button", { name: /add another product/i }).click();
    await page.getByRole("button", { name: /remove this product/i }).last().click();
    await expect(page.locator(".line")).toHaveCount(2);
    await page.click('form.order button[type="submit"]');
    await expect(page.locator("main > .flash")).toContainText("Order added.");
    await page.goto(await orderPage(page, name));
    await expect(sums).toHaveText(["₱1,200.00", "₱0.30", "₱50.00", "− ₱200.00", "₱1,050.30"]);
    await expect(page.locator("dd.bal")).toHaveText("₱1,050.30");                // the server's own sum
    tidyUp(name);
  });

  test("create, edit, cancel an order on its own page", async ({ page }) => {
    const name = `Flow ${test.info().project.name}`;
    await page.goto("/orders/new?date=2027-01-15");
    await fillOrder(page, name, "100");
    await page.click('form.order button[type="submit"]');
    await expect(page).toHaveURL(/\/calendar\?day=2027-01-15$/);                // the day it is on
    await page.goto(await orderPage(page, name));
    await page.getByRole("link", { name: /edit/i }).click();
    await page.fill('[name="qty"]', "2");
    await page.click('form.order button[type="submit"]');
    await expect(page.locator("body")).toContainText("₱200.00");
    await expect(page.getByText("Cancel order")).toHaveCount(0);                 // cancelling is a status in the form
    await page.getByRole("link", { name: /edit/i }).click();
    await page.getByLabel("Status").selectOption("cancelled");
    const reason = page.getByLabel("Reason"), yes = page.getByRole("button", { name: "Save changes" });
    await yes.click();
    await expect(page.locator("form.order .error")).toHaveText("Type the reason.");
    await reason.fill("   ");
    await yes.click();
    await expect(page.locator("form.order .error")).toHaveText("Type the reason.");
    await reason.fill("They backed out");
    await yes.click();
    await expect(page.locator("main > .flash.cancelled")).toHaveText(/'s order marked as cancelled\.$/);
    await expect(page.locator("main")).toContainText("They backed out");
    await page.goto("/calendar?day=2027-01-15");
    await expect(page.locator(".dayorders")).not.toContainText(name);
    tidyUp(name);
  });
});

test.describe("viewer", () => {
  test.use({ storageState: AUTH.viewer });

  test("pages without add, edit or cancel", async ({ page }, info) => {
    await page.goto(JAN + "&day=2027-01-08");                  await checkPage(page, info, "viewer-calendar");
    await page.goto("/orders");                                await checkPage(page, info, "viewer-orders");
    await page.goto("/orders/1");                              await checkPage(page, info, "viewer-detail", { mask: MASK });
    for (const label of [/edit/i, /cancel/i, /new order|add order/i, /products/i, /analytics/i, /accounts/i, /activity/i])
      await expect(page.getByRole("link", { name: label }).or(page.getByRole("button", { name: label }))).toHaveCount(0);
    expect((await page.request.get("/orders/new")).status()).toBe(403);
    expect((await page.request.get("/products")).status()).toBe(403);
    expect((await page.request.get("/analytics")).status()).toBe(403);
    expect((await page.request.post("/orders/1/edit", { form: { status: "cancelled", cancel_reason: "x" } })).status()).toBe(403);
  });

  test("logout, then Back does not show orders", async ({ page, context }) => {
    await context.clearCookies();                              // a login of its own: logging out ends it for good
    await login(page, "viewer");
    await page.goto("/orders");
    await page.getByRole("button", { name: /logout/i }).click();
    await expect(page).toHaveURL(/\/login/);
    await page.goBack();
    await page.reload();
    await expect(page).toHaveURL(/\/login/);
  });
});
