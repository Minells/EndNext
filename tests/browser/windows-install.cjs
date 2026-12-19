/* Check the extracted and installed Windows launcher using only offline observations. */
"use strict";

const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const {pathToFileURL} = require("node:url");
const {chromium} = require("playwright");

const executable = path.resolve(process.argv[2]);
const examples = path.join(__dirname, "..", "..", "examples");
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function registeredLauncher() {
  const output = execFileSync("reg", ["query", "HKCU\\Software\\Classes\\endnext\\shell\\open\\command", "/ve"], {encoding: "utf8"});
  const command = output.match(/REG_SZ\s+"([^"]+)" --open-result "%1"\s*$/m);
  assert.ok(command, `the endnext protocol runs the launcher with --open-result: ${output}`);
  return command[1];
}

async function main() {
  const data = await fs.mkdtemp(path.join(os.tmpdir(), "endnext-windows-"));
  let directory = data;
  const activeLock = () => path.join(directory, "instance.lock");
  const run = (file, ...args) => execFileSync(file, args, {
    cwd: directory, env: {...process.env, ENDNEXT_DATA_DIR: directory, ENDNEXT_NO_BROWSER: "1"},
    windowsHide: true, stdio: "ignore", timeout: 15_000,
  });
  const launch = (...args) => run(executable, ...args);
  async function open() {
    launch();
    for (let attempt = 0; attempt < 160; attempt++) {
      const port = Number(await fs.readFile(activeLock(), "utf8").catch(() => ""));
      if (port) {
        const origin = `http://127.0.0.1:${port}`;
        const response = await fetch(origin + "/health", {signal: AbortSignal.timeout(500)}).catch(() => null);
        if (response?.ok && (await response.json()).application === "EndNext") return origin;
      }
      await pause(125);
    }
    throw new Error("The installed launcher did not start a local service.");
  }

  const browser = await chromium.launch();
  try {
    let origin = await open();
    assert.equal(await open(), origin, "opening twice reuses the service");
    const page = await browser.newPage({acceptDownloads: true});
    await page.goto(origin);
    await page.getByRole("link", {name: "Try an offline example"}).click();
    await page.getByRole("heading", {name: /New failure.*quantity/}).waitFor();
    await page.getByRole("link", {name: "Back to projects"}).click();
    await page.getByText("Import OpenAPI file", {exact: true}).click();
    await page.getByLabel("OpenAPI file", {exact: true}).setInputFiles(path.join(examples, "items.openapi30.json"));
    await page.getByRole("button", {name: "Import OpenAPI", exact: true}).click();
    const links = page.getByRole("navigation", {name: "Project"});
    await links.getByRole("link", {name: "Import / Export"}).click();
    await page.getByLabel("HTTP archive (HAR)", {exact: true}).setInputFiles(path.join(examples, "items.har"));
    await page.getByRole("button", {name: "Preview HAR"}).click();
    await page.getByRole("button", {name: "Save archive cases"}).click();
    await page.getByText("2 archive cases saved.").waitFor();
    await links.getByRole("link", {name: "Operations"}).click();
    await page.getByRole("button", {name: "Review offline suite"}).click();
    await page.getByRole("button", {name: "Run offline suite", exact: true}).click();
    await page.getByText("PASS 3", {exact: true}).waitFor();
    const savedRoute = new URL(page.url()).hash;
    launch("--quit");
    assert.equal((await fs.readFile(activeLock(), "utf8")).trim(), "", "shutdown releases the store");
    origin = await open();
    await page.goto(origin + "/" + savedRoute);
    await page.getByText("PASS 3", {exact: true}).waitFor();
    await page.getByText("Export evidence", {exact: true}).click();
    await page.getByLabel("Export format").selectOption("html");
    const pending = page.waitForEvent("download");
    await page.getByRole("button", {name: "Download export"}).click();
    const file = path.join(data, "report.html");
    await (await pending).saveAs(file);
    const offline = await browser.newContext({offline: true});
    try {
      const reader = await offline.newPage();
      await reader.goto(pathToFileURL(file).href);
      await reader.getByRole("region", {name: "Verification summary"}).waitFor();
    } finally {
      await offline.close();
    }
    if (process.env.ENDNEXT_EXPECT_REGISTRATION === "1") {
      const [project, , saved] = savedRoute.slice(1).split("/");
      const link = `endnext://result/${project}/${saved}`;
      assert.match(link, /^endnext:\/\/result\/[0-9a-f]{32}\/[0-9a-f]{32}$/, "the saved route names a project and a run");
      const registered = registeredLauncher();
      assert.equal(path.resolve(registered).toLowerCase(), executable.toLowerCase(), "the protocol opens the installed launcher");
      run(registered, "--open-result", link);
      assert.equal(Number(await fs.readFile(activeLock(), "utf8")), Number(new URL(origin).port), "a result link reuses the running service");
      assert.throws(() => run(registered, "--open-result", "endnext://result/not-a-run"), error => error.status === 2,
        "the launcher rejects a malformed result link");
    }
    launch("--quit");
    directory = path.join(data, "archive-v1");
    await fs.mkdir(directory);
    execFileSync("python", ["-c", [
      "import sqlite3, sys",
      "from contextlib import closing",
      "with closing(sqlite3.connect(sys.argv[1])) as source, closing(sqlite3.connect(sys.argv[2])) as copy:",
      "    source.backup(copy)",
      "    copy.execute('DROP TABLE recent_findings')",
      "    copy.execute('PRAGMA user_version=1')",
      "    copy.commit()"
    ].join("\n"), path.join(data, "projects.sqlite3"), path.join(directory, "projects.sqlite3")]);
    origin = await open();
    await page.goto(origin + "/" + savedRoute);
    await page.getByText("PASS 3", {exact: true}).waitFor();
    console.log("Windows installed launcher opened fresh, exported offline HTML and reopened a copied v1 archive.");
  } finally {
    await browser.close();
    launch("--quit");
    await fs.rm(data, {recursive: true, force: true});
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
