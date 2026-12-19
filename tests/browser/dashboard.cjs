/* Run with Playwright and @axe-core/playwright available to Node. */
"use strict";

const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium, webkit } = require("playwright");
const { AxeBuilder } = require("@axe-core/playwright");

const root = path.resolve(__dirname, "../..");
const examples = path.join(root, "examples");
const cli = process.env.ENDNEXT_BIN || "endnext";
const output = process.env.ENDNEXT_REVIEW_OUTPUT;
const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "EndNext browser review "));
const contract = path.join(examples, "items.openapi.json");

function run(status, ...args) {
  const result = spawnSync(cli, args, { cwd: temporary, encoding: "utf8" });
  if (result.error) throw result.error;
  assert.equal(result.status, status, args.join(" ") + "\n" + result.stderr);
  return result.stdout;
}

function save(name, status, ...args) {
  const file = path.join(temporary, name);
  fs.writeFileSync(file, run(status, ...args, "--format", "json"));
  return file;
}

function dashboard(name, current, baseline, deliver = false) {
  const file = path.join(deliver && output ? output : temporary, name + ".html");
  const options = baseline ? ["--baseline", baseline] : [];
  assert.equal(run(0, "dashboard", current, ...options, "--output", file), "");
  return pathToFileURL(file).href;
}

function fixtures() {
  const pass = path.join(examples, "item-pass.json");
  const fail = path.join(examples, "item-fail.json");
  const baseline = save("baseline.json", 0, "check", contract, pass);
  const current = save("current.json", 1, "check", contract, fail);
  const plan = path.join(temporary, "plan.toml");
  const primary = path.join(temporary, "primary.json");
  const secondary = path.join(temporary, "secondary.json");
  fs.copyFileSync(path.join(examples, "items-suite.toml"), plan);
  fs.copyFileSync(pass, primary);
  fs.copyFileSync(pass, secondary);
  const suite = save("suite baseline.json", 0, "suite", contract, plan);
  fs.unlinkSync(secondary);
  fs.copyFileSync(fail, primary);
  const mixed = save("suite mixed.json", 1, "suite", contract, plan);

  const empty = path.join(temporary, "empty.toml");
  fs.writeFileSync(empty, "select = []\n");
  const zero = save("zero.json", 2, "suite", contract, empty);

  const sentinel = JSON.parse(fs.readFileSync(current, "utf8"));
  sentinel.operation.path_template = "/items/" + "long".repeat(700);
  sentinel.assertions[0].field = "/" + "quantity".repeat(600);
  sentinel.assertions[0].reason = '<img src="https://example.invalid/marker" onerror="alert(1)">';
  const long = path.join(temporary, "long evidence.json");
  fs.writeFileSync(long, JSON.stringify(sentinel));

  return {
    sample: dashboard("review", current, baseline, true),
    single: dashboard("review-single", current, null, true),
    mixed: dashboard("review-mixed", mixed, suite, true),
    zero: dashboard("review-empty", zero, zero),
    long: dashboard("review-long", long),
  };
}

async function open(browser, url, options) {
  const context = await browser.newContext({ offline: true, ...options });
  const page = await context.newPage();
  const remote = [];
  const errors = [];
  page.on("request", request => {
    if (/^https?:/i.test(request.url())) remote.push(request.url());
  });
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (message.type() === "error") errors.push(message.text());
  });
  await page.goto(url);
  return { page, async close() {
    assert.deepEqual(remote, []);
    assert.deepEqual(errors, []);
    await context.close();
  } };
}

async function screenshot(page, filename) {
  if (output) await page.screenshot({ path: path.join(output, filename + ".png") });
}

async function noHorizontalOverflow(page) {
  const dimensions = await page.evaluate(() => ({
    content: document.documentElement.scrollWidth,
    viewport: window.innerWidth,
  }));
  assert.ok(dimensions.content <= dimensions.viewport, JSON.stringify(dimensions));
}

async function visible(locator) {
  await locator.waitFor({ state: "visible" });
  return locator;
}

async function accessibility(page, label) {
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  assert.deepEqual(result.violations.map(({ id, nodes }) =>
    ({ id, nodes: nodes.map(node => node.target) })), [], label);
}

async function runFlows(engine, urls) {
  const browser = await engine.launch();
  const isChromium = engine === chromium;
  try {
    const desktop = await open(browser, urls.sample, {
      viewport: { width: 1440, height: 1000 }, colorScheme: "dark",
    });
    const { page } = desktop;
    await visible(page.getByRole("heading", { name: "Comparison", exact: true }));
    assert.match(await page.locator(".comparison-status").innerText(), /Blocking regressions Yes/);
    const table = page.getByRole("table", { name: "Changes" });
    assert.match(await table.ariaSnapshot(), /columnheader "Baseline → current"/);
    assert.match(await table.innerText(), /PASS\s+→\s+to\s+FAIL/);
    assert.match(await page.locator("#comparison .detail[data-selected]").innerText(),
      /\/quantity[\s\S]*integer[\s\S]*string[\s\S]*item-fail.json/);
    if (isChromium) {
      await screenshot(page, "dashboard-desktop");
      await accessibility(page, "desktop dark");
    }
    await page.getByText("Baseline evidence").click();
    await visible(page.getByText("item-pass.json", { exact: true }));
    await page.getByRole("link", { name: "Results", exact: true }).click();
    const search = page.getByRole("searchbox", { name: "Search" });
    await search.fill("get /items/{id} quantity response.body");
    await page.keyboard.press("Tab");
    if (isChromium) assert.equal(await page.locator(":focus").getAttribute("id"), "results-status");
    await page.getByLabel("Verdict").selectOption("FAIL");
    await page.locator("#results").getByLabel("Source").selectOption("imported_fixture");
    const results = page.getByRole("table", { name: "Assertion register" });
    assert.equal(await results.locator("tbody tr:visible").count(), 1);
    const resultLink = results.getByRole("link").first();
    await resultLink.press("Enter");
    assert.equal(await page.locator(":focus").evaluate(el => el.tagName), "H3");
    await page.getByRole("link", { name: "Back to assertions" }).press("Enter");
    await page.waitForFunction(() => document.activeElement?.closest("tr")?.id === "results-row-0");
    assert.equal(await search.inputValue(), "get /items/{id} quantity response.body");
    await search.fill("no-such-criterion");
    await visible(page.getByText("No matches. Clear filters to see all assertions."));
    assert.match(await page.getByRole("status").innerText(), /0 of 4/);
    await page.getByRole("button", { name: "Clear filters" }).click();
    await page.waitForFunction(() => document.activeElement.id === "results-query");
    assert.equal(await results.locator("tbody tr:visible").count(), 4);
    await desktop.close();

    const mobile = await open(browser, urls.mixed, {
      viewport: { width: 375, height: 900 }, colorScheme: "light", hasTouch: true,
    });
    assert.match(await mobile.page.locator(".comparison-status").innerText(),
      /Blocking regressions Yes[\s\S]*Incomplete verification Yes/);
    await noHorizontalOverflow(mobile.page);
    const breakdown = mobile.page.locator(".comparison-breakdown");
    assert.equal(await breakdown.getAttribute("open"), null);
    await breakdown.locator("summary").first().click();
    await visible(breakdown.locator(".counts"));
    await breakdown.locator("summary").first().click();
    const mobileSearch = mobile.page.getByRole("searchbox", { name: "Search" });
    await mobileSearch.fill("item-secondary response.body.schema");
    const row = mobile.page.getByRole("table", { name: "Changes" }).getByRole("link");
    await visible(row);
    await row.press("Enter");
    const selected = mobile.page.locator(".detail[data-selected]:visible");
    await visible(selected.getByText("This check is missing from the current report."));
    await visible(selected.getByText("secondary.json", { exact: true }));
    assert.equal(await mobileSearch.isVisible(), false);
    if (isChromium) {
      await screenshot(mobile.page, "dashboard-mobile-unverified");
      await accessibility(mobile.page, "mobile light detail");
    }
    await mobile.page.goBack();
    await visible(row);
    await mobile.page.waitForFunction(() => document.activeElement?.matches("#comparison tr [data-detail-link]"));
    assert.equal(await mobileSearch.inputValue(), "item-secondary response.body.schema");
    await mobile.page.getByRole("button", { name: "Clear filters" }).click();
    await mobile.page.waitForFunction(() => document.activeElement?.id === "comparison-query");
    if (isChromium) {
      await mobileSearch.blur();
      await mobile.page.evaluate(() => window.scrollTo(0, 0));
      await screenshot(mobile.page, "dashboard-mobile");
    }
    await mobile.close();

    const disabled = await open(browser, urls.sample, { javaScriptEnabled: false });
    await visible(disabled.page.getByRole("heading", { name: "Comparison", exact: true }));
    await disabled.page.getByRole("table", { name: "Changes" }).getByRole("link").click();
    await visible(disabled.page.getByText("Observed evidence", { exact: true }).first());
    assert.match(await disabled.page.locator("#comparison-detail-0").innerText(), /integer[\s\S]*string/);
    await disabled.close();

    const empty = await open(browser, urls.zero);
    await visible(empty.page.getByText("No checks have executed verdicts in both reports."));
    await empty.page.getByRole("link", { name: "Results", exact: true }).click();
    await visible(empty.page.getByText("No cases in this report."));
    await empty.close();

    const stress = await open(browser, urls.long, {
      viewport: { width: 375, height: 850 }, colorScheme: "light", reducedMotion: "reduce",
    });
    await stress.page.getByRole("table").getByRole("link").first().press("Enter");
    await noHorizontalOverflow(stress.page);
    const evidence = stress.page.locator(".detail[data-selected]");
    assert.ok((await evidence.locator(".detail-field").textContent()).endsWith("quantity".repeat(600)));
    assert.ok((await evidence.innerText()).includes('onerror="alert(1)"'));
    assert.equal(await evidence.locator("img").count(), 0);
    await stress.close();

    if (isChromium) {
      for (const [width, scheme, forcedColors] of [
        [375, "dark", "none"], [768, "light", "none"], [1024, "dark", "none"],
        [1440, "light", "none"], [720, "light", "active"],
      ]) {
        const size = await open(browser, urls.sample, {
          viewport: { width, height: 900 }, colorScheme: scheme, forcedColors,
        });
        await noHorizontalOverflow(size.page);
        if (width === 720) {
          await size.page.evaluate(() => { document.documentElement.style.zoom = "2"; });
          await noHorizontalOverflow(size.page);
        }
        if (width === 375) {
          await size.page.getByRole("table").getByRole("link").first().press("Enter");
          await screenshot(size.page, "dashboard-mobile-detail");
        } else {
          await screenshot(size.page, `dashboard-${width}-${scheme}`);
        }
        if (width === 1440) await accessibility(size.page, "desktop light");
        await size.close();
      }
    }
    console.log(`${engine.name()} ${browser.version()}: offline, evidence, filters, focus, and reflow passed`);
  } finally {
    await browser.close();
  }
}

async function main() {
  const urls = fixtures();
  const engines = process.env.ENDNEXT_ENGINE === "chromium" ? [chromium] :
    process.env.ENDNEXT_ENGINE === "webkit" ? [webkit] : [chromium, webkit];
  for (const engine of engines) await runFlows(engine, urls);
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
}).finally(() => fs.rmSync(temporary, { recursive: true, force: true }));
