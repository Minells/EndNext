/* Browser acceptance using a fresh desktop data directory and a synthetic API. */
"use strict";

const assert = require("node:assert/strict");
const {execFileSync, spawn} = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const {once} = require("node:events");
const {chromium, webkit} = require("playwright");
const {AxeBuilder} = require("@axe-core/playwright");

const root = path.resolve(__dirname, "../..");
const python = process.env.ENDNEXT_PYTHON || path.join(root, ".venv/bin/python");
const executable = process.env.ENDNEXT_DESKTOP || python;
const args = process.env.ENDNEXT_DESKTOP ? [] : ["-I", "-m", "endnext_desktop"];
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "endnext-desktop-"));
const shots = process.env.ENDNEXT_SCREENSHOTS || path.join(scratch, "screenshots");
fs.mkdirSync(shots, {recursive: true});
const regression = path.join(scratch, "regression");
const slowCase = path.join(scratch, "slow-case");
const kids = new Set();
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

function processFor(exe, args, env = {}) {
  const proc = spawn(exe, args, {cwd: scratch, env: {...process.env, ...env}, stdio: ["ignore", "pipe", "inherit"]});
  kids.add(proc);
  proc.once("exit", () => kids.delete(proc));
  return proc;
}

async function start(directory) {
  fs.mkdirSync(directory, {recursive: true});
  const lock = path.join(directory, "instance.lock");
  fs.rmSync(lock, {force: true});
  const proc = processFor(executable, args, {ENDNEXT_DATA_DIR: directory, ENDNEXT_NO_BROWSER: "1"});
  for (let attempt = 0; attempt < 120; attempt++) {
    if (proc.exitCode != null) throw Error(`Desktop exited with status ${proc.exitCode}`);
    if (fs.existsSync(lock)) {
      const port = Number(fs.readFileSync(lock, "utf8"));
      if (port) return {proc, url: `http://127.0.0.1:${port}`};
    }
    await delay(100);
  }
  throw Error("Desktop did not open a loopback port.");
}

async function stop(proc) {
  const exit = once(proc, "exit");
  proc.kill();
  await exit;
}

async function visible(locator) {
  await locator.waitFor({state: "visible"});
  return locator;
}

async function connect(page, target) {
  await page.getByLabel("Local service URL").fill(target);
  await page.getByRole("button", {name: "Connect API", exact: true}).click();
}

async function runLive(page) {
  await page.getByRole("button", {name: "Review live run"}).click();
  await page.getByRole("checkbox", {name: /I authorize/}).check();
  await page.getByRole("button", {name: "Run selected cases"}).click();
  await visible(page.getByRole("heading", {name: "Case evidence"}));
}

async function accessibility(page) {
  const results = await new AxeBuilder({page}).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  assert.deepEqual(results.violations.map(item => [item.id, item.nodes.map(node => node.target)]), []);
}

async function captureMatrix(page, engine, label) {
  if (process.env.ENDNEXT_VISUAL_MATRIX !== "1") return;
  const viewport = page.viewportSize();
  const theme = await page.evaluate(() => matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const folder = path.join(shots, "matrix");
  fs.mkdirSync(folder, {recursive: true});
  for (const [width, height] of [[375, 800], [768, 900], [1440, 900]]) {
    await page.setViewportSize({width, height});
    for (const colorScheme of ["light", "dark"]) {
      await page.emulateMedia({colorScheme, reducedMotion: "reduce"});
      await page.evaluate(async () => { await document.fonts.ready; window.scrollTo(0, 0); });
      const filename = `${engine}-${label}-${width}-${colorScheme}`;
      await page.screenshot({path: path.join(folder, filename + ".png")});
      const overflow = () => page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
      assert.equal(await overflow(), false, `${filename} horizontal overflow`);
      if (width === 375) await accessibility(page);
      if (width !== 1440) continue;
      await page.evaluate(() => { document.documentElement.style.zoom = "2"; window.scrollTo(0, 0); });
      await page.screenshot({path: path.join(folder, filename + "-zoom-200.png")});
      assert.equal(await overflow(), false, `${filename} zoom overflow`);
      await page.evaluate(() => { document.documentElement.style.zoom = ""; });
    }
  }
  await page.setViewportSize(viewport);
  await page.emulateMedia({colorScheme: theme, reducedMotion: "no-preference"});
}

async function verifyGuidedHome(page) {
  const normalViewport = page.viewportSize();
  await page.setViewportSize({width: 375, height: 800});
  await accessibility(page);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  const started = performance.now();
  const example = page.getByRole("link", {name: "Try an offline example"});
  await example.focus();
  await page.keyboard.press("Enter");
  const summary = page.getByRole("region", {name: "Verification summary"});
  await visible(summary.getByRole("heading", {name: /New failure.*quantity.*text.*whole number/}));
  console.log(`Offline example opened in ${Math.round(performance.now() - started)} ms`);
  await page.getByRole("link", {name: "Known problem"}).click();
  await visible(summary.getByRole("heading", {name: /Existing failure/}));
  await page.getByRole("link", {name: "Partial response"}).click();
  await visible(summary.getByRole("heading", {name: /need evidence/}));
  await visible(summary.getByText(/Inconclusive checks: 1/));
  await page.getByRole("link", {name: "Import your OpenAPI file"}).press("Enter");
  const contractFile = await visible(page.getByLabel("OpenAPI file", {exact: true}));
  assert.equal(await contractFile.evaluate(input => document.activeElement === input), true);
  await page.getByText("Open a saved result", {exact: true}).press("Enter");
  const file = page.getByLabel("EndNext evidence JSON");
  const upload = data => file.setInputFiles({name: "saved.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(data))});
  await upload({schema_version: "invalid"});
  await page.getByRole("button", {name: "Read result"}).click();
  await visible(page.getByText("Unsupported EndNext report schema version."));
  await upload({schema_version: "1", case: "saved", operation: {method: "GET", path_template: "/item"},
    source: "imported_fixture", rule: "response.body.schema", verdict: "FAIL", reason: "Wrong type Bearer PRIVATE_CREDENTIAL",
    observation: {status: 200, acquired_at: "2026-03-10T09:30:00Z"},
    observed_type: "string", expectation: "integer", field: "/quantity", raw_body: "PRIVATE_BODY"});
  await page.getByRole("button", {name: "Read result"}).click();
  await visible(summary.getByRole("heading", {name: /^Failed check.*quantity/}));
  await page.evaluate(() => Object.defineProperty(navigator, "clipboard", {configurable: true, value: undefined}));
  await summary.getByRole("button", {name: "Copy summary"}).click();
  const manual = summary.getByLabel("Summary to copy");
  assert.match(await manual.inputValue(), /saved response/);
  assert.match(await manual.inputValue(), /Response acquired: 2026-03-10T09:30:00\+00:00/);
  assert.match(await manual.inputValue(), /Temporary result/);
  assert.doesNotMatch(await manual.inputValue(), /PRIVATE_BODY|PRIVATE_CREDENTIAL|endnext:\/\//);
  await page.evaluate(() => Object.defineProperty(navigator, "clipboard", {configurable: true,
    value: {writeText: async text => { window.copiedSummary = text; }}}));
  await summary.getByRole("button", {name: "Copy summary"}).click();
  await visible(summary.getByText("Summary copied.", {exact: true}));
  assert.match(await page.evaluate(() => window.copiedSummary), /Contract coverage is unavailable/);
  await page.evaluate(() => { delete navigator.clipboard; });
  await accessibility(page);
  await page.getByRole("link", {name: "Back to projects"}).click();
  await visible(page.getByRole("heading", {name: "Connect an API"}));
  assert.equal(await page.locator(".project-row").count(), 0);
  await page.setViewportSize(normalViewport);
}

async function firstOfflineRun(page) {
  await page.getByRole("link", {name: "Try an offline example"}).click();
  await visible(page.getByRole("heading", {name: /New failure.*quantity/}));
  await page.getByRole("link", {name: "Import your OpenAPI file"}).click();
  const examples = path.join(root, "examples/framework_corpus/django-ninja");
  await page.getByLabel("OpenAPI file", {exact: true}).setInputFiles(path.join(examples, "openapi.json"));
  await page.getByRole("button", {name: "Import OpenAPI", exact: true}).click();
  await page.getByRole("button", {name: "Attach response", exact: true}).click();
  await page.getByLabel("Response source").selectOption("file");
  await page.getByLabel("Captured response file").setInputFiles(path.join(examples, "add.json"));
  await page.getByRole("checkbox", {name: /Save this response body/}).check();
  await page.getByRole("button", {name: "Save case"}).click();
  await page.getByRole("button", {name: "Review offline suite"}).click();
  await page.getByRole("button", {name: "Run offline suite", exact: true}).click();
  await visible(page.getByRole("heading", {name: "Case evidence"}));
  await page.getByText("Contract and observed responses", {exact: true}).click();
  await page.getByRole("button", {name: "Compare contract revisions"}).click();
  await visible(page.getByRole("heading", {name: "Contract inventory"}));
  const operation = page.locator(".contract-operation").filter({hasText: "GET /api/add"});
  await operation.locator("summary").click();
  await visible(operation.getByText(/HTTP 200.*application\/json.*body check executed/));
  return new URL(page.url()).hash;
}

async function flow(engine, service) {
  fs.rmSync(regression, {force: true});
  const data = path.join(scratch, engine.name());
  let desktop = await start(data);
  const browser = await engine.launch();
  try {
    const context = await browser.newContext({viewport: {width: 1440, height: 900}, colorScheme: "light", acceptDownloads: true});
    const page = await context.newPage();
    page.setDefaultTimeout(18000);
    const browserErrors = [];
    page.on("pageerror", error => browserErrors.push(error));
    await page.goto(desktop.url);
    await visible(page.getByRole("heading", {name: "Connect an API"}));
    await accessibility(page);
    await page.screenshot({path: path.join(shots, `${engine.name()}-home.png`)});
    await verifyGuidedHome(page);
    if (process.env.ENDNEXT_BROWSER_FLOW === "first-run") {
      const saved = await firstOfflineRun(page);
      await stop(desktop.proc);
      desktop = await start(data);
      await page.goto(desktop.url);
      await page.getByRole("button", {name: "Latest run", exact: true}).click();
      await visible(page.getByRole("heading", {name: "Case evidence"}));
      assert.equal(new URL(page.url()).hash, saved);
      await page.getByText("Run history and baseline", {exact: true}).click();
      await page.getByRole("button", {name: "Browse runs", exact: true}).click();
      await visible(page.locator(`a[href="${saved}"]`).last());
      await page.getByRole("link", {name: "Projects", exact: true}).click();
      await page.getByText("Back up or restore an archive", {exact: true}).click();
      const backup = path.join(scratch, engine.name() + "-backup");
      const restored = path.join(scratch, engine.name() + "-restored");
      await page.getByLabel("New backup folder", {exact: true}).fill(backup);
      await page.getByRole("button", {name: "Create private backup", exact: true}).click();
      await visible(page.getByText("Backup saved in", {exact: false}));
      await page.getByLabel("Saved backup folder", {exact: true}).fill(backup);
      await page.getByLabel("New restored archive folder", {exact: true}).fill(restored);
      await page.getByRole("button", {name: "Restore to a new archive", exact: true}).click();
      await visible(page.getByText("Restored in", {exact: false}));
      await stop(desktop.proc);
      desktop = await start(restored);
      await page.goto(desktop.url + saved);
      await visible(page.getByRole("heading", {name: "Case evidence"}));
      await accessibility(page);
      await captureMatrix(page, engine.name(), "restored");
      console.log(`${engine.name()} ${browser.version()}: offline example, own fixture, second visit and restored archive passed`);
      return;
    }
    await verifyConnectionRecovery(page, service);
    await connect(page, service + "/docs");
    await visible(page.getByRole("heading", {name: "Items", exact: true, level: 1}));
    const hash = new URL(page.url()).hash;
    const operations = page.getByRole("navigation", {name: "Project"}).getByRole("link", {name: "Operations"});
    await visible(page.getByText("4 of 4 operations", {exact: true}));
    await visible(page.getByText("Ready to check GET /items.", {exact: true}));
    await visible(page.getByRole("button", {name: "Set item ID for GET /items/{id}"}));
    await page.getByRole("button", {name: "Review ready cases"}).click();
    await visible(page.getByText("1 selected case is outside this ready-only run."));
    assert.equal(await page.getByRole("checkbox", {name: /I authorize/}).isChecked(), false);
    await verifyOperationFilter(page);
    await verifyBudget(page);
    await verifyCredential(page);
    await accessibility(page);
    await runLive(page);
    await page.getByText("Run details", {exact: true}).click();
    await visible(page.getByText("1 sent · 1/20 attempts"));
    await visible(page.getByText("path parameters missing or invalid", {exact: false}).first());
    await operations.click();
    await page.getByRole("button", {name: "GET /items/{id} Set item ID", exact: true}).click();
    await page.getByRole("button", {name: "Set item ID", exact: true}).click();
    const id = page.getByLabel("id (path, required)");
    assert.equal(await id.evaluate(input => document.activeElement === input), true);
    await id.fill("sample");
    await page.getByRole("button", {name: "Save case"}).click();
    await runLive(page);
    await page.getByText("Run details", {exact: true}).click();
    await visible(page.getByText("2 sent · 2/20 attempts"));
    await page.getByRole("button", {name: "Use previous result as reference"}).click();
    await visible(page.getByText(/4 comparable checks/).first());
    await page.waitForFunction(() => document.activeElement === document.querySelector(".answer-panel h2"));
    await page.getByRole("button", {name: "Use as baseline"}).click();
    await visible(page.getByText("8 comparable checks", {exact: false}));
    await stop(desktop.proc);
    fs.writeFileSync(regression, "demo");
    desktop = await start(data);
    await page.goto(desktop.url + hash);
    await runLive(page);
    await visible(page.getByText("new failure", {exact: false}).first());
    await visible(page.getByText("/quantity", {exact: true}).first());
    await visible(page.getByText("The schema expects integer. The observed JSON type is string.", {exact: true}).first());
    const regressionRoute = new URL(page.url()).hash;
    await page.getByRole("link", {name: "Projects", exact: true}).click();
    const recentChange = page.locator(".recent-change");
    await visible(recentChange.getByText("Failure found", {exact: true}));
    await visible(recentChange.getByText("/quantity", {exact: true}));
    const proof = recentChange.getByRole("link", {name: "Open change evidence"});
    assert.equal(await proof.getAttribute("href"), regressionRoute);
    await proof.focus();
    await proof.press("Enter");
    await visible(page.getByRole("heading", {name: "Case evidence"}));
    await accessibility(page);
    for (const width of [375, 768, 1440]) {
      await page.setViewportSize({width, height: width === 375 ? 800 : 900});
      await page.emulateMedia({colorScheme: width === 768 ? "light" : "dark"});
      const hasOverflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
      assert.equal(hasOverflow, false, `overflow at width ${width}`);
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({path: path.join(shots, `${engine.name()}-regression-${width}.png`)});
      if (width !== 768) {
        const field = await page.getByRole("region", {name: "Verification summary"}).getByRole("heading", {name: /New failure.*\/quantity.*text.*whole number/}).boundingBox();
        assert.ok(field && field.y + field.height < (width === 375 ? 800 : 900), `regression field visible at ${width}px: ${JSON.stringify(field)}`);
      }
      if (width === 375) await accessibility(page);
    }

    await captureMatrix(page, engine.name(), "regression");

    await operations.click();
    await page.getByLabel("Filter operations").fill("/items");
    await visible(page.getByText("2 selected · 2 planned requests · budget 20", {exact: true}));
    await page.screenshot({path: path.join(shots, `${engine.name()}-operations.png`)});
    await captureMatrix(page, engine.name(), "operations");
    await page.getByRole("navigation", {name: "Project"}).getByRole("link", {name: "Runs"}).click();
    await visible(page.getByRole("heading", {name: "Case evidence"}));
    await page.getByRole("button", {name: "Open operation"}).first().click();
    await visible(page.getByLabel("Filter operations"));
    assert.equal(await page.getByLabel("Filter operations").inputValue(), "/items");
    assert.match(await page.evaluate(() => document.activeElement?.dataset.key ?? ""), /GET \/items/);
    await page.getByRole("navigation", {name: "Project"}).getByRole("link", {name: "Runs"}).click();
    await visible(page.getByRole("heading", {name: "Case evidence"}));

    await page.getByText("Export evidence", {exact: true}).click();
    const download = page.waitForEvent("download");
    await page.getByLabel("Export format").selectOption("html");
    await page.getByRole("button", {name: "Download export"}).click();
    const html = await download;
    const output = path.join(scratch, engine.name() + "-export.html");
    await html.saveAs(output);
    const offline = await browser.newContext({offline: true});
    const exported = await offline.newPage();
    await exported.goto("file://" + output);
    await visible(exported.getByText("/quantity", {exact: true}).first());
    await offline.close();

    const copied = page.getByRole("region", {name: "Verification summary"});
    await page.evaluate(() => Object.defineProperty(navigator, "clipboard", {configurable: true, value: undefined}));
    await copied.getByRole("button", {name: "Copy summary"}).click();
    const summary = await copied.getByLabel("Summary to copy").inputValue();
    assert.match(summary, /Response acquired:/);
    assert.match(summary, /Field: \/quantity/);
    assert.match(summary, /Expected: integer/);
    assert.match(summary, /Observed: HTTP 200, JSON string/);
    const localLink = summary.match(/endnext:\/\/result\/[a-f0-9]+\/[a-f0-9]+/)[0];
    const port = Number(new URL(desktop.url).port);
    await stop(desktop.proc);
    const reserved = net.createServer();
    await new Promise((resolve, reject) => reserved.once("error", reject).listen(port, "127.0.0.1", resolve));
    try {
      desktop = await start(data);
      assert.notEqual(new URL(desktop.url).port, String(port));
      const linkTarget = execFileSync(python, ["-I", "-c",
        "import sys; from endnext_desktop import server; server._open = print; sys.exit(server.main(sys.argv[1:]))",
        "--open-result", localLink], {env: {...process.env, ENDNEXT_DATA_DIR: data, ENDNEXT_NO_BROWSER: "0"}}).toString().trim();
      assert.equal(linkTarget, desktop.url + "/" + regressionRoute);
      await page.goto(linkTarget);
      await visible(page.getByRole("heading", {name: "Case evidence"}));
      await visible(page.getByText("/quantity", {exact: true}).first());
      await page.goto(linkTarget.replace(/#[a-f0-9]{32}\//, "#" + "0".repeat(32) + "/"));
      await visible(page.getByRole("heading", {name: "Result unavailable"}));
      await visible(page.getByRole("link", {name: "Back to projects"}));
      await page.goto(linkTarget);
      await visible(page.getByRole("heading", {name: "Case evidence"}));
    } finally {
      await new Promise(resolve => reserved.close(resolve));
    }

    await page.getByRole("button", {name: "Review single-case rerun"}).first().click();
    await page.getByRole("checkbox", {name: /I authorize/}).check();
    await page.getByRole("button", {name: "Run selected cases"}).click();
    await visible(page.getByText("single case", {exact: false}).first());
    await visible(page.getByRole("heading", {name: "Case evidence"}));
    await visible(page.getByText("4 comparable checks", {exact: false}));
    await verifyCancelledRun(page);
    await verifyIncompleteRegression(page);
    await verifyPostCapture(page);
    await verifyOfflineAndResilience(page, desktop.url, engine.name());
    await verifyComparisonStates(page, desktop.url);
    await verifyTrafficImport(page, desktop.url, "har");
    await verifyTrafficImport(page, desktop.url, "postman");
    await verifyMeasured(page, desktop.url, engine.name());
    await verifyPerformance(page, engine.name());
    assert.deepEqual(browserErrors, []);
    console.log(`${engine.name()} ${browser.version()} passed discovery, both visits, offline HTML and a scoped rerun`);
  } finally {
    await browser.close();
    await stop(desktop.proc);
  }
}

async function verifyConnectionRecovery(page, service) {
  const opened = () => visible(page.getByRole("heading", {name: "Items", exact: true, level: 1}));
  const home = async () => {
    await page.getByRole("link", {name: "Projects", exact: true}).click();
    await visible(page.getByRole("heading", {name: "Connect an API"}));
  };
  const previous = service + "/incompatible.json";
  await connect(page, previous);
  await visible(page.getByText(/Only OpenAPI 3.0.x and 3.1.x/));
  assert.equal(await page.getByLabel("Local service URL").getAttribute("aria-invalid"), "true");
  await page.getByRole("button", {name: "Use explicit schema URL"}).click();
  const schema = page.getByLabel("OpenAPI schema URL");
  assert.equal(await schema.inputValue(), previous);
  assert.equal(await schema.evaluate(input => document.activeElement === input), true);
  await schema.fill(service + "/openapi.json");
  await page.getByRole("button", {name: "Connect schema", exact: true}).click();
  await opened();
  await home();
  await connect(page, service);
  await opened();
  await home();
  await connect(page, service + "/service/guide");
  await opened();
  await visible(page.getByRole("button", {name: /GET \/service\/items Ready to review/}));
  await home();
}

async function verifyCredential(page) {
  const nav = page.getByRole("navigation", {name: "Project"});
  await nav.getByRole("link", {name: "Project settings"}).click();
  await page.getByLabel("Profile name").fill("synthetic");
  const credential = page.getByLabel("Bearer credential for this session");
  await credential.fill("invalid token");
  await page.getByRole("button", {name: "Save profile"}).click();
  await visible(page.getByText("Enter a valid bearer credential.", {exact: true}));
  assert.equal(await credential.getAttribute("aria-invalid"), "true");
  assert.equal(await credential.inputValue(), "invalid token");
  await credential.fill("synthetic-token");
  await page.getByRole("button", {name: "Save profile"}).click();
  await visible(page.getByText("Credential set for this session", {exact: true}));
  assert.equal(await page.getByLabel("Bearer credential for this session").inputValue(), "");
  await page.getByRole("button", {name: "Clear credential for synthetic"}).click();
  await visible(page.getByText("No session credential", {exact: true}));
  await nav.getByRole("link", {name: "Operations"}).click();
}

async function verifyOperationFilter(page) {
  const filter = page.getByLabel("Filter operations");
  const detail = page.locator(".operation-detail h2");
  const selected = page.getByText("2 selected · 1 planned request · budget 20", {exact: true});
  await visible(selected);
  const planRequests = [];
  const observePlan = request => {
    if (request.url().endsWith("/api/plan")) planRequests.push(request.postDataJSON());
  };
  page.on("request", observePlan);
  await filter.pressSequentially("/items");
  assert.equal(await filter.evaluate(input => input === document.activeElement), true);
  await visible(page.getByText("3 of 4 operations", {exact: true}));
  assert.equal(await detail.textContent(), "GET /items");
  await page.getByRole("button", {name: "POST /items/search Attach response", exact: true}).click();
  await filter.fill("/items/search");
  await visible(page.getByText("1 of 4 operations", {exact: true}));
  assert.equal(await detail.textContent(), "POST /items/search");
  await filter.fill("no-matching-operation");
  await visible(page.getByText("0 of 4 operations", {exact: true}));
  await visible(page.getByRole("heading", {name: "No matching operations"}));
  await page.getByRole("button", {name: "Clear filter"}).click();
  assert.equal(await filter.evaluate(input => input === document.activeElement), true);
  await visible(selected);
  const long = page.locator(".operation-row").filter({hasText: "HEAD"});
  const method = long.locator(".method");
  assert.equal(await method.evaluate(badge => getComputedStyle(badge).whiteSpace), "nowrap");
  assert.equal(await filter.inputValue(), "");
  page.off("request", observePlan);
  assert.deepEqual(planRequests, [], "filtering asks for no new plan or review ticket");

  await page.getByRole("button", {name: "GET /items/{id} Set item ID", exact: true}).click();
  const selection = page.locator(".case-row").getByRole("checkbox");
  let release;
  const delayed = new Promise(resolve => { release = resolve; });
  let intercepted;
  const first = new Promise(resolve => { intercepted = resolve; });
  const route = async route => {
    const request = route.request().postDataJSON();
    if (!request.summary || request.cases.length !== 1) return route.continue();
    intercepted();
    await delayed;
    await route.continue();
  };
  await page.route("**/api/plan", route);
  try {
    await selection.uncheck();
    await first;
    await selection.check();
    await visible(selected);
    const response = page.waitForResponse(response => response.url().endsWith("/api/plan") &&
      response.request().postDataJSON().cases.length === 1);
    release();
    await (await response).finished();
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await visible(selected);
  } finally {
    release();
    await page.unroute("**/api/plan", route);
  }
}

async function verifyBudget(page) {
  const navigation = page.getByRole("navigation", {name: "Project"});
  for (const budget of [0, 20]) {
    await navigation.getByRole("link", {name: "Project settings"}).click();
    await page.getByLabel("Request budget").fill(String(budget));
    await page.getByRole("button", {name: "Save scope"}).click();
    await visible(page.getByText("Execution scope saved.", {exact: true}));
    await navigation.getByRole("link", {name: "Operations"}).click();
    await visible(page.getByText(`2 selected · ${budget ? "1 planned request" : "0 planned requests"} · budget ${budget}`, {exact: true}));
  }
}

async function verifyCancelledRun(page) {
  const nav = page.getByRole("navigation", {name: "Project"});
  await nav.getByRole("link", {name: "Operations"}).click();
  fs.writeFileSync(slowCase, "wait");
  try {
    await page.getByRole("button", {name: "Review live run"}).click();
    await page.getByRole("checkbox", {name: /I authorize/}).check();
    await page.getByRole("button", {name: "Run selected cases"}).click();
    for (let attempt = 0; attempt < 100 && fs.readFileSync(slowCase, "utf8") !== "request started"; attempt++) await delay(50);
    assert.equal(fs.readFileSync(slowCase, "utf8"), "request started", "cancellation after the first case finished");
    await page.getByRole("button", {name: "Cancel run", exact: true}).click();
    await visible(page.getByText(/Partial run. Evidence covers/));
    await visible(page.getByText("1/1 recorded operations with executed checks · 0/1 recorded operations incomplete", {exact: true}));
    await visible(page.getByText("Comparison incomplete", {exact: true}));
  } finally {
    fs.rmSync(slowCase, {force: true});
  }
}

async function verifyIncompleteRegression(page) {
  const nav = page.getByRole("navigation", {name: "Project"});
  await nav.getByRole("link", {name: "Project settings"}).click();
  await page.getByLabel("Request budget").fill("1");
  await page.getByRole("button", {name: "Save scope"}).click();
  await visible(page.getByText("Execution scope saved.", {exact: true}));
  await nav.getByRole("link", {name: "Operations"}).click();
  await runLive(page);
  await visible(page.getByText("Blocking regression", {exact: true}));
  await visible(page.getByText("Comparison incomplete", {exact: true}));
  await visible(page.getByText("1/2 recorded operations with executed checks · 1/2 recorded operations incomplete", {exact: true}));
  await visible(page.getByText("4 comparable checks · 4 unverified", {exact: true}));
  await page.getByText("Run history and baseline", {exact: true}).click();
  await visible(page.getByLabel("Baseline run"));
  await page.getByRole("link", {name: "Open previous run", exact: true}).click();
  await visible(page.getByRole("heading", {name: "Case evidence"}));
  await visible(page.getByText(/Partial run. Evidence covers/));
}

async function verifyPostCapture(page) {
  const operations = page.getByRole("navigation", {name: "Project"}).getByRole("link", {name: "Operations"});
  await operations.click();
  await page.getByRole("button", {name: "POST /items/search Attach response", exact: true}).click();
  await page.getByRole("button", {name: "Attach response", exact: true}).click();
  await page.getByLabel("Response source").selectOption("file");
  const capture = {case: "captured-search", method: "POST", path_template: "/items/search",
    status: 200, media_type: "application/json", body_state: "complete", expected_status: 200, body: {quantity: 3}};
  await page.getByLabel("Captured response file").setInputFiles({name: "search.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(capture))});
  await page.getByRole("checkbox", {name: /Save this response body/}).check();
  await page.getByRole("button", {name: "Save case"}).click();
  await page.getByRole("button", {name: "Check attached response"}).click();
  await visible(page.getByRole("heading", {name: "Case evidence"}));
  await visible(page.getByText("PASS 4", {exact: true}));
  await visible(page.getByRole("region", {name: "Verification summary"}).getByText(/single case/));
}

async function verifyOfflineAndResilience(page, url, engine) {
  await page.goto(url);
  await page.getByText("Import OpenAPI file", {exact: true}).click();
  await page.getByLabel("OpenAPI file", {exact: true}).setInputFiles(path.join(root, "examples/framework_corpus/django-ninja/openapi.json"));
  await page.getByRole("button", {name: "Import OpenAPI"}).click();
  await visible(page.getByText("Offline project", {exact: true}));
  const link = name => page.getByRole("navigation", {name: "Project"}).getByRole("link", {name, exact: true});
  await page.getByRole("button", {name: "Attach response", exact: true}).click();
  const caseName = await page.getByLabel("Case name").inputValue();
  assert.match(caseName, /^response-get-/);
  await page.getByLabel("Response source").selectOption("file");
  const captured = page.getByLabel("Captured response file");
  const consent = page.getByRole("checkbox", {name: /Save this response body/});
  await captured.setInputFiles(path.join(root, "examples/item-pass.json"));
  await consent.check();
  await page.getByRole("button", {name: "Save case"}).click();
  await visible(page.getByText("Choose a response for this operation. The method and path template must match.", {exact: true}));
  assert.equal(await captured.getAttribute("aria-invalid"), "true");
  await captured.setInputFiles(path.join(root, "examples/framework_corpus/django-ninja/add.json"));
  await consent.uncheck();
  await page.getByRole("button", {name: "Save case"}).click();
  await visible(page.getByText("Confirm that this response can be saved in the project.", {exact: true}));
  await consent.check();
  await page.getByRole("button", {name: "Save case"}).click();
  await visible(page.getByRole("button", {name: "Check attached response"}));
  await page.getByRole("button", {name: "Review offline suite"}).click();
  await page.getByRole("button", {name: "Run offline suite", exact: true}).click();
  await visible(page.getByRole("heading", {name: "Case evidence"}));
  await visible(page.getByText("1/1 project operations with executed assertions", {exact: false}));
  await verifyManualResponseAndBundle(page, link, caseName, engine);
  await link("Resilience").click();
  await page.getByRole("button", {name: "Simulate a scenario", exact: true}).click();
  assert.equal(await page.getByLabel("Upstream loopback origin").count(), 0);
  const templateFile = path.join(root, "examples/resilience-template.toml");
  const template = async () => {
    await previewScenario(page, templateFile);
    await visible(page.getByRole("heading", {name: "Template with alternatives"}));
  };
  const saveTemplate = async () => {
    await page.getByLabel("Seed for alternatives").fill("42");
    await page.getByRole("button", {name: "Generate and save scenario"}).click();
    await visible(page.getByText("Seed 42", {exact: true}));
    return page.locator(".scenario-sequence .sequence").innerText();
  };
  await template();
  const sequence = await saveTemplate();
  await template();
  assert.equal(await saveTemplate(), sequence, "same template and seed produce the same sequence");
  await page.getByRole("button", {name: "Simulate scenario", exact: true}).click();
  await visible(page.getByRole("heading", {name: "Resilience evidence"}));
  await visible(page.getByText("simulated http · final status 200", {exact: false}).first());
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({path: path.join(shots, `${engine}-resilience.png`)});
  await captureMatrix(page, engine, "resilience");

  await template();
  await page.locator(".scenario-draft").getByRole("button", {name: "Edit a copy", exact: true}).click();
  const outcomes = page.getByLabel("Outcome", {exact: true});
  assert.deepEqual(await outcomes.evaluateAll(controls => controls.map(control => control.value)), ["503", "disconnect", "429", "503", "200"]);
  assert.equal(await page.getByLabel("Recovery budget in milliseconds").inputValue(), "500");
  await outcomes.last().fill("202");
  await page.getByLabel("Expected final status").fill("202");
  await page.getByLabel("Seed for alternatives").fill("42");
  await page.getByRole("button", {name: "Prepare and save scenario"}).click();
  await visible(page.locator(".scenario-sequence").getByText("202", {exact: true}));
  await page.getByRole("button", {name: "Simulate scenario", exact: true}).click();
  await visible(page.getByText("simulated http · final status 202", {exact: false}).first());
  await page.getByText("Export resilience evidence", {exact: true}).click();
  await page.getByLabel("Resilience export format").selectOption("text");
  const download = page.waitForEvent("download");
  await page.getByRole("button", {name: "Download resilience evidence", exact: true}).click();
  assert.match((await download).suggestedFilename(), /simulate\.txt$/);
}

async function previewScenario(page, file) {
  await page.getByText("Import scenario", {exact: true}).click();
  await page.getByLabel("Existing scenario or template").setInputFiles(file);
  await page.getByRole("button", {name: "Preview import", exact: true}).click();
}

async function verifyManualResponseAndBundle(page, link, caseName, engine) {
  await link("Operations").click();
  await page.getByRole("button", {name: "Attach response", exact: true}).click();
  const name = page.getByLabel("Case name");
  const suggested = await name.inputValue();
  assert.notEqual(suggested, caseName);
  await page.getByLabel("Observed HTTP status").fill("200");
  const body = page.getByLabel("Observed JSON body");
  await body.fill("broken json");
  await page.getByRole("checkbox", {name: /Save this response body/}).check();
  await page.getByRole("button", {name: "Save case"}).click();
  await visible(page.getByText(/Enter a valid JSON body/));
  assert.equal(await body.getAttribute("aria-invalid"), "true");
  await page.getByText("Response details", {exact: true}).click();
  await page.getByLabel("Body state").selectOption("truncated");
  await page.getByLabel("Observed Cache-Control").fill("private, no-store");
  await page.getByLabel("Expected cache directive").fill("no-store");
  await page.getByRole("button", {name: "Save case"}).click();
  const row = page.locator(".case-row").filter({has: page.getByLabel("Select " + suggested, {exact: true})});
  await row.getByRole("button", {name: "Edit case", exact: true}).click();
  await page.getByText("Response details", {exact: true}).click();
  assert.equal(await page.getByLabel("Body state").inputValue(), "truncated");
  assert.equal(await page.getByLabel("Expected cache directive").inputValue(), "no-store");
  await page.getByRole("button", {name: "Back to cases"}).click();
  await link("Import / Export").click();
  const pending = page.waitForEvent("download");
  await page.getByRole("button", {name: "Export offline bundle", exact: true}).click();
  const bundle = path.join(scratch, engine + "-offline.json");
  await (await pending).saveAs(bundle);
  const saved = JSON.parse(fs.readFileSync(bundle));
  assert.equal(saved.cases.length, 2);
  assert.equal(Object.values(saved.fixtures).find(fixture => fixture.case === suggested).body_state, "truncated");
  await page.getByLabel("Offline bundle or existing suite plan").setInputFiles(bundle);
  await page.getByRole("button", {name: "Import offline suite", exact: true}).click();
  await visible(page.getByText(/2 offline cases imported/));
}

async function verifyComparisonStates(page, url) {
  await page.goto(url);
  await page.getByText("Import OpenAPI file", {exact: true}).click();
  const authorization = {type: "http", scheme: "bearer"};
  const get = {responses: {"200": {description: "OK"}}};
  const schema = {openapi: "3.1.0", info: {title: "Comparison fixture", version: "1"},
    components: {securitySchemes: {bearer: authorization}}, security: [{bearer: []}],
    paths: {"/items/{id}": {get: {...get, parameters: [{name: "id", in: "path", required: true, schema: {type: "string"}}]}},
      "/public": {get: {...get, security: []}}, "/optional": {get: {...get, security: [{}, {bearer: []}]}}}};
  const jsonFile = (name, data) => ({name, mimeType: "application/json", buffer: Buffer.from(JSON.stringify(data))});
  await page.getByLabel("OpenAPI file", {exact: true}).setInputFiles(jsonFile("comparison.json", schema));
  await page.getByRole("button", {name: "Import OpenAPI", exact: true}).click();
  await visible(page.getByText(/Authentication required by contract/));
  for (const operation of ["GET /public", "GET /optional"]) {
    await page.getByRole("button", {name: operation + " Attach response", exact: true}).click();
    await visible(page.getByText(/Anonymous requests allowed by contract/));
  }
  await page.getByRole("navigation", {name: "Project"}).getByRole("link", {name: "Runs", exact: true}).click();
  async function importEvidence(verdict, name = "same-case", version = "2") {
    const item = {case: name, operation: {method: "GET", path_template: "/items/{id}"},
      source: {kind: "imported_fixture"}, assertions: [{rule: "response.body.schema", verdict, expectation: "integer", reason: "Synthetic evidence", field: "/quantity"}]};
    const counts = {ERROR: 0, INCONCLUSIVE: 0, FAIL: 0, WARN: 0, PASS: 0, SKIPPED: 0};
    counts[verdict]++;
    await page.getByText("Import evidence", {exact: true}).click();
    await page.getByLabel("Saved evidence report").setInputFiles(jsonFile("finding.json", {schema_version: version, cases: [item], counts}));
    await page.getByRole("button", {name: "Import report", exact: true}).click();
    await visible(page.getByRole("heading", {name: "Case evidence"}));
  }
  await importEvidence("FAIL");
  await visible(page.getByText("Choose a baseline to compare this run.", {exact: true}));
  await page.getByRole("button", {name: "Use as baseline", exact: true}).click();
  await visible(page.getByText("1 existing failure", {exact: true}));
  await importEvidence("FAIL");
  await visible(page.getByText("No blocking regressions", {exact: true}));
  await visible(page.getByText("1 existing failure", {exact: true}));
  await importEvidence("PASS");
  await visible(page.getByText("1 resolved failure", {exact: true}));
  await importEvidence("PASS", "other-case", "1");
  await visible(page.getByText("This v1 report has no operation coverage.", {exact: true}));
  await visible(page.getByText("No comparable checks", {exact: true}));
  await visible(page.getByText("Comparison incomplete", {exact: true}));

  const findings = ["price", "quantity", "revision"].map((field, index) => ({
    rule: "response.body.schema", verdict: "FAIL", field: "/" + field,
    expectation: "integer", observed_type: "string", reason: "Synthetic evidence",
    constraint: String(index).repeat(64),
  }));
  const multi = {schema_version: "3", cases: [{case: "same-case",
    operation: {method: "GET", path_template: "/items/{id}"},
    source: {kind: "imported_fixture"}, assertions: findings}],
    counts: {ERROR: 0, INCONCLUSIVE: 0, FAIL: 3, WARN: 0, PASS: 0, SKIPPED: 0}};
  await page.getByText("Import evidence", {exact: true}).click();
  await page.getByLabel("Saved evidence report").setInputFiles(jsonFile("findings.json", multi));
  await page.getByRole("button", {name: "Import report", exact: true}).click();
  await visible(page.getByRole("region", {name: "Verification summary"}).getByText(/2 other schema problems/));
  await visible(page.getByText("2 new failures · 1 existing failure", {exact: true}));
  await page.getByText("Export evidence", {exact: true}).click();
  await page.getByLabel("Export format").selectOption("sarif");
  const pendingSarif = page.waitForEvent("download");
  await page.getByRole("button", {name: "Download export"}).click();
  const sarifFile = path.join(scratch, "findings.sarif");
  await (await pendingSarif).saveAs(sarifFile);
  const [results] = JSON.parse(fs.readFileSync(sarifFile)).runs;
  assert.deepEqual(results.results.map(result => result.properties.field).sort(), ["/price", "/quantity", "/revision"]);
  assert.equal(new Set(results.results.map(result => result.fingerprints["endnext/v1"])).size, 3);
}

async function verifyTrafficImport(page, url, format) {
  const har = format === "har";
  await page.goto(url);
  await page.getByText("Import OpenAPI file", {exact: true}).click();
  await page.getByLabel("OpenAPI file", {exact: true}).setInputFiles(
    path.join(root, har ? "examples/items.openapi.json" : "examples/items.openapi30.json"));
  await page.getByRole("button", {name: "Import OpenAPI", exact: true}).click();
  const nav = page.getByRole("navigation", {name: "Project"});
  await nav.getByRole("link", {name: "Import / Export"}).click();
  const file = page.getByLabel(har ? "HTTP archive (HAR)" : "Postman collection", {exact: true});
  const preview = page.getByRole("button", {name: har ? "Preview HAR" : "Preview collection"});
  const save = page.getByRole("button", {name: har ? "Save archive cases" : "Save collection cases"});
  const source = path.join(root, har ? "examples/items.har" : "examples/items.postman_collection.json");
  await file.setInputFiles(source);
  await preview.click();
  await visible(page.getByText("HTTP 200 · JSON response available"));
  await visible(page.getByText("No saved response. You can attach one later."));
  await nav.getByRole("link", {name: "Operations", exact: true}).click();
  await nav.getByRole("link", {name: "Import / Export"}).click();
  assert.equal(await save.count(), 0, "leaving the preview abandons the staged import");
  await file.setInputFiles(source);
  await preview.click();
  await visible(page.getByText("HTTP 200 · JSON response available"));
  await save.click();
  await visible(page.getByText(har ? "2 archive cases saved." : "2 collection cases saved."));
  await nav.getByRole("link", {name: "Operations", exact: true}).click();
  await page.getByRole("button", {name: "Review offline suite"}).click();
  await page.getByRole("button", {name: "Run offline suite", exact: true}).click();
  await visible(page.getByRole("heading", {name: "Some checks still need evidence"}));
  await visible(page.getByText("PASS 3", {exact: true}));
  await page.getByRole("button", {name: "Use as baseline", exact: true}).click();
  await nav.getByRole("link", {name: "Import / Export"}).click();
  const data = JSON.parse(fs.readFileSync(source, "utf8"));
  const changed = '{"quantity":"wrong"}';
  if (har) data.log.entries[0].response.content.text = changed;
  else data.item[0].item[0].response[0].body = changed;
  await file.setInputFiles({name: har ? "capture.har" : "collection.json", mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify(data))});
  await preview.click();
  await page.getByLabel("Case for exchange 1", {exact: true}).selectOption(`update:${format}-case-1`);
  await save.click();
  await visible(page.getByText(har ? "1 archive cases saved." : "1 collection cases saved."));
  await nav.getByRole("link", {name: "Operations", exact: true}).click();
  await page.getByRole("button", {name: "Review offline suite"}).click();
  await page.getByRole("button", {name: "Run offline suite", exact: true}).click();
  await visible(page.getByRole("heading", {name: /New failure.*quantity/}));
}

async function verifyMeasured(page, url, engine) {
  const dependency = path.join(scratch, engine + "-dependency-url");
  const demo = processFor(python, [path.join(root, "examples/desktop_demo.py"), "--port", "0", "--dependency-file", dependency]);
  const [bound] = await once(demo.stdout, "data");
  const upstream = `http://127.0.0.1:${Number(String(bound).trim())}`;
  try {
    await page.goto(url);
    await connect(page, upstream + "/openapi.json");
    await visible(page.getByRole("heading", {name: "Items", exact: true, level: 1}));
    const link = name => page.getByRole("navigation", {name: "Project"}).getByRole("link", {name, exact: true});
    await link("Resilience").click();
    await page.getByRole("button", {name: "Measure a real client", exact: true}).click();
    await previewScenario(page, path.join(root, "examples/resilience-proxy.toml"));
    await visible(page.getByRole("heading", {name: "Concrete sequence"}));
    await page.getByRole("button", {name: "Save imported scenario"}).click();
    await visible(page.getByRole("heading", {name: "dependency-retry", exact: true}));
    const start = async () => {
      assert.equal(await page.getByLabel("Proxy port (0 chooses a free port)").isVisible(), false);
      await page.getByRole("checkbox", {name: /I authorize GET/}).check();
      await page.getByRole("button", {name: "Start proxy"}).click();
      const endpoint = await visible(page.getByText(/^http:\/\/127\.0\.0\.1:\d+\/dependency$/));
      return (await endpoint.textContent()).replace(/\/dependency$/, "");
    };
    const proxy = await start();
    fs.writeFileSync(dependency, proxy);
    await page.getByLabel("Client request", {exact: true}).selectOption({label: "Check GET /verify-dependency"});
    await page.getByRole("button", {name: "Review client request", exact: true}).click();
    await page.getByRole("checkbox", {name: /I authorize the listed GET/}).check();
    await page.getByRole("button", {name: "Measure client request"}).click();
    await visible(page.getByText(/Client request in progress|Client measurement is ready to link/));
    await link("Operations").click();
    await link("Resilience").click();
    await visible(page.getByRole("button", {name: "Stop proxy"}));
    await visible(page.getByText("Client measurement is ready to link."));
    await visible(page.getByText(`Authorized upstream · GET ${upstream}/dependency`, {exact: true}));
    assert.ok(await page.getByLabel("Measurement from a run").inputValue(), "proposes the only measured run");
    await page.getByText("Import existing evidence", {exact: true}).click();
    const file = page.getByLabel("Client observation");
    await file.setInputFiles({name: "unrelated.json", mimeType: "application/json", buffer: Buffer.from(
      '{"run_id":"00000000-0000-0000-0000-000000000000","status":200,"elapsed_ms":1}')});
    await page.getByRole("button", {name: "Link client measurement"}).click();
    await visible(page.getByText("The client observation belongs to a different proxy run.", {exact: true}));
    await file.setInputFiles([]);
    await page.getByRole("button", {name: "Link client measurement"}).click();
    await visible(page.getByText("Proxy stopped · complete", {exact: true}));
    await page.getByRole("button", {name: "Assess client", exact: true}).click();
    await visible(page.getByText("live proxy · final status 200 · 3 attempts", {exact: false}));
    assert.equal(await page.getByLabel("Scan evidence from history").inputValue(),
      await page.getByLabel("Measurement from a run").inputValue());
    await page.getByRole("button", {name: "Correlate", exact: true}).click();
    await visible(page.getByText("Linked scan and proxy evidence for", {exact: false}));
    await page.screenshot({path: path.join(shots, `${engine}-measured.png`)});
    await assertListenerClosed(proxy);

    const restarted = await start();
    await page.getByRole("link", {name: "Projects", exact: true}).click();
    await page.locator(".project-row").filter({hasText: upstream}).getByRole("link", {name: "Items", exact: true}).click();
    await link("Resilience").click();
    await visible(page.getByText(restarted + "/dependency", {exact: true}));
    await page.getByRole("button", {name: "Stop proxy", exact: true}).click();
    await visible(page.getByText(/Proxy stopped/));
    await assertListenerClosed(restarted);
    console.log(`${engine}: GUI proxy, measured request, assessment, correlation, manual stop and port release passed`);
    await page.goto(url);
    await page.getByRole("link", {name: "Django Ninja addition", exact: true}).click();
  } finally {
    await stop(demo);
  }
}

async function assertListenerClosed(origin) {
  await assert.rejects(fetch(origin + "/dependency"), /fetch failed/, "proxy released its listener");
}

async function verifyPerformance(page, engine) {
  const link = name => page.getByRole("navigation", {name: "Project"}).getByRole("link", {name, exact: true});
  await link("Runs").click();
  await page.getByText("Import evidence", {exact: true}).click();
  const source = JSON.parse(fs.readFileSync(path.join(root, "examples/framework_corpus/django-ninja/add.json")));
  const cases = Array.from({length: 250}, (_, index) => ({case: `perf-${index}`, operation: {method: "POST", path_template: source.path_template},
    source: {kind: "imported_fixture"}, assertions: Array.from({length: 4}, (_, i) => ({rule: `demo.${i}`, verdict: "PASS", expectation: "Synthetic benchmark", reason: "Synthetic benchmark"}))}));
  const perf = JSON.stringify({schema_version: "2", cases, counts: {ERROR:0, INCONCLUSIVE:0, FAIL:0, WARN:0, PASS:1000, SKIPPED:0}});
  await page.getByLabel("Saved evidence report").setInputFiles({name: "1000-assertions.json", mimeType: "application/json", buffer: Buffer.from(perf)});
  const start = performance.now();
  await page.getByRole("button", {name: "Import report", exact: true}).click();
  await visible(page.getByText("PASS 1000", {exact: true}));
  const open = performance.now() - start;
  const [filterMs, detailMs] = await page.getByLabel("Filter evidence").evaluate(async filter => {
    const painted = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const beforeFilter = performance.now();
    filter.value = "perf-249";
    filter.dispatchEvent(new Event("input", {bubbles: true}));
    await painted();
    const filterMs = performance.now() - beforeFilter;
    const summary = document.querySelector(".evidence-case summary");
    const beforeDetail = performance.now();
    summary.click();
    await painted();
    return [filterMs, performance.now() - beforeDetail];
  });
  assert.ok(filterMs <= 200 && detailMs <= 200, `filter ${filterMs.toFixed(1)} ms, detail ${detailMs.toFixed(1)} ms`);
  await page.evaluate(() => {document.documentElement.style.zoom = "2";});
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await page.evaluate(() => {document.documentElement.style.zoom = "";});
  console.log(`${engine}: 1,000 assertions, import/open ${open.toFixed(1)} ms, filter ${filterMs.toFixed(1)} ms, detail ${detailMs.toFixed(1)} ms`);
}

async function verifyLegacyArchive(source) {
  const data = path.join(scratch, "legacy");
  fs.mkdirSync(data);
  fs.copyFileSync(path.join(source, "projects.sqlite3"), path.join(data, "projects.sqlite3"));
  const desktop = await start(data);
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    await page.goto(desktop.url);
    const original = page.locator(".project-row").filter({has: page.getByRole("link", {name: "Items", exact: true})}).last();
    const href = await original.getByRole("link", {name: "Items", exact: true}).getAttribute("href");
    await original.getByRole("button", {name: "Latest run", exact: true}).click();
    await visible(page.getByRole("heading", {name: "Case evidence"}));
    await visible(page.getByText("4 comparable checks", {exact: false}));
    await visible(page.getByRole("article", {name: "First new failure"}).getByText("/quantity", {exact: true}));
    await page.goto(desktop.url + href);
    await page.getByRole("button", {name: "GET /items/{id} Ready to review", exact: true}).click();
    await page.getByRole("button", {name: "Edit case", exact: true}).click();
    assert.equal(await page.getByLabel("id (path, required)").inputValue(), "sample");
    await page.goto(desktop.url + href.replace(/0$/, "3"));
    await visible(page.getByRole("heading", {name: "Contract", exact: true}));
    console.log("Archived project from the base wheel reopened with its case, baseline and saved navigation path");
  } finally {
    await browser.close();
    await stop(desktop.proc);
  }
}

(async () => {
  const engines = process.env.ENDNEXT_ENGINE === "chromium" ? [chromium] :
    process.env.ENDNEXT_ENGINE === "webkit" ? [webkit] : [chromium, webkit];
  if (process.env.ENDNEXT_BROWSER_FLOW === "first-run") {
    for (const engine of engines) await flow(engine);
    return;
  }
  const demo = processFor(python, [path.join(root, "examples/desktop_demo.py"), "--port", "0", "--regression-file", regression, "--slow-file", slowCase]);
  const [bound] = await once(demo.stdout, "data");
  const service = `http://127.0.0.1:${Number(String(bound).trim())}`;
  for (const engine of engines) await flow(engine, service);
  if (process.env.ENDNEXT_LEGACY_DATA_DIR) await verifyLegacyArchive(process.env.ENDNEXT_LEGACY_DATA_DIR);
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
}).finally(() => { for (const child of kids) child.kill(); });
