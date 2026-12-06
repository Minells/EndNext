"use strict";

const view = document.querySelector("#view");
const message = document.querySelector("#message");
const session = document.querySelector('meta[name="endnext-session"]').content;
const state = {project: null, cases: {}, runs: [], tab: "Operations", operation: "", filter: "", run: "", selected: new Set(), review: null};
const tabs = ["Operations", "Runs", "Resilience", "Project settings", "Import / Export"];
let fieldIndex = 0;
let poll = 0;
let pageEpoch = 0;
const planRequests = new WeakMap();
const fieldFeedback = new WeakMap();

function node(tag, attrs = {}, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key.startsWith("on")) element.addEventListener(key.slice(2), value);
    else element.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child != null) element.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return element;
}

const button = (text, onclick, attrs = {}) => node("button", {type: "button", onclick, ...attrs}, text);
const code = (text) => node("code", {}, text);
const heading = (text, tag = "h2") => node(tag, {}, text);
const hint = (text) => node("p", {class: "quiet"}, text);
const replace = (target, ...items) => target.replaceChildren(...items.flat(Infinity).filter(item => item != null));
const caption = (text) => text ? text.replaceAll("_", " ") : "";
const option = (value, text, selected) => node("option", {value, selected: value === selected}, text);
const wait = (ms) => new Promise(resolve => setTimeout(resolve, ms));

async function api(action, payload = {}) {
  const response = await fetch(`/api/${action}`, {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-EndNext-Session": session},
    body: JSON.stringify(payload),
    cache: "no-store"
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function projectApi(action, payload = {}) {
  return api(action, {project: state.project.id, ...payload});
}

async function work(control, pending, fn) {
  if (control?.disabled) return;
  if (control) control.disabled = true;
  message.textContent = pending;
  try {
    await fn();
    if (message.textContent === pending) message.textContent = "";
  } catch (error) {
    message.textContent = error instanceof Error ? error.message : "Try the action again.";
  } finally {
    if (control) control.disabled = false;
  }
}

function field(label, tag, attrs = {}, children = []) {
  const id = attrs.id ?? `field-${++fieldIndex}`;
  const control = node(tag, {id, "aria-invalid": "false", ...attrs}, children);
  const error = node("p", {id: `${id}-error`, class: "field-error", hidden: true});
  fieldFeedback.set(control, error);
  control.addEventListener("input", () => setFieldError(control, ""));
  control.addEventListener("invalid", () => setFieldError(control, control.validationMessage));
  return [node("div", {class: "field"}, node("label", {for: id}, label), control, error), control];
}

function setFieldError(control, text) {
  const error = fieldFeedback.get(control);
  const descriptions = (control.getAttribute("aria-describedby") ?? "").split(" ").filter(id => id && id !== error.id);
  if (text) descriptions.push(error.id);
  if (descriptions.length) control.setAttribute("aria-describedby", descriptions.join(" "));
  else control.removeAttribute("aria-describedby");
  control.setAttribute("aria-invalid", String(Boolean(text)));
  error.textContent = text;
  error.hidden = !text;
}

function fieldHint(container, control, text) {
  const description = node("p", {id: `${control.id}-hint`, class: "quiet"}, text);
  container.append(description);
  control.setAttribute("aria-describedby", description.id);
}

function fieldProblem(control, text) {
  setFieldError(control, text);
  control.focus();
}

async function inField(control, action) {
  try {
    return await action();
  } catch (error) {
    if (/^(EndNext could not|Failed to fetch|Load failed|NetworkError)/i.test(error.message)) throw error;
    fieldProblem(control, error.message);
    return null;
  }
}

function form(action, ...body) {
  const submit = node("button", {class: "primary", type: "submit"}, action.label);
  return node("form", {onsubmit: event => {
    event.preventDefault();
    work(submit, action.pending ?? "Saving…", action.run);
  }}, body, submit);
}

function fileField(label, accept) {
  return field(label, "input", {type: "file", accept});
}

async function read(file, limit = 1048576) {
  if (!file) throw new Error("Choose a file.");
  if (file.size > limit) throw new Error(`Choose a file under ${limit / 1048576} MiB.`);
  return file.text();
}

function checkbox(label, attrs = {}) {
  const id = `field-${++fieldIndex}`;
  const input = node("input", {type: "checkbox", id, ...attrs});
  return [node("div", {class: "check"}, input, node("label", {for: id}, label)), input];
}

function download({text, name, type}) {
  const url = URL.createObjectURL(new Blob([text], {type}));
  const anchor = node("a", {href: url, download: name});
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function pathLabel(operation) {
  return node("span", {class: "path"}, node("span", {class: "method"}, operation.method), " ", code(operation.path_template));
}

function go(project, tab = "Operations", run = "") {
  const parts = project ? [project, String(tabs.indexOf(tab)), run].filter(Boolean) : [];
  location.hash = parts.join("/");
}

function focusHeading(selector = "#view h1") {
  const target = document.querySelector(selector);
  if (!target) return;
  target.tabIndex = -1;
  target.focus();
}

function historyBrowser({initial, name, load, fields, row}) {
  const results = node("div");
  const status = node("p", {role: "status", class: "quiet"});
  const controls = fields.map(([key, label, type]) => [key, ...field(label, "input", {type})]);
  let cursor = initial?.next;
  let filters = {};
  const more = button(initial ? `Show more ${name}` : `Browse ${name}`, event => work(event.currentTarget, "Reading history…", async () => {
    const page = await load({...filters, ...cursor});
    if (!results.isConnected) return;
    append(page);
    if (!cursor) {
      status.tabIndex = -1;
      status.focus();
    }
  }), {hidden: Boolean(initial) && !cursor});
  function append(page, reset = false) {
    if (reset) results.replaceChildren();
    results.append(...page.items.map(row));
    cursor = page.next;
    more.textContent = `Show more ${name}`;
    more.hidden = !cursor;
    status.textContent = results.children.length ? `${results.children.length} ${name} shown.` : `No matching ${name}.`;
  }
  if (initial) append(initial);
  return node("div", {},
    node("details", {class: "history-search"}, node("summary", {}, `Find ${name}`),
      form({label: `Search ${name}`, pending: "Searching history…", async run() {
        const requested = Object.fromEntries(controls.map(([key, , control]) => [key, control.value]));
        const page = await load(requested);
        if (!results.isConnected) return;
        filters = requested;
        append(page, true);
      }}, controls.map(([, container]) => container))),
    results, status, more);
}

function archiveTools() {
  const [backupField, backupFolder] = field("New backup folder", "input", {required: true, autocomplete: "off", spellcheck: "false"});
  const [sourceField, sourceFolder] = field("Saved backup folder", "input", {required: true, autocomplete: "off", spellcheck: "false"});
  const [restoreField, restoreFolder] = field("New restored archive folder", "input", {required: true, autocomplete: "off", spellcheck: "false"});
  const result = node("p", {role: "status"});
  return node("details", {class: "details"},
    node("summary", {}, "Back up or restore an archive"),
    hint("A backup contains contracts, saved responses, settings, runs, baselines and exceptions. Saved responses can contain private data. Use absolute paths on this computer."),
    form({label: "Create private backup", pending: "Copying the archive…", async run() {
      const copy = await inField(backupFolder, () => api("backup", {destination: backupFolder.value}));
      if (copy && result.isConnected) replace(result, "Backup saved in ", code(copy.destination), ".");
    }}, backupField),
    form({label: "Restore to a new archive", pending: "Validating the backup…", async run() {
      const copy = await inField(restoreFolder, () => api("restore", {source: sourceFolder.value, destination: restoreFolder.value}));
      if (copy && result.isConnected) replace(result, "Restored in ", code(copy.destination),
        ". Open a separate desktop session with ENDNEXT_DATA_DIR set to this folder.");
    }}, sourceField, restoreField), result);
}

function recentProjectRow(item) {
  const run = item.recent;
  const change = item.change;
  const changeLabel = {FAIL: "Failure found", WARN: "Warning found", PASS: "Check now passes"};
  return node("article", {class: "project-row"},
    node("div", {}, node("h3", {}, node("a", {href: `#${item.id}/0`}, item.title)), item.origin ? code(item.origin) : "Offline project"),
    run ? node("div", {class: "recent-history"},
      node("div", {class: "recent-run"},
        run.headline ? node("strong", {}, run.headline) : null,
        hint(`${caption(run.state)} · ${run.scope} · ${runDate.format(new Date(run.started))}`),
        button("Latest run", () => go(item.id, "Runs", run.id)),
        run.kind !== "import" ? button("Run again", () => {
          state.repeat = run;
          go(item.id);
        }) : null),
      change ? node("div", {class: "recent-change"},
        node("p", {}, node("strong", {}, changeLabel[change.verdict]), " · ", code(change.operation),
          change.field ? [" · ", code(change.field)] : null),
        change.unverified ? hint("Not rechecked in the latest run.") : null,
        node("p", {}, node("a", {href: `#${item.id}/1/${change.run}`}, "Open change evidence"), " · ",
          node("time", {datetime: change.started}, runDate.format(new Date(change.started))))) : null,
      item.previous_unverified.length ? node("details", {class: "recent-change"},
        node("summary", {}, "Other findings to recheck"),
        node("ul", {class: "plain-list"}, item.previous_unverified.map(previous =>
          node("li", {}, node("a", {href: `#${item.id}/1/${previous.run}`}, previous.operation,
            previous.field ? [" · ", code(previous.field)] : null))))) : null) : null);
}

async function home(epoch, openImport = false) {
  const projects = await api("project-list");
  const [addressField, address] = field("Local service URL", "input", {type: "url", required: true, placeholder: "http://127.0.0.1:8000", autocomplete: "off", spellcheck: "false"});
  fieldHint(addressField, address, "Enter the service root, Swagger docs URL, or OpenAPI schema URL.");
  let schemaOnly = false;
  const alternate = button("Use explicit schema URL", () => {
    schemaOnly = !schemaOnly;
    addressField.querySelector("label").textContent = schemaOnly ? "OpenAPI schema URL" : "Local service URL";
    connect.querySelector("[type=submit]").textContent = schemaOnly ? "Connect schema" : "Connect API";
    alternate.textContent = schemaOnly ? "Try service discovery" : "Use explicit schema URL";
    setFieldError(address, "");
    address.focus();
  }, {hidden: true});
  const connect = form({label: "Connect API", pending: "Checking the OpenAPI contract…", async run() {
    const project = await inField(address, () => api("connect", {address: address.value, schema_only: schemaOnly}));
    if (project) go(project.id);
    else alternate.hidden = false;
  }}, addressField);
  const [uploadField, upload] = fileField("OpenAPI file", ".json,.yaml,.yml");
  upload.required = true;
  const offline = node("details", {class: "details", open: openImport}, node("summary", {}, "Import OpenAPI file"),
    form({label: "Import OpenAPI", async run() {
      const file = upload.files[0];
      const project = await inField(upload, async () => api("connect", {
        document: await read(file), extension: /\.ya?ml$/i.test(file.name) ? "yaml" : "json"
      }));
      if (project) go(project.id);
    }}, uploadField));
  const [fileFieldNode, reportFile] = fileField("EndNext evidence JSON", ".json");
  reportFile.required = true;
  const reports = node("details", {class: "details"}, node("summary", {}, "Open a saved result"),
    form({label: "Read result", pending: "Reading the report…", async run() {
      const file = reportFile.files[0];
      let document;
      const result = await inField(reportFile, async () => {
        document = await read(file);
        return api("read-report", {document});
      });
      if (result && reportFile.isConnected) {
        state.openReport = {result, title: file.name, document};
        location.hash = "report";
      }
    }}, fileFieldNode));
  const recent = projects.items.length ? node("section", {class: "projects", "aria-labelledby": "recent-title"},
    node("h2", {id: "recent-title"}, "Recent projects"),
    historyBrowser({
      initial: projects, name: "projects", load: query => api("project-list", query),
      fields: [["title", "Project name", "search"], ["day", "Changed on", "date"], ["operation", "Project operation", "search"]],
      row: recentProjectRow
    })) : null;
  if (epoch !== pageEpoch) return;
  const start = node("section", {class: "home-start"},
    heading("Work offline"),
    node("div", {class: "example-start"}, node("a", {href: "#example/regression"}, "Try an offline example"),
      hint("See a changed response and its failing field.")),
    offline, reports,
    node("section", {class: "home-connect"}, heading("Connect an API"), connect, alternate),
    archiveTools());
  view.replaceChildren(node("div", {class: "home"},
    heading("Verify an API response", "h1"),
    node("div", {class: "home-columns"}, recent, start)));
  if (openImport) upload.focus();
}

function answerPanel(answer, {share, scope = answer.scope, metadata = "", actions = [], run = null} = {}) {
  const saved = run && !["running", "cancelling"].includes(run.state);
  const proof = saved ? `endnext://result/${state.project.id}/${run.id}` : "";
  const acquired = share.acquired_at ? `Response acquired: ${share.acquired_at}` : "Response acquisition date unavailable.";
  const stored = run ? `${run.kind === "import" ? "Report imported" : "Run started"}: ${run.started}` : "";
  const text = [
    ...share.lines, acquired, stored, run ? `Run scope: ${run.scope}` : "",
    proof ? `Local evidence: ${proof}\nFor another recipient, export Standalone HTML.` :
      "Temporary result. Use the original report or a standalone HTML export to reopen it."
  ].filter(Boolean).join("\n");
  const status = node("span", {role: "status"});
  const manual = node("div");
  const copy = button("Copy summary", async () => {
    try {
      await navigator.clipboard.writeText(text);
      manual.replaceChildren();
      status.textContent = "Summary copied.";
    } catch {
      const [container, control] = field("Summary to copy", "textarea", {readonly: true, rows: 5});
      control.value = text;
      manual.replaceChildren(container);
      control.focus();
      control.select();
      status.textContent = "Select and copy the summary.";
    }
  });
  return node("section", {class: "answer-panel", "aria-label": "Verification summary", "data-outcome": answer.outcome},
    heading(answer.title), answer.context ? hint(answer.context) : null,
    node("p", {}, scope, answer.limits ? " " + answer.limits : ""),
    metadata ? hint(metadata) : null, node("p", {}, answer.next_step),
    node("div", {class: "case-actions"}, actions, copy, status), manual);
}

function readOnlyResult(result, title, scenario, document) {
  const scenarios = [["regression", "New problem"], ["existing", "Known problem"], ["incomplete", "Partial response"]];
  view.replaceChildren(node("div", {class: "reader"},
    node("a", {href: "#"}, "Back to projects"), heading(title, "h1"),
    scenario ? node("nav", {"aria-label": "Example outcomes", class: "tabs"}, scenarios.map(([key, label]) =>
      node("a", {href: "#example/" + key, "aria-current": key === scenario ? "page" : null}, label))) : null,
    answerPanel(result.answer, {share: result.share,
      metadata: scenario ? "Offline example · compared with a sample reference" : "Temporary result. Keep the report or save a standalone copy.",
      actions: scenario ? [node("a", {href: "#import-contract"}, "Import your OpenAPI file")] :
        document ? [button("Download standalone HTML", event => work(event.currentTarget, "Preparing offline report…", async () => {
        download(await api("read-report", {document, format: "html"}));
      }))] : []}),
    heading("Case evidence"), result.cases.map(item =>
      node("details", {class: "evidence-case"}, node("summary", {}, pathLabel(item.operation), " · ", item.name),
        item.assertions.map(assertion => assertionRow(assertion, item.source))))));
}

function activeRun() {
  return state.runs.find(run => ["running", "cancelling"].includes(run.state));
}

function projectHeader() {
  return node("header", {class: "project-header"},
    node("a", {href: "#"}, "Projects"),
    heading(state.project.title, "h1"),
    state.tab !== "Runs" ? node("div", {class: "project-meta"}, !state.project.origin ? code("Offline project") : null,
      node("span", {}, `OpenAPI ${state.project.openapi}`), state.project.version ? node("span", {}, `Contract ${state.project.version}`) : null) : null,
    node("nav", {"aria-label": "Project", class: "tabs"}, tabs.map(tab =>
      node("a", {href: `#${state.project.id}/${tabs.indexOf(tab)}`, "aria-current": tab === state.tab ? "page" : null}, tab)))
  );
}

function securityFor(operation) {
  const inherited = operation.declared_security == null;
  const requirements = operation.declared_security ?? state.project.security ?? [];
  const anonymous = !requirements.length || requirements.some(item => !Object.keys(item).length);
  return {requirements, anonymous, source: inherited ?
    (state.project.security == null ? "No security declaration" : "Inherited from the contract") :
    "Declared on this operation"};
}

function prerequisite(item, operation) {
  if (item.source === "fixture") return item.fixture ?
    {text: "Response attached", ready: true, action: "Edit case"} :
    {text: "Response missing", action: "Attach response"};
  if ((item.auth_profile && !state.sessionProfiles.includes(item.auth_profile)) ||
      (!item.auth_profile && !securityFor(operation).anonymous)) {
    return {text: "Credential required", action: "Connect credential", credential: true};
  }
  const missing = operation.parameters.filter(parameter => parameter.required && !String(
    item[`${parameter.location}_parameters`]?.[parameter.name] ?? "").length);
  if (missing.length) return {text: `Needs ${missing.map(parameter => parameter.name).join(", ")}`,
    action: `Set ${missing.map(parameter => parameter.name === "id" ? "item ID" : parameter.name).join(", ")}`};
  if (!item.expected_status && !item.auth_profile) return {text: "Expected status required", action: "Choose expected status"};
  return {text: "Ready to review", ready: true, action: "Edit case"};
}

function renderOperations() {
  const [searchField, search] = field("Filter operations", "input", {type: "search", value: state.filter});
  const list = node("div", {class: "operations-list"});
  const count = node("p", {class: "quiet", role: "status"});
  const detail = node("div", {class: "operation-detail"});
  const display = node("div", {id: "plan-display", tabindex: "-1"});
  const summary = node("p", {class: "plan-summary", role: "status"});
  const recommendation = node("div", {class: "ready-guide", role: "status"});
  const operations = state.project.operations;
  const operationsByKey = new Map(operations.map(item => [item.key, item]));
  let visible = [];
  let selectionVersion = 0;
  let summaryTimer;
  let editing = false;
  const entriesFor = key => Object.values(state.cases).filter(entry => entry.operation === key);
  const mode = state.project.origin ? "scan" : "suite";

  function markCurrent() {
    for (const row of list.children) {
      if (row.dataset.key === state.operation) row.setAttribute("aria-current", "true");
      else row.removeAttribute("aria-current");
    }
  }

  function edit(item, entry, trigger) {
    editing = true;
    const returnAction = trigger.dataset.action;
    caseEditor(item, entry, detail, (saved = false) => {
      editing = false;
      showList();
      showDetail();
      if (saved) updateSelection();
      const controls = [...detail.querySelectorAll("[data-action]")];
      (controls.find(control => control.dataset.action === (saved || returnAction)) ??
        controls.find(control => control.dataset.action === returnAction))?.focus();
    });
  }

  function rowStatus(item) {
    const cases = entriesFor(item.key);
    if (!cases.length) return "Attach response";
    const statuses = cases.map(entry => prerequisite(entry, item));
    if (statuses.length === 1) return statuses[0].ready ? statuses[0].text : statuses[0].action;
    const ready = statuses.filter(status => status.ready).length;
    return `${ready} ready · ${cases.length - ready} need input`;
  }

  function showList() {
    const query = state.filter.trim().toLowerCase();
    visible = operations.filter(item => item.key.toLowerCase().includes(query));
    if (!visible.some(item => item.key === state.operation)) state.operation = visible[0]?.key ?? "";
    count.textContent = `${visible.length} of ${operations.length} operations`;
    list.replaceChildren(...visible.map(item => button([pathLabel(item.operation),
      node("span", {class: "row-status"}, rowStatus(item))], () => {
      if (item.key === state.operation && !editing) return;
      state.operation = item.key;
      editing = false;
      markCurrent();
      showDetail();
    }, {class: "operation-row", "data-key": item.key})));
    markCurrent();
  }

  function showDetail() {
    const item = visible.find(entry => entry.key === state.operation);
    if (!item) {
      replace(detail, heading("No matching operations"), button("Clear filter", () => {
        search.value = "";
        applyFilter();
        search.focus();
      }));
      return;
    }
    const cases = entriesFor(item.key);
    const evidence = state.lastEvidence?.model?.results?.filter(entry =>
      `${entry.case.operation.method} ${entry.case.operation.path_template}` === item.key) ?? [];
    const missingEvidence = !evidence.some(entry => ["PASS", "FAIL", "WARN"].includes(entry.assertion.verdict));
    const security = securityFor(item);
    const declared = Object.entries(item.response_media_types);
    const editButton = (label, entry, attrs = {}) => button(label, event => edit(item, entry, event.currentTarget),
      {"data-action": entry.name || entry.source, ...attrs});
    replace(detail,
      node("h2", {}, pathLabel(item.operation)),
      node("p", {class: "quiet"}, security.anonymous ? "Anonymous requests allowed by contract" : "Authentication required by contract",
        declared.length ? [" · HTTP ", declared.map(([status]) => status).join(", ")] : null),
      node("div", {class: "junction"},
        node("section", {class: "contract-side"},
          heading("Cases", "h3"),
          !cases.length ? hint("No cases configured for this operation.") : null,
          cases.map(entry => {
            const [select] = checkbox(`Select ${caseLabel(entry.name, entry.operation)}`, {checked: state.selected.has(entry.name), onchange: event => {
              if (event.currentTarget.checked) state.selected.add(entry.name);
              else state.selected.delete(entry.name);
              updateSelection();
            }});
            const readiness = prerequisite(entry, item);
            const needsProfile = readiness.credential && (entry.auth_profile || !state.project.profiles.length);
            const action = needsProfile ? button(readiness.action, () => openProfiles(entry.auth_profile)) :
              editButton(readiness.action, entry);
            return node("article", {class: "case-row"}, select, hint(readiness.text),
              node("div", {class: "case-actions"}, action,
                needsProfile ? editButton("Edit case", entry) : null,
                readiness.ready ? button("Review this case", event => preparePlan(entry.source === "http" ? "scan" : "suite",
                  display, event.currentTarget, [entry.name])) : null,
                entry.source === "fixture" && entry.fixture ? button("Check attached response", event => work(event.currentTarget, "Checking fixture…", async () => {
                  const run = await projectApi("run", {kind: "check", cases: [entry.name]});
                  go(state.project.id, "Runs", run.id);
                })) : null));
          }),
          node("div", {class: "actions"},
            !cases.some(entry => entry.source === "fixture" && !entry.fixture) ? editButton("Attach response", {source: "fixture"}) : null,
            state.project.origin && item.operation.method === "GET" ? editButton("Add live case", {source: "http"}) : null)),
        node("section", {class: "evidence-side"}, heading("Latest evidence", "h3"),
          missingEvidence ? hint("No executed checks recorded for this operation.") : null,
          evidence.map(entry => assertionRow(entry.assertion))) ),
      node("details", {class: "details"}, node("summary", {}, "Contract details"),
        node("dl", {class: "metadata"}, node("dt", {}, "Declared responses"),
          node("dd", {}, declared.length ? declared.map(([status, types]) => node("div", {}, code(status), " ", types.join(", "))) : "None"),
          node("dt", {}, "Declared security"),
          node("dd", {}, security.source, node("div", {}, code(JSON.stringify(security.requirements))))))
    );
  }

  function applyFilter() {
    const previous = state.operation;
    state.filter = search.value;
    showList();
    if (state.operation !== previous) {
      editing = false;
      showDetail();
    }
  }

  function updateSelection() {
    const version = ++selectionVersion;
    clearTimeout(summaryTimer);
    planRequests.delete(display);
    display.replaceChildren();
    recommendation.replaceChildren();
    (reviewLive ?? reviewOffline).classList.add("primary");
    const names = planCases(mode, [...state.selected]);
    const selected = `${state.selected.size} selected`;
    const budget = `budget ${mode === "scan" ? state.project.budget : "offline"}`;
    if (reviewLive) reviewLive.disabled = !state.selected.size;
    reviewOffline.disabled = !planCases("suite", [...state.selected]).length;
    summary.textContent = `${selected} · ${names.length ? "checking planned requests…" : "0 requests"} · ${budget}`;
    if (!names.length) {
      recommendation.textContent = mode === "suite" && !Object.keys(state.cases).length ?
        "Your contract is ready. Choose an operation and attach a response to check it." : "Select a case to review.";
      return;
    }
    summaryTimer = setTimeout(async () => {
      if (!summary.isConnected || version !== selectionVersion) return;
      try {
        const plan = await projectApi("plan", {kind: mode, cases: names, summary: true});
        if (summary.isConnected && version === selectionVersion) {
          const planned = plan.operations.flatMap(op => op.cases.map(item => {
            const key = operationKey(op.operation);
            const operation = operationsByKey.get(key);
            const entry = state.cases[item.name];
            const need = prerequisite(entry, operation);
            return {key, entry, operation, need, reason: item.reason, ready: item.state === "PLANNED" && need.ready};
          }));
          const ready = planned.filter(item => item.ready);
          const pending = planned.find(item => !item.ready);
          const line = ready.length === 1 ? `Ready to check ${ready[0].key}.` :
            ready.length ? `${ready.length} cases are ready to check.` : "No selected cases are ready.";
          recommendation.replaceChildren(node("strong", {}, line));
          if (ready.length && pending) {
            const names = ready.map(item => item.entry.name);
            recommendation.append(button("Review ready cases", event => preparePlan(mode, display, event.currentTarget,
              names, () => version === selectionVersion, planned.length - names.length), {class: "primary"}));
            (reviewLive ?? reviewOffline).classList.remove("primary");
          }
          if (pending) {
            const {key, entry, operation, need, reason} = pending;
            const fix = button(need.action + " for " + key, event => {
              if (need.credential && (entry.auth_profile || !state.project.profiles.length)) {
                openProfiles(entry.auth_profile);
                return;
              }
              search.value = "";
              state.filter = "";
              state.operation = key;
              showList();
              edit(operation, entry, event.currentTarget);
            }, {"data-action": entry.name});
            recommendation.append(need.ready ? hint(`${key} · ${caption(reason)}`) : node("div", {}, fix));
          }
          summary.textContent = `${selected} · ${plan.requests_planned} planned request${plan.requests_planned === 1 ? "" : "s"} · ${budget}`;
        }
      } catch (error) {
        if (summary.isConnected && version === selectionVersion) summary.textContent = `${selected} · ${error.message} · ${budget}`;
      }
    }, 180);
  }

  function reviewSelection(kind, event) {
    const version = selectionVersion;
    preparePlan(kind, display, event.currentTarget, [...state.selected], () => version === selectionVersion);
  }
  search.addEventListener("input", applyFilter);
  const reviewLive = mode === "scan" ? button("Review live run", event => reviewSelection("scan", event), {class: "primary"}) : null;
  const reviewOffline = button("Review offline suite", event => reviewSelection("suite", event), {class: mode === "suite" ? "primary" : null});
  const runBar = node("div", {class: "run-bar"},
    node("div", {}, recommendation, node("div", {}, code(state.project.origin ? state.project.origin + state.project.prefix : "Offline fixtures")), summary),
    reviewLive, reviewOffline,
    activeRun() ? button("View active run", () => go(state.project.id, "Runs", activeRun().id)) : null);
  if (state.project.review_digest) runBar.prepend(hint("The contract changed. Review saved cases in this revision before running."));
  showList();
  showDetail();
  updateSelection();
  state.refreshOperationEvidence = () => {
    if (!editing && !detail.contains(document.activeElement)) showDetail();
  };
  if (state.repeat) {
    const kind = state.repeat.kind === "suite" ? "suite" : "scan";
    state.repeat = null;
    const version = selectionVersion;
    setTimeout(() => preparePlan(kind, display, null, [...state.selected], () => version === selectionVersion), 0);
  }
  return node("section", {}, runBar, display,
    node("div", {class: "workbench"}, node("aside", {class: "inventory", "aria-label": "Operation inventory"}, searchField, count, list), detail));
}

function caseLabel(name, operation) {
  const imported = /^(har|postman)-[0-9a-f]{12}-(\d+)$/.exec(name);
  if (imported) return `${imported[1] === "har" ? "HAR exchange" : "Postman request or example"} ${imported[2]} · ${operation}`;
  return /^live-[0-9a-f]{16}$/.test(name) ? `Check ${operation}` : name;
}

function planCases(kind, names) {
  return kind === "suite" ? names.filter(name => state.cases[name]?.source === "fixture") : names;
}

async function preparePlan(kind, display, control, names = [...state.selected], isCurrent = () => true, excluded = 0, onMeasurement = null) {
  const request = Symbol();
  const project = state.project.id;
  planRequests.set(display, request);
  const current = () => display.isConnected && planRequests.get(display) === request && isCurrent();
  await work(control, "Checking selection and budget…", async () => {
    const requested = planCases(kind, names);
    const plan = await projectApi("plan", {cases: requested, kind}).catch(error => {
      if (current()) throw error;
    });
    if (!plan) return;
    if (!current()) return;
    const target = state.project.origin + state.project.prefix;
    const [authorization, approved] = checkbox(`I authorize the listed GET requests to ${target}`, {required: true});

    const [proxyField, useProxy] = checkbox("Associate this request with the running resilience proxy");
    const proxy = kind === "scan" && plan.requests_planned === 1 ? await projectApi("resilience/proxy-status").catch(() => null) : null;
    if (!current()) return;
    const proxyReady = proxy?.running && proxy.events.some(event => event.event === "ready");
    if (onMeasurement && !proxyReady) throw new Error("Choose one ready client request while the proxy is running.");
    const formNode = form({label: onMeasurement ? "Measure client request" : kind === "scan" ? "Run selected cases" : "Run offline suite", pending: "Starting run…", async run() {
      const run = await api("run", {project, kind, cases: requested, authorized: kind === "scan" && approved.checked, use_proxy: Boolean(onMeasurement) || useProxy.checked, ticket: plan.ticket});
      if (onMeasurement) await onMeasurement(run);
      else if (current()) go(project, "Runs", run.id);
    }},
    excluded ? hint(`${excluded} selected case${excluded === 1 ? " is" : "s are"} outside this ready-only run.`) : null,
    hint(`${plan.cases_planned} planned · ${plan.cases_skipped} skipped · ${plan.requests_planned}/${plan.request_budget} requests`),
    kind === "scan" ? authorization : null,
    !onMeasurement && proxyReady ? proxyField : null,
    node("ul", {class: "plain-list"}, plan.operations.flatMap(entry => entry.cases.map(item => {
      const configured = state.cases[item.name];
      const request = configured.source === "http" ? entry.operation.path_template.replace(/\{([^{}]+)\}/g, (_, name) => configured.path_parameters?.[name] ?? `{${name}}`) : "";
      const query = new URLSearchParams(configured.query_parameters || {}).toString();
      return node("li", {}, pathLabel(entry.operation), " · ", caseLabel(item.name, operationKey(entry.operation)), " · ", item.reason ? caption(item.reason) : item.state,
        configured.expected_status ? node("div", {}, `Expected HTTP ${configured.expected_status}`) : null,
        configured.auth_profile ? node("div", {}, `Profile ${configured.auth_profile} expects ${configured.expected_access}`) : null,
        item.candidate_rules.length ? node("details", {}, node("summary", {}, "Candidate checks"),
          node("ul", {}, item.candidate_rules.map(rule => node("li", {}, code(rule.rule), " · ", rule.condition)))) : null,
        request && item.state === "PLANNED" ? node("div", {}, code(request + (query ? `?${query}` : ""))) : null);
    }))));
    display.replaceChildren(node("section", {class: "panel"}, heading(kind === "scan" ? "Review live run" : "Review offline suite"), formNode));
    display.focus();
  });
}

function suggestedCaseName(operation, source) {
  const prefix = source === "http" ? "live" : "response";
  const slug = operation.key.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/-$/, "");
  const base = `${prefix}-${slug}`.slice(0, 120);
  let name = base;
  for (let suffix = 2; Object.hasOwn(state.cases, name); suffix++) name = `${base}-${suffix}`;
  return name;
}

function openProfiles(profile = "") {
  state.openCredential = profile;
  go(state.project.id, "Project settings");
}

function caseEditor(operation, entry, detail, done) {
  const editing = Boolean(entry.name);
  const live = entry.source === "http";
  const title = editing ? (live ? "Edit live case" : "Edit response case") : live ? "Add live case" : "Attach response";
  const back = button("Back to cases", () => done());
  const show = content => replace(detail, node("h2", {}, pathLabel(operation.operation)), heading(title, "h3"), content, back);
  if (!entry.fixture) {
    edit(null);
    return;
  }
  show(hint("Loading the saved response…"));
  work(null, "Loading fixture…", async () => {
    const fixture = await projectApi("fixture", {case: entry.name});
    if (back.isConnected) edit(fixture);
  });

  function edit(fixture) {
    const [nameField, name] = field("Case name", "input", {required: true, readonly: editing, maxlength: 128,
      pattern: "[a-zA-Z0-9][a-zA-Z0-9_.\\-]{0,127}", value: entry.name ?? suggestedCaseName(operation, entry.source)});
    fieldHint(nameField, name, editing ? "The case name identifies matching checks across runs." : "Use letters, digits, dots, underscores or hyphens.");
    const parameterFields = operation.parameters.filter(parameter => live || parameter.location === "path").map(parameter => {
      const previous = live ? entry[`${parameter.location}_parameters`]?.[parameter.name] : fixture?.path_parameters?.[parameter.name];
      const [container, input] = field(`${parameter.name} (${parameter.location}${parameter.required ? ", required" : ""})`, "input",
        {value: previous ?? parameter.example ?? "", autocomplete: "off"});
      if (previous == null && parameter.example != null) fieldHint(container, input, "Contract example. Confirm it matches your service.");
      return {container, input, parameter, missing: parameter.required && (previous == null || previous === "")};
    });
    const statuses = Object.keys(operation.response_media_types).filter(status => /^2[0-9]{2}$/.test(status));
    const proposed = live && statuses.length === 1 ? statuses[0] : "";
    const [statusField, status] = field(live ? "Expected HTTP status" : "Override expected HTTP status", "input",
      {type: "number", min: 100, max: 599, value: entry.expected_status ?? proposed});
    if (live && proposed) fieldHint(statusField, status, `HTTP ${proposed} is the success status declared in the contract.`);
    if (live && statuses.length > 1) fieldHint(statusField, status, `Choose the expected success status. The contract declares ${statuses.join(", ")}.`);

    const [profileField, profile] = field("Access profile", "select", {}, [
      option("", "Anonymous", entry.auth_profile), ...state.project.profiles.map(value => option(value, value, entry.auth_profile))
    ]);
    const [accessField, access] = field("Expected access", "select", {}, [option("allow", "Allow", entry.expected_access), option("deny", "Deny", entry.expected_access)]);
    const setProfile = () => {
      accessField.hidden = !profile.value;
      statusField.hidden = Boolean(profile.value);
      status.required = !profile.value && statuses.length > 1;
    };
    profile.addEventListener("change", setProfile);
    if (live) setProfile();

    const response = live ? null : responseFields(fixture, parameterFields);
    const advanced = live ? node("details", {class: "details", open: Boolean(entry.auth_profile) || !securityFor(operation).anonymous},
      node("summary", {}, "Access expectations"), profileField, accessField,
      button("Manage profiles", () => openProfiles(profile.value))) :
      node("details", {class: "details"}, node("summary", {}, "Case expectation"), statusField);
    const editor = form({label: "Save case", async run() {
      if (!editing && Object.hasOwn(state.cases, name.value)) {
        fieldProblem(name, "That case name already exists. Choose a different name.");
        return;
      }
      const caseData = {name: name.value, operation: operation.key, source: entry.source, ...(entry.enabled === false ? {enabled: false} : {})};
      if (status.value && (!live || !profile.value)) caseData.expected_status = Number(status.value);
      if (live) {
        Object.assign(caseData, editorParameters(parameterFields));
        if (profile.value) Object.assign(caseData, {auth_profile: profile.value, expected_access: access.value});
      } else if (entry.fixture) caseData.fixture = entry.fixture;

      const capture = response ? await response.observation(caseData.name, operation.operation) : {};
      if (capture == null) return;
      const saved = await projectApi("case", {case: caseData, create: !editing, ...capture}).catch(error => {
        if (/case name|case identifier/i.test(error.message)) fieldProblem(name, error.message);
        else if (capture.observation && /^(The fixture |Choose a response|Fixture |Set fixture )/i.test(error.message)) {
          response.reportProblem(error.message);
        } else throw error;
        return null;
      });
      if (!saved || !detail.contains(editor)) return;
      state.cases = saved;
      state.selected.add(caseData.name);
      done(caseData.name);
    }}, live ? [parameterFields.map(item => item.container), statusField, advanced] : response.content, nameField, live ? null : advanced);
    show(editor);
    const firstMissing = parameterFields.find(item => item.missing)?.input;
    if (!live) response.focus();
    else if (firstMissing) firstMissing.focus();
    else (statusField.hidden ? profile : status).focus();
  }
}

function editorParameters(fields) {
  const parameters = {path_parameters: {}, query_parameters: {}};
  for (const {parameter, input} of fields) {
    if (input.value !== "") parameters[`${parameter.location}_parameters`][parameter.name] = input.value;
  }
  return parameters;
}

function responseFields(fixture, parameters) {
  const [sourceField, source] = field("Response source", "select", {}, [
    option("manual", "Enter response", "manual"), option("file", "Import JSON file", "manual")
  ]);
  const [importField, upload] = fileField("Captured response file", ".json");
  const [observedField, observed] = field("Observed HTTP status", "input", {type: "number", min: 100, max: 599, value: fixture?.status});
  const [mediaField, media] = field("Observed media type", "input", {value: fixture ? fixture.media_type ?? "" : "application/json"});
  const [bodyField, body] = field("Observed JSON body", "textarea", {rows: 5},
    fixture && Object.hasOwn(fixture, "body") ? JSON.stringify(fixture.body, null, 2) : "");
  const [stateField, bodyState] = field("Body state", "select", {}, ["complete", "absent", "invalid", "truncated"].map(value =>
    option(value, value, fixture?.body_state ?? "complete")));
  const [identityField, identity] = field("Request identity", "select", {}, [
    option("", "Unspecified", fixture?.identity ?? ""), option("anonymous", "Anonymous", fixture?.identity),
    option("authenticated", "Authenticated", fixture?.identity)
  ]);
  const [accessField, access] = field("Expected access", "select", {}, [
    option("", "Unspecified", ""), option("allow", "Allow", ""), option("deny", "Deny", "")
  ]);
  if (typeof fixture?.expected_access === "boolean") access.value = fixture.expected_access ? "allow" : "deny";
  const cacheHeader = Object.entries(fixture?.headers ?? {}).find(([name]) => name.toLowerCase() === "cache-control")?.[1];
  const [cacheField, cache] = field("Observed Cache-Control", "input", {value: cacheHeader});
  const [expectedField, expected] = field("Expected cache directive", "input", {value: fixture?.expected_cache_directive});
  const advanced = node("details", {class: "details"}, node("summary", {}, "Response details"),
    stateField, identityField, accessField, cacheField, expectedField);
  const manual = node("div", {}, observedField, mediaField, bodyField, parameters.map(item => item.container), advanced);
  const [permission, consent] = checkbox("Save this response body and its provenance in the project");
  const errorText = node("p", {id: `${consent.id}-error`, class: "field-error", hidden: true});
  const permissionGroup = node("div", {}, permission, errorText);
  fieldFeedback.set(consent, errorText);
  consent.addEventListener("change", () => setFieldError(consent, ""));
  const draft = () => [observed, media, body, bodyState, identity, access, cache, expected, ...parameters.map(item => item.input)].map(control => control.value);
  const original = JSON.stringify(draft());
  function update() {
    importField.hidden = source.value !== "file";
    manual.hidden = !importField.hidden;
    upload.required = !importField.hidden;
    observed.required = !manual.hidden;
    bodyField.hidden = bodyState.value !== "complete";
    permissionGroup.hidden = Boolean(fixture && importField.hidden && JSON.stringify(draft()) === original);
  }
  manual.addEventListener("input", update);
  source.addEventListener("change", update);
  update();

  return {
    content: [sourceField, importField, manual, permissionGroup],
    focus: () => observed.focus(),
    reportProblem(text) {
      let control = body;
      if (source.value === "file") control = upload;
      else if (/media type|media_type/i.test(text)) control = media;
      else if (/status/i.test(text)) control = observed;
      else if (/path parameter/i.test(text)) control = parameters.find(item => !item.input.value)?.input ?? parameters[0]?.input ?? observed;
      else if (/expected_access|identity/i.test(text)) {
        advanced.open = true;
        control = identity;
      } else if (/cache/i.test(text)) {
        advanced.open = true;
        control = expected;
      } else if (bodyField.hidden) {
        advanced.open = true;
        control = bodyState;
      }
      fieldProblem(control, text);
    },
    async observation(name, operation) {
      if (permissionGroup.hidden) return {};
      if (!consent.checked) {
        fieldProblem(consent, "Confirm that this response can be saved in the project.");
        return null;
      }
      if (source.value === "file") {
        const observation = await inField(upload, async () => {
          const value = JSON.parse(await read(upload.files[0]));
          if (!value || value.method?.toUpperCase() !== operation.method || value.path_template !== operation.path_template) {
            throw new Error("Choose a response for this operation. The method and path template must match.");
          }
          return value;
        });
        return observation ? {observation, consent: true} : null;
      }
      const observation = {...fixture, case: name, method: operation.method, path_template: operation.path_template,
        path_parameters: editorParameters(parameters).path_parameters, status: Number(observed.value), media_type: media.value || null,
        body_state: bodyState.value};
      delete observation.body;
      if (bodyState.value === "complete") {
        try { observation.body = JSON.parse(body.value || "null"); }
        catch {
          fieldProblem(body, "Enter a valid JSON body, or choose a partial body state in Response details.");
          return null;
        }
      }
      for (const key of ["identity", "expected_access", "headers", "expected_cache_directive"]) delete observation[key];
      if (identity.value) observation.identity = identity.value;
      if (access.value) observation.expected_access = access.value === "allow";
      if (cache.value) observation.headers = {"Cache-Control": cache.value};
      if (expected.value) Object.assign(observation, {sensitive: true, expected_cache_directive: expected.value});
      return {observation, consent: true};
    }
  };
}

function assertionRow(assertion, origin) {
  return node("article", {class: "assertion"},
    node("div", {class: "assertion-title"}, node("strong", {"data-verdict": assertion.verdict}, assertion.verdict), code(assertion.rule)),
    origin ? hint(caption(origin)) : null,
    assertion.provenance ? hint(assertion.provenance) : null,
    assertion.field ? node("div", {class: "field-path"}, code(assertion.field)) : null,
    node("dl", {class: "junction values"},
      node("div", {class: "contract-side"}, node("dt", {}, "Expected"), node("dd", {}, assertion.expectation || "—")),
      node("div", {class: "evidence-side"}, node("dt", {}, "Observed"), node("dd", {}, assertion.observed_type ? code(assertion.observed_type) : assertion.reason))),
    assertion.observed_type ? hint(assertion.reason) : null);
}

function operationKey(operation) {
  return `${operation.method} ${operation.path_template}`;
}

function openOperation(operation) {
  const key = operationKey(operation);
  if (!state.project.operations.some(entry => entry.key === key)) return null;
  return button("Open operation", () => {
    state.operation = key;
    if (!key.toLowerCase().includes(state.filter.trim().toLowerCase())) state.filter = "";
    state.restoreOperation = true;
    go(state.project.id, "Operations");
  });
}

function runCase(name, attrs = {}) {
  if (!Object.hasOwn(state.cases, name)) return null;
  return button("Review single-case rerun", event => preparePlan(
    state.cases[name].source === "http" ? "scan" : "suite",
    document.querySelector("#single-plan"), event.currentTarget, [name]), attrs);
}

function reviewCase(item, result) {
  const raw = result.casesByName.get(item.name);
  const problem = raw?.reason && ["SKIPPED", "ERROR", "INCONCLUSIVE"].includes(raw.state);
  return node("details", {class: "evidence-case"},
    node("summary", {}, pathLabel(item.operation), " · ", caseLabel(item.name, operationKey(item.operation)), raw?.state ? ` · ${raw.state}` : "",
      problem ? ` · ${caption(raw.reason)}` : ""),
    hint(caption(item.source) + (raw?.reason ? ` · ${caption(raw.reason)}` : "")),
    node("div", {class: "case-actions"}, openOperation(item.operation), runCase(item.name)),
    item.assertions.map(assertion => assertionRow(assertion)));
}

function findingsFor(run, target, comparison, comparisonStatus) {
  if (!comparison) return node("section", {class: "baseline-status"}, heading("Baseline comparison", "h3"),
    hint("Choose a baseline to compare this run."));
  const {changes, diff} = comparison;
  const lead = changes.find(entry => entry.change.kind === "new_failure");
  const remaining = changes.filter(entry => entry !== lead);
  const counts = Object.entries(diff.counts).filter(([, count]) => count > 0);
  function finding(entry) {
    const {change} = entry;
    const evidence = entry.current ?? entry.baseline;
    const fingerprint = change.current?.fingerprint;
    return [
      change.exception ? hint(`Exception ${change.exception.status} until ${change.exception.expires_on}. ${change.exception.reason}`) : null,
      evidence ? assertionRow(evidence.assertion, evidence.case.source) : hint(`No assertion details were saved for ${change.check.rule}.`),
      node("div", {class: "case-actions"}, runCase(change.check.case), openOperation(change.check)),
      fingerprint && change.current?.verdict === "FAIL" ? exceptionEditor(fingerprint, run, target) : null
    ];
  }
  return node("section", {class: "baseline-status"},
    heading("Baseline comparison", "h3"),
    node("div", {class: "comparison-counts"},
      node("strong", {}, comparisonStatus.blocking ? "Blocking regression" :
        diff.compared_checks ? "No blocking regressions" : "No comparable checks"),
      node("span", {}, `${diff.compared_checks} comparable checks · ${diff.counts.unverified} unverified`),
      comparisonStatus.incomplete ? node("strong", {}, "Comparison incomplete") : null),
    counts.length ? hint(counts.map(([kind, count]) => `${count} ${caption(kind)}${count !== 1 && kind !== "unverified" ? "s" : ""}`).join(" · ")) :
      diff.compared_checks ? hint("No changes across the comparable checks.") : null,
    lead ? node("article", {class: "lead-finding", "aria-label": "First new failure"},
      node("h4", {}, "New failure", " · ", pathLabel(lead.change.check)), finding(lead)) : null,
    remaining.length ? node("details", {class: "details"}, node("summary", {}, `${remaining.length} ${lead ? "other " : ""}findings`),
      remaining.map(entry => node("details", {class: "change"},
        node("summary", {}, caption(entry.change.kind), " · ", pathLabel(entry.change.check),
          (entry.current ?? entry.baseline)?.assertion.field ? [" · ", code((entry.current ?? entry.baseline).assertion.field)] : null),
        finding(entry)))) : null);
}

async function loadReview(run, target) {
  await work(null, "Reading saved evidence…", async () => {
    const result = await projectApi("review", {run: run.id});
    if (!target.isConnected) return;
    const report = result.model.current;
    const coverage = report.coverage?.operations;
    const projectOperations = state.project.operations.length;
    const raw = result.raw;
    result.casesByName = new Map((raw.cases ?? []).map(entry => [entry.case, entry]));
    const recorded = new Map();
    for (const item of report.cases) {
      const key = operationKey(item.operation);
      const operation = recorded.get(key) ?? {executed: false, incomplete: false};
      for (const assertion of item.assertions) {
        if (["PASS", "FAIL", "WARN"].includes(assertion.verdict)) operation.executed = true;
        else operation.incomplete = true;
      }
      recorded.set(key, operation);
    }
    const checkedOperations = state.project.operations.filter(item => recorded.get(item.key)?.executed).length;
    const comparison = result.model.comparison;
    const [exportField, exportType] = field("Export format", "select", {}, [
      ["evidence", "Evidence JSON"], ["html", "Standalone HTML"], ["sarif", "SARIF"], ["text", "Report text"], ["markdown", "Report Markdown"],
      ...(comparison ? [["diff_json", "Comparison JSON"], ["diff_text", "Comparison text"], ["summary", "Comparison summary"]] : []),
      ...(result.observed ? [["observation", "Client observation JSON"]] : [])
    ].map(([value, label]) => option(value, label, "evidence")));
    const [filterField, filter] = field("Filter evidence", "input", {type: "search"});
    const items = node("div");
    const indexed = report.cases.map(item => [item, JSON.stringify(item).toLowerCase()]);
    function renderItems() {
      const input = filter.value.toLowerCase().trim();
      const matches = indexed.filter(([, text]) => text.includes(input));
      items.replaceChildren(...matches.map(([item]) => reviewCase(item, result)));
      if (!matches.length) items.append(hint("No matching evidence."));
    }
    filter.addEventListener("input", renderItems);
    renderItems();
    const scanCoverage = run.kind === "scan" && raw.schema_version !== "1" ? [...recorded.values()] : null;
    const scope = coverage || scanCoverage;
    const denominator = coverage ? coverage.filter(item => item.selected).length : scanCoverage?.length;
    const scopeLabel = coverage ? "selected" : "recorded";
    const totals = Object.entries(report.counts);
    const verdicts = counts => node("div", {class: "totals"}, counts.map(([verdict, count]) =>
      node("span", {"data-verdict": verdict}, `${verdict} ${count}`)));
    const operationCoverage = node("section", {class: "run-coverage", "aria-label": "Operation coverage"},
      node("p", {}, `${checkedOperations}/${projectOperations} project operations with executed assertions in this run`),
      scope ? node("p", {}, `${scope.filter(item => item.executed).length}/${denominator} ${scopeLabel} operations with executed checks · ${scope.filter(item => item.incomplete).length}/${denominator} ${scopeLabel} operations incomplete`) :
        hint(raw.schema_version === "1" ? "This v1 report has no operation coverage." : "Operation coverage was not saved in this report."));
    const execution = node("section", {class: "run-outcomes"},
      heading("Observed outcomes", "h3"),
      totals.some(([, count]) => count) ? verdicts(totals.filter(([, count]) => count)) : hint("No assertions recorded."));
    const findings = findingsFor(run, target, comparison, result.comparison_status);
    const reference = state.runs.find(entry => entry.id === state.project.baseline);
    const metadata = [run.kind === "import" ? "Imported" : caption(run.state), run.scope, runDate.format(new Date(run.started)),
      reference ? "Reference · " + runLabel(reference) : state.project.baseline ? "Reference · " + state.project.baseline.slice(-6) : ""].filter(Boolean).join(" · ");
    const scopeText = run.kind === "scan" && raw.schema_version !== "1" ?
      `Checks ran on ${checkedOperations} of ${projectOperations} current project operations.` : result.answer.scope;
    const rerun = result.answer.case && run.kind !== "import" ? runCase(result.answer.case, {class: "primary"}) : null;
    replace(target, answerPanel(result.answer, {share: result.share, scope: scopeText, metadata, actions: [rerun], run}),
      node("div", {id: "single-plan", tabindex: "-1"}), findings, operationCoverage, contractReview(run.id), execution,
      node("section", {}, heading("Case evidence", "h3"), filterField, items),
      node("details", {class: "details"}, node("summary", {}, "Run details"),
        node("dl", {class: "metadata"}, node("dt", {}, "Exact start time"), node("dd", {}, code(run.started)),
          run.environment ? [node("dt", {}, "Environment"), node("dd", {}, code(run.environment + (run.prefix ?? "")))] : null,
          raw.requests_attempted != null ? [node("dt", {}, "Transport"),
            node("dd", {}, `${raw.requests_sent} sent · ${raw.requests_attempted}/${raw.request_budget} attempts`)] : null,
          node("dt", {}, "Cases skipped"), node("dd", {}, (raw.cases ?? []).filter(item => item.state === "SKIPPED").length)),
        verdicts(totals.filter(([, count]) => !count))),
      node("details", {class: "details"}, node("summary", {}, "Export evidence"),
        form({label: "Download export", async run() {
          download(await projectApi("export", {run: state.run, format: exportType.value}));
        }}, exportField)));
    if (document.activeElement === target.parentElement) {
      focusHeading(".answer-panel h2");
    }
  });
}

function contractReview(run) {
  const content = node("div");
  function revision(title, operation) {
    if (!operation) return node("div", {}, heading(title, "h4"), hint("Operation absent"));
    const selection = operation.selected == null ? "Selection unknown" :
      operation.selected ? "Selected" : "Not selected";
    const execution = operation.executed == null ? "Execution unknown" :
      operation.executed ? "Checks ran" : "No checks ran";
    return node("div", {}, heading(title, "h4"),
      hint([selection, execution, operation.incomplete ? "Incomplete" : null].filter(Boolean).join(" · ")),
      operation.operation_id ? hint(`operationId ${operation.operation_id}`) : null,
      node("ul", {}, operation.declared_responses.map(response => node("li", {},
        code(response.status), " ", response.observed === true ? "Observed" :
          response.observed === false ? "Not observed" : "Observation unknown",
        response.media_types.length ? hint(`Declared media types ${response.media_types.join(", ")}`) : null,
        response.observed_media_types.length ? hint(`Observed declarations ${response.observed_media_types.join(", ")}`) : null))),
      operation.observed_responses.length ? node("ul", {}, operation.observed_responses.map(observed => node("li", {},
        `HTTP ${observed.status} · ${observed.media_type ?? "Media type unknown"} · body check ${caption(observed.body_check)}`))) : null);
  }
  const load = button("Compare contract revisions", event => work(event.currentTarget, "Reading saved contract revisions…", async () => {
    const comparison = await projectApi("contract-review", {run});
    if (!content.isConnected) return;
    const title = node("h3", {tabindex: -1}, "Contract inventory");
    const reportState = {matched: "Revision verified", absent: "No report supplied", unknown: "Revision unknown", digest_mismatch: "Report belongs to another revision"};
    replace(content, title,
      hint(`Baseline evidence · ${reportState[comparison.baseline_report]}. Current evidence · ${reportState[comparison.current_report]}.`),
      comparison.operations.map(item => node("details", {class: "details contract-operation"},
        node("summary", {}, code(`${item.method} ${item.path_template}`), " · ", item.change,
          item.operation_id_changed ? " · operationId changed" : ""),
        node("div", {class: "junction"}, revision("Baseline", item.baseline), revision("Current", item.current)))));
    title.focus();
  }));
  return node("details", {class: "details"}, node("summary", {}, "Contract and observed responses"),
    hint("The inventory tracks declared operations. The run comparison tracks changes in observed evidence."), load, content);
}

function exceptionEditor(fingerprint, selectedRun, target) {
  const [reasonField, reason] = field("Exception reason", "input", {required: true, maxlength: 300});
  const [dateField, expiry] = field("Expiration date", "input", {type: "date", required: true});
  return node("details", {}, node("summary", {}, "Record an exception"),
    form({label: "Save exception", async run() {
      await projectApi("exception", {fingerprint, reason: reason.value, expires_on: expiry.value});
      await loadReview(selectedRun, target);
    }}, reasonField, dateField));

}

const runDate = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});

function runLabel(run) {
  return `${runDate.format(new Date(run.started))} · ${run.scope} · ${run.id.slice(-6)}`;
}

function runsView() {
  const current = state.runs.find(run => run.id === state.run) ?? state.runs[0];
  if (current) state.run = current.id;
  const detail = node("div", {class: "operation-detail"});
  const [reportField, reportFile] = fileField("Saved evidence report", ".json");
  async function setBaseline(id) {
    const project = state.project;
    await projectApi("settings", {baseline: id});
    if (state.project !== project) return;
    project.baseline = id;
    if (!detail.isConnected) return;
    render();
    const result = view.querySelector(".run-summary");
    if (result) {
      result.tabIndex = -1;
      result.focus();
    }
  }
  if (current) {
    const result = node("div");
    const terminal = !["running", "cancelling"].includes(current.state);
    detail.append(node("section", {class: "run-summary"}, current.has_evidence ? null : heading("Run evidence"),
      current.has_evidence ? null : node("div", {class: "run-state"}, node("strong", {}, caption(current.state)),
        node("span", {}, current.scope), node("time", {datetime: current.started}, runDate.format(new Date(current.started)))),
      current.error ? hint(current.error) : null,
      ["cancelled", "timed out", "interrupted"].includes(current.state) ?
        node("p", {class: "partial-run"}, "Partial run. Evidence covers cases recorded before it stopped.") : null,
      current.state === "running" ? button("Cancel run", event => work(event.currentTarget, "Cancelling…", async () => {
        await projectApi("cancel", {run: current.id});
        await refreshRuns();
      })) : null, result));
    if (current.has_evidence) setTimeout(() => loadReview(current, result), 0);
    else if (terminal) result.append(hint("No evidence was recorded for this run."));
    else result.append(hint("The run continues if you reload this page."));
  } else detail.append(heading("Run evidence"), hint("Run a case or import a saved evidence report."));
  const [historyField, history] = field("Open a run", "select", {}, state.runs.map(run => option(
    run.id, runLabel(run) + (run.id === state.project.baseline ? " · Baseline" : ""), state.run)));
  history.addEventListener("change", () => go(state.project.id, "Runs", history.value));
  const saved = state.runs.filter(run => run.has_evidence);
  const [baselineField, baseline] = field("Baseline run", "select", {}, [
    option("", "No baseline selected", state.project.baseline),
    ...saved.map(run => option(run.id, runLabel(run), state.project.baseline))
  ]);
  const older = state.runs.slice(state.runs.findIndex(run => run.id === state.run) + 1);
  const previous = older[0];
  const suggestion = node("div");
  if (current?.state === "complete" && !state.project.baseline) {
    projectApi("reference-suggestion", {run: current.id}).then(({compared, candidate}) => {
      if (suggestion.isConnected && candidate) suggestion.append(
        hint(`Previous result with ${compared} comparable checks: ${runLabel(candidate)}`),
        button("Use previous result as reference", event => work(event.currentTarget, "Saving reference…", () => setBaseline(candidate.id))));
    }).catch(() => {});
  }
  const browser = historyBrowser({
    name: "runs", load: query => projectApi("run-list", query),
    fields: [["day", "Run date", "date"], ["operation", "Run operation", "search"]],
    row: run => node("p", {}, node("a", {href: `#${state.project.id}/1/${run.id}`}, runLabel(run)),
      run.id === state.project.baseline ? " · Baseline" : "")
  });
  return node("div", {class: "runs-layout"}, detail,
    node("aside", {class: "run-tools", "aria-label": "Run history and baseline"},
      current?.has_evidence ? button(state.project.baseline === current.id ? "Remove baseline" : "Use as baseline", event =>
        work(event.currentTarget, "Saving baseline…", () => setBaseline(state.project.baseline === current.id ? "" : current.id))) : null,
      suggestion, node("details", {}, node("summary", {}, "Run history and baseline"),
        state.runs.length ? historyField : null,
        previous ? node("p", {}, node("a", {href: `#${state.project.id}/1/${previous.id}`}, "Open previous run")) : null,
        saved.length ? form({label: "Save baseline", run: () => setBaseline(baseline.value)}, baselineField) : null, browser),
      node("details", {}, node("summary", {}, "Import evidence"), form({label: "Import report", async run() {
        const result = await projectApi("import-report", {document: await read(reportFile.files[0])});
        go(state.project.id, "Runs", result.id);
      }}, reportField))));
}

function settingsView() {
  const [prefixField, prefix] = field("Authorized path prefix", "input", {value: state.project.prefix, required: true});
  const [budgetField, budget] = field("Request budget", "input", {type: "number", min: 0, max: 20, value: state.project.budget, required: true});
  const [profileField, profile] = field("Profile name", "input", {id: "profile-name", required: true,
    value: state.openCredential ?? "", pattern: "[a-zA-Z0-9][a-zA-Z0-9_.\\-]{0,63}", maxlength: 64, autocomplete: "off"});
  const [credentialField, credential] = field("Bearer credential for this session", "input", {id: "session-credential",
    type: "password", autocomplete: "off", maxlength: 4096});
  const [contractField, contract] = fileField("Updated OpenAPI file", ".json,.yaml,.yml");
  const refresh = async () => {
    const data = state.project.schema_url ? {} : {
      document: await read(contract.files[0]), extension: /\.ya?ml$/i.test(contract.files[0].name) ? "yaml" : "json"
    };
    await projectApi("refresh", data);
    await loadPage();
    message.textContent = "Contract refreshed.";
  };
  const profiles = state.project.profiles.map(name => {
    const connected = state.sessionProfiles.includes(name);
    return node("li", {class: "profile-row"}, code(name), node("span", {}, connected ? "Credential set for this session" : "No session credential"),
      connected ? button("Clear credential", event => work(event.currentTarget, "Clearing credential…", async () => {
        await projectApi("settings", {profile: name, credential: ""});
        await loadPage();
        message.textContent = "Session credential cleared.";
        document.querySelector("#profile-name")?.focus();
      }), {"aria-label": `Clear credential for ${name}`}) : null);
  });
  return node("div", {class: "settings-grid"},
    node("section", {class: "panel"}, heading("Contract"), state.project.schema_url ? code(state.project.schema_url) : hint("Offline contract"),
      state.project.schema_url ? button("Refresh contract", event => work(event.currentTarget, "Refreshing contract…", refresh)) :
        form({label: "Replace contract", run: refresh}, contractField),
      state.project.review_digest ? button("Acknowledge contract change", event => work(event.currentTarget, "Saving review…", async () => {
        await projectApi("settings", {acknowledge: true});
        await loadPage();
      })) : null),
    state.project.origin ? node("section", {class: "panel"}, heading("Execution scope"),
      form({label: "Save scope", async run() {
        const saved = await inField(prefix, () => projectApi("settings", {prefix: prefix.value, budget: Number(budget.value)}));
        if (saved) {
          await loadPage();
          message.textContent = "Execution scope saved.";
        }
      }}, prefixField, budgetField)) : null,
    state.project.origin ? node("section", {class: "panel"}, heading("Access profiles"),
      profiles.length ? node("ul", {class: "plain-list"}, profiles) : hint("No access profiles configured."),
      hint("Bearer credentials are available until you clear them or quit EndNext."),
      form({label: "Save profile", async run() {
        const saved = await projectApi("settings", {profile: profile.value, credential: credential.value}).catch(error => {
          if (/profile/i.test(error.message)) fieldProblem(profile, error.message);
          else if (/credential/i.test(error.message)) fieldProblem(credential, error.message);
          else throw error;
          return null;
        });
        if (!saved) return;
        credential.value = "";
        await loadPage();
        message.textContent = "Profile saved.";
        document.querySelector("#profile-name")?.focus();
      }}, profileField, credentialField)) : null);
}

function render() {
  const content = state.tab === "Operations" ? renderOperations() :
    state.tab === "Runs" ? runsView() : state.tab === "Project settings" ? settingsView() :
    state.tab === "Import / Export" ? offlineTools() : resilienceView();
  view.replaceChildren(projectHeader(), content);
}

async function refreshRuns() {
  if (!state.project) return;
  const identifier = state.project.id;
  const runs = await projectApi("history", {run: state.run, include_baseline: true});
  if (state.project?.id !== identifier) return;
  const previous = state.runs.find(run => run.id === state.run);
  state.runs = runs;
  const current = state.runs.find(run => run.id === state.run);
  if (state.tab === "Runs" && previous?.state !== current?.state) render();
  schedule();
}

function schedule() {
  clearTimeout(poll);
  if (activeRun()) poll = setTimeout(() => refreshRuns().catch(() => schedule()), 600);
}

async function loadPage(focus = false) {
  const epoch = ++pageEpoch;
  clearTimeout(poll);
  const [id, tab, run] = location.hash.slice(1).split("/");
  if (id === "example" || id === "report") {
    state.project = null;
    if (id === "report" && !state.openReport) {
      showUnavailableResult("This temporary result has closed. Open its original report again or use the standalone HTML export.");
      return;
    }
    if (id === "example") {
      const scenario = tab || "regression";
      const result = await api("example", {scenario});
      if (epoch !== pageEpoch) return;
      readOnlyResult(result, "Offline example", scenario);
    } else readOnlyResult(state.openReport.result, state.openReport.title, null, state.openReport.document);
    if (focus) focusHeading();
    return;
  }
  if (!id || id === "import-contract") {
    state.project = null;
    await home(epoch, id === "import-contract");
    if (!id && focus && epoch === pageEpoch) focusHeading();
    return;
  }
  let data;
  try {
    data = await api("project", {project: id, run, include_baseline: true});
  } catch (error) {
    if (!run || epoch !== pageEpoch) throw error;
    showUnavailableResult(error.message);
    return;
  }
  if (epoch !== pageEpoch) return;
  if (state.project?.id !== id) {
    state.operation = data.project.operations[0]?.key ?? "";
    state.filter = "";
    state.selected = new Set(state.repeat?.cases?.filter(name => data.cases[name]) ?? Object.keys(data.cases).filter(name => data.cases[name].enabled !== false).slice(0, 256));
    state.lastEvidence = null;
  }
  if (state.project?.id === id) {
    for (const name of Object.keys(data.cases)) if (!Object.hasOwn(state.cases, name) && data.cases[name].enabled !== false) state.selected.add(name);
    for (const name of state.selected) if (!Object.hasOwn(data.cases, name)) state.selected.delete(name);
  }
  state.tab = tabs[Number(tab)] ?? tabs[0];
  state.project = data.project;
  state.cases = data.cases;
  state.sessionProfiles = data.session_profiles;
  state.runs = data.runs;
  state.run = run ?? "";
  render();
  if (focus) {
    if (state.tab === "Project settings" && state.openCredential !== undefined) {
      const target = state.openCredential ? "#session-credential" : "#profile-name";
      state.openCredential = undefined;
      document.querySelector(target)?.focus();
    } else if (state.restoreOperation) {
      state.restoreOperation = false;
      const row = [...view.querySelectorAll("[data-key]")].find(item => item.dataset.key === state.operation);
      if (row) row.focus();
      else focusHeading(".operation-detail h2");
    } else focusHeading();
  }
  schedule();
  if (state.tab === "Operations") {
    const latest = state.runs.find(entry => entry.state === "complete");
    if (latest) {
      try {
        const result = await projectApi("review", {run: latest.id});
        if (epoch === pageEpoch) {
          state.lastEvidence = result;
          state.refreshOperationEvidence?.();
        }
      } catch {
        // Opening a project remains possible when its latest evidence cannot be read.
      }
    }
  }
}

function showUnavailableResult(message) {
  state.project = null;
  replace(view, node("div", {class: "reader"}, heading("Result unavailable", "h1"), hint(message),
    node("a", {href: "#"}, "Back to projects")));
  focusHeading();
}

function trafficImport(kind) {
  const isHar = kind === "har";
  const label = isHar ? "HTTP archive (HAR)" : "Postman collection";
  const itemName = isHar ? "archive" : "collection";
  const [fileFieldNode, file] = fileField(label, isHar ? ".har,.json" : ".json");
  file.required = true;
  const preview = node("div");
  file.addEventListener("change", () => preview.replaceChildren());
  return node("section", {class: "panel"}, heading(isHar ? "Import HTTP archive" : "Import Postman collection"),
    hint(isHar ? "Match captured responses to this project. EndNext reads the file without sending requests." :
      "Match saved requests and examples to this project. Scripts and requests never run during import."),
    form({label: isHar ? "Preview HAR" : "Preview collection", pending: `Reading the ${itemName}…`, async run() {
      preview.replaceChildren();
      const selectedFile = file.files[0];
      let document;
      const result = await inField(file, async () => {
        document = await read(selectedFile);
        return projectApi(`${kind}-preview`, {document});
      });
      if (!result || file.files[0] !== selectedFile || !preview.isConnected) return;
      const choices = {};
      const assignments = {};
      const title = node("h3", {tabindex: -1}, isHar ? "Archive preview" : "Collection preview");
      const rows = result.exchanges.map(item => {
        const caseChoice = node("div");
        const showCases = key => {
          caseChoice.replaceChildren();
          delete assignments[item.number];
          const cases = item.cases[key];
          if (!cases) return;
          const [choose, control] = field(`Case for exchange ${item.number}`, "select", {}, [
            cases.unchanged ? option("", `Keep ${cases.unchanged} unchanged`) :
              option("skip", "Skip this exchange"),
            option("new", "Add as a separate case"),
            ...cases.candidates.filter(name => name !== cases.unchanged)
              .map(name => option(`update:${name}`, `Update ${name}`))
          ]);
          if (!cases.candidates.length) control.value = "new";
          assignments[item.number] = control.value;
          control.addEventListener("change", () => { assignments[item.number] = control.value; });
          caseChoice.append(choose);
        };
        let operation = hint("No matching operation in this project.");
        if (item.operations.length === 1) {
          operation = code(item.operations[0]);
          showCases(item.operations[0]);
        }
        if (item.operations.length > 1) {
          const [choose, control] = field(`Operation for exchange ${item.number}`, "select", {}, [
            option("", "Skip ambiguous exchange", ""), ...item.operations.map(key => option(key, key))
          ]);
          control.addEventListener("change", () => {
            choices[item.number] = control.value;
            showCases(control.value);
          });
          operation = choose;
        }
        return node("li", {}, node("p", {}, `Exchange ${item.number} · ${item.method}`), operation, caseChoice,
          hint(item.status == null ? "No saved response. You can attach one later." : `HTTP ${item.status} · ${
            item.withheld ? "Sensitive body withheld" : item.body_state === "complete" ? "JSON response available" : caption(item.body_state) + " body"}`));
      });
      replace(preview, title, node("ol", {class: "import-preview"}, rows),
        result.exchanges.some(item => item.operations.length) ?
          form({label: `Save ${itemName} cases`, async run() {
            const saved = await projectApi(`${kind}-import`, {document, ticket: result.ticket, consent: true, choices, assignments});
            if (!preview.isConnected) return;
            await loadPage();
            message.textContent = `${saved.imported} ${itemName} cases saved.`;
            focusHeading();
          }}) : null);
      title.focus();
    }}, fileFieldNode), preview);
}

function offlineTools() {
  const [planField, plan] = fileField("Offline bundle or existing suite plan", ".json,.toml");
  plan.required = true;
  const [fixturesField, fixtures] = field("Matching fixture files", "input", {type: "file", accept: ".json", multiple: true});
  const [policyField, policy] = fileField("Exception policy", ".toml");
  policy.required = true;
  return node("div", {class: "settings-grid"},
    node("section", {class: "panel"}, heading("Offline suite"),
      form({label: "Import offline suite", async run() {
        const source = plan.files[0];
        const files = {};
        const loaded = await inField(fixtures, async () => {
          if (fixtures.files.length > 16) throw new Error("Choose at most 16 fixture files.");
          for (const file of fixtures.files) {
            if (Object.hasOwn(files, file.name)) throw new Error("Choose fixtures with distinct file names.");
            Object.defineProperty(files, file.name, {value: JSON.parse(await read(file)), enumerable: true});
          }
          return true;
        });
        if (!loaded) return;
        const result = await inField(plan, async () => projectApi("offline-import", source.name.endsWith(".toml")
          ? {document: await read(source), format: "toml", files}
          : {bundle: JSON.parse(await read(source, 20 * 1048576)), format: "json"}));
        if (!result) return;
        await loadPage();
        message.textContent = `${result.imported} offline cases imported. Missing fixtures stay visible.`;
      }}, planField, fixturesField),
      button("Export offline bundle", event => work(event.currentTarget, "Preparing offline bundle…", async () => {
        download(await projectApi("offline-export"));
      }))),
    node("section", {class: "panel"}, heading("Finding exception policy"),
      hint("Record individual exceptions from the finding in Runs."),
      form({label: "Import exceptions", async run() {
        const saved = await inField(policy, async () => {
          const exceptions = await read(policy.files[0]);
          await projectApi("settings", {exceptions});
          return exceptions;
        });
        if (saved != null) {
          state.project.exceptions = saved;
          render();
          message.textContent = "Exception policy saved.";
          focusHeading();
        }
      }}, policyField),
      state.project.exceptions ? button("Export exception policy", () => download({
        text: state.project.exceptions, name: "endnext-exceptions.toml", type: "application/toml"
      })) : null),
    trafficImport("har"), trafficImport("postman"));
}

const resilienceContexts = new Map();

function resilienceView() {
  const id = state.project.id;
  const project = state.project;
  const context = resilienceContexts.get(id) ?? {mode: "", client: "retry", scenarioSelection: {}};
  resilienceContexts.set(id, context);
  const call = (action, payload = {}) => api(`resilience/${action}`, {project: id, ...payload});
  const screen = node("section", {class: "resilience-flow"});
  function choose(mode) {
    context.mode = mode;
    draw();
    screen.querySelector("h2").focus();
  }
  function draw() {
    const mode = context.mode;
    const title = mode === "simulate" ? "Simulate a scenario" :
      mode === "measure" ? "Measure a real client" : "Resilience";
    const header = node("h2", {tabindex: -1}, title);
    if (!mode) {
      replace(screen, header, node("div", {class: "settings-grid"},
        node("section", {class: "panel"}, heading("Simulate a scenario", "h3"),
          hint("Replay a sequence with the built-in retry or single-attempt client."),
          button("Simulate a scenario", () => choose("simulate"))),
        node("section", {class: "panel"}, heading("Measure a real client", "h3"),
          hint("Run a local proxy, observe an application request and link the evidence."),
          button("Measure a real client", () => choose("measure")))));
      return;
    }
    const result = node("div", {class: "tool-result"});
    const showResult = artifact => {
      context[mode + "Result"] = artifact;
      replace(result, artifact ? resilienceResult(artifact) : null);
    };
    const savedResult = context[mode + "Result"];
    if (savedResult) replace(result, resilienceResult(savedResult));
    let scenario = null;
    const selected = () => scenario;
    const actions = mode === "simulate" ? simulationActions(call, context, selected, showResult) :
      measurementActions(call, context, project, state.runs, selected, showResult);
    function changed(item) {
      scenario = item;
      actions.update();
    }
    replace(screen,
      node("div", {class: "resilience-toolbar"}, header, button("Resilience paths", () => choose(""))),
      node("div", {class: "resilience-workbench"},
        scenarioPicker(call, context.scenarioSelection, mode, project.scenarios, changed),
        node("div", {class: "resilience-actions"}, actions.content, result)));
    actions.update();
  }
  draw();
  if (!context.mode) {
    call("proxy-status").then(status => {
      if (screen.isConnected && !context.mode && status.running) {
        context.scenarioSelection.measure ??= status.events.find(event => event.event === "ready")?.case;
        choose("measure");
      }
    }).catch(() => {});
  }
  return screen;
}

function showSequence(steps) {
  const description = step => [code(step.outcome), ` · ${step.delay_ms ?? 0} ms`];
  return node("ol", {class: "sequence"}, steps.map(step => node("li", {}, step.alternatives ?
    ["Choose one outcome", node("ul", {}, step.alternatives.map(item => node("li", {}, description(item))))] : description(step))));
}

function seedControl(value = "") {
  return field("Seed for alternatives", "input", {value, inputmode: "numeric", required: true, pattern: "[0-9]{1,19}", autocomplete: "off"});
}

function scenarioPicker(call, selection, mode, stored, changed) {
  const [savedField, saved] = field("Saved scenario", "select", {}, [
    option("", "Choose a scenario", selection[mode] ?? ""),
    ...Object.keys(stored).map(name => option(name, name, selection[mode]))
  ]);
  const sequence = node("div", {class: "scenario-sequence"});
  const draft = node("div", {class: "scenario-draft"});
  const [importField, input] = fileField("Existing scenario or template", ".toml");
  input.required = true;
  const importTools = node("details", {class: "details"}, node("summary", {}, "Import scenario"),
    form({label: "Preview import", async run() {
      const text = await inField(input, () => read(input.files[0]));
      if (text == null) return;
      const artifact = await inField(input, () => call("inspect", {scenario: text}));
      if (artifact) {
        importTools.open = false;
        showImport(artifact, text);
      }
    }}, importField));
  const add = button("New scenario", () => editScenario({
    name: copyName("dependency-retry"),
    expected_status: 200, min_attempts: 3, max_attempts: 3, recovery_budget_ms: 2000,
    steps: [{outcome: 503, delay_ms: 75}, {outcome: 429, delay_ms: 100}, {outcome: 200, delay_ms: 25}]
  }, add));
  function copyName(name) {
    const base = name.slice(0, 118);
    let choice = base;
    for (let index = 1; Object.hasOwn(stored, choice); index++) choice = `${base}-${index + 1}`;
    return choice;
  }
  function select() {
    const item = Object.hasOwn(stored, saved.value) ? stored[saved.value] : null;
    selection[mode] = item?.name ?? "";
    replace(draft);
    sequence.hidden = false;
    replace(sequence, item ? [
      heading(item.name, "h4"), item.seed != null ? hint(`Seed ${item.seed}`) : null,
      showSequence(item.steps),
      node("div", {class: "case-actions"}, button("Edit a copy", event => work(event.currentTarget, "Reading saved scenario…", async () => {
        const artifact = await call("inspect", {scenario: item.text});
        if (sequence.isConnected) editScenario({...artifact.editor, name: copyName(artifact.name + "-copy")}, saved);
      })), button("Download scenario TOML", () => download({text: item.text, name: item.name + ".toml", type: "text/plain"})))
    ] : hint("Choose a saved scenario, import one, or create a new scenario."));
    changed(item);
  }
  saved.addEventListener("change", select);
  function startDraft(...contents) {
    sequence.hidden = true;
    replace(draft, ...contents);
    changed(null);
    draft.querySelector("h4").focus();
  }
  function cancel(trigger) {
    select();
    trigger.focus();
  }
  async function save(scenario, seed, create = false) {
    const item = await call("scenario", {scenario, seed, save: true, create});
    stored[item.name] = item;
    if (!saved.isConnected) return;
    if (![...saved.options].some(entry => entry.value === item.name)) saved.append(option(item.name, item.name, item.name));
    saved.value = item.name;
    select();
    const title = sequence.querySelector("h4");
    title.tabIndex = -1;
    title.focus();
  }
  function showImport(artifact, text) {
    const [seedField, seed] = seedControl();
    startDraft(node("h4", {tabindex: -1}, artifact.template ? "Template with alternatives" : "Concrete sequence"),
      hint(artifact.name), showSequence(artifact.editor.steps),
      form({label: artifact.template ? "Generate and save scenario" : "Save imported scenario", async run() {
        if (artifact.template) await inField(seed, () => save(text, seed.value));
        else await save(text, "");
      }}, artifact.template ? seedField : null),
      node("div", {class: "case-actions"},
        button("Edit a copy", () => editScenario({...artifact.editor, name: copyName(artifact.name + "-copy")}, importTools.querySelector("summary"))),
        button("Cancel import", () => cancel(importTools.querySelector("summary")))));
  }
  function editScenario(values, trigger) {
    startDraft(node("h4", {tabindex: -1}, "Scenario editor"),
      scenarioEditor(values, save), button("Cancel editing", () => cancel(trigger)));
  }
  select();
  return node("section", {class: "panel scenario-panel"}, heading("Scenario", "h3"),
    savedField, add, importTools, sequence, draft);
}

function scenarioEditor(values, save) {
  const fields = new Map();
  for (const [key, label, attrs] of [
    ["name", "Scenario name", {maxlength: 128, pattern: "[a-zA-Z0-9][a-zA-Z0-9_.\\-]{0,127}"}],
    ["expected_status", "Expected final status", {type: "number", min: 200, max: 299}],
    ["min_attempts", "Minimum attempts", {type: "number", min: 1, max: 20}],
    ["max_attempts", "Maximum attempts", {type: "number", min: 1, max: 20}],
    ["recovery_budget_ms", "Recovery budget in milliseconds", {type: "number", min: 0, max: 60000}],
  ]) fields.set(key, field(label, "input", {...attrs, value: values[key], required: true}));
  const [seedField, seed] = seedControl();
  const steps = node("ol", {class: "scenario-steps"});
  function setSeedVisibility() {
    const template = [...steps.children].some(step => step.querySelectorAll("fieldset").length > 1);
    seedField.hidden = !template;
    seed.required = template;
  }
  function addStep(data) {
    if (steps.children.length >= 20) return;
    const alternatives = node("div");
    const addAlternative = button("Add alternative", () => addOutcome({outcome: 429, delay_ms: 0}, true));
    const removeStep = button("Remove step", () => {
      if (steps.children.length > 1) {
        const next = item.nextElementSibling || item.previousElementSibling;
        item.remove();
        next.querySelector("input").focus();
        setSeedVisibility();
      }
    });
    function addOutcome(step, focus = false) {
      if (alternatives.children.length >= 20) return;
      const [outcomeField, outcome] = field("Outcome", "input", {value: step.outcome, required: true, placeholder: "503, timeout, disconnect or forward"});
      const [delayField, delay] = field("Delay in milliseconds", "input", {type: "number", min: 0, max: 5000, value: step.delay_ms ?? 0, required: true});
      const row = node("fieldset", {class: "step-option"}, node("legend", {}, "Outcome and delay"), outcomeField, delayField,
        button("Remove outcome", () => {
          if (alternatives.children.length > 1) {
            row.remove();
            addAlternative.focus();
            setSeedVisibility();
          }
        }));
      row.readStep = () => ({outcome: /^\d+$/.test(outcome.value) ? Number(outcome.value) : outcome.value, delay_ms: Number(delay.value)});
      alternatives.append(row);
      if (focus) outcome.focus();
      setSeedVisibility();
    }
    const item = node("li", {}, alternatives, node("div", {class: "case-actions"}, addAlternative, removeStep));
    item.readStep = () => {
      const options = [...alternatives.children].map(row => row.readStep());
      return options.length > 1 ? {alternatives: options} : options[0];
    };
    steps.append(item);
    for (const step of data.alternatives ?? [data]) addOutcome(step);
    return item;
  }
  for (const step of values.steps) addStep(step);
  return form({label: "Prepare and save scenario", pending: "Materializing scenario…", async run() {
    const data = Object.fromEntries([...fields].map(([key, [, control]]) => [key, key === "name" ? control.value : Number(control.value)]));
    data.steps = [...steps.children].map(item => item.readStep());
    await save(data, seedField.hidden ? "" : seed.value, true).catch(error => {
      const matchingField = [...fields].find(([key]) => error.message.includes(key));
      if (/scenario name/i.test(error.message)) fieldProblem(fields.get("name")[1], error.message);
      else if (matchingField) fieldProblem(matchingField[1][1], error.message);
      else if (!seedField.hidden && /seed/i.test(error.message)) fieldProblem(seed, error.message);
      else throw error;
    });
  }}, node("div", {class: "scenario-fields"}, [...fields.values()].map(([container]) => container)), steps,
    button("Add step", () => addStep({outcome: 503, delay_ms: 0})?.querySelector("input").focus()), seedField);
}

function resilienceResult(artifact) {
  const data = JSON.parse(artifact.text);
  const [formatField, format] = field("Resilience export format", "select", {}, [
    option("json", "JSON", "json"), ...(artifact.plain ? [option("text", "Text", "json")] : [])
  ]);
  const evidence = data.cases ? [
    hint(`${caption(data.cases[0]?.source)} · final status ${data.final_status ?? "unavailable"} · ${data.dependency_attempts ?? data.events?.length ?? 0} attempts · ${data.client_elapsed_ms ?? data.simulated_elapsed_ms ?? 0} ms`),
    data.cases.flatMap(entry => entry.assertions.map(assertion => assertionRow(assertion, entry.source))),
    data.events?.length ? node("details", {}, node("summary", {}, "Attempt timeline"),
      node("ol", {}, data.events.map(event => node("li", {}, `Attempt ${event.attempt} · ${event.outcome} · ${event.elapsed_ms} ms`)))) : null
  ] : [
    node("p", {}, "Linked scan and proxy evidence for ", pathLabel(data.operation), " · ", data.scan_state),
    hint(`${data.findings.length} scan findings · ${data.resilience_assertions.length} resilience assertions`),
    node("details", {}, node("summary", {}, "Correlation identifiers and checks"), node("pre", {}, JSON.stringify(data, null, 2)))
  ];
  return node("section", {class: "panel"}, heading("Resilience evidence", "h3"), evidence,
    node("details", {}, node("summary", {}, "Export resilience evidence"), formatField,
      button("Download resilience evidence", () => download(format.value === "text" ? artifact.plain : artifact))));
}

function simulationActions(call, context, selected, showResult) {
  const [clientField, client] = field("Simulation client", "select", {}, [
    option("retry", "Retry", context.client), option("single", "Single attempt", context.client)
  ]);
  client.addEventListener("change", () => { context.client = client.value; });
  const next = hint("");
  const replay = form({label: "Simulate scenario", pending: "Running simulated client…", async run() {
    showResult(await call("simulate", {scenario: selected().text, client: client.value, include_text: true}));
  }}, clientField, next);
  function update() {
    const item = selected();
    const forward = item?.steps.some(step => step.outcome === "forward");
    replay.querySelector("[type=submit]").disabled = !item || forward;
    next.textContent = !item ? "Choose and save a concrete scenario to simulate." :
      forward ? "This sequence forwards to an upstream. Choose Measure a real client." : "";
  }
  return {content: node("section", {class: "panel"}, heading("Replay the sequence", "h3"), replay), update};
}

function measurementActions(call, context, project, runs, selected, showResult) {
  const [upstreamField, upstream] = field("Upstream loopback origin", "input", {type: "url", value: context.upstream ?? project.origin, required: true});
  const [portField, port] = field("Proxy port (0 chooses a free port)", "input", {type: "number", min: 0, max: 65535, value: context.port ?? 0, required: true});
  const [authField, authorized] = checkbox("I authorize GET /dependency on this loopback upstream", {required: true});
  upstream.addEventListener("input", () => { context.upstream = upstream.value; authorized.checked = false; });
  port.addEventListener("input", () => { context.port = port.value; authorized.checked = false; });
  const connection = node("div", {class: "proxy-status"});
  const next = hint("");
  let status = null;
  let proxyTimer;
  let reviewedScenario;
  let latestRuns = runs;
  const readyEvent = () => status?.events.find(event => event.event === "ready");
  const clientRun = () => latestRuns.find(run => run.proxy_run && run.proxy_run === readyEvent()?.run_id);
  const inFlight = run => ["running", "cancelling"].includes(run?.state);
  const start = form({label: "Start proxy", pending: "Starting local proxy…", async run() {
    await call("proxy-start", {scenario: selected().text, upstream: upstream.value, port: Number(port.value), authorized: authorized.checked});
    authorized.checked = false;
    context.measurementLinked = false;
    context.clientRun = "";
    context.measurementRun = "";
    context.scanRun = "";
    context.assessment = "";
    showResult(null);
    replace(clientPlan);
    runSelect.value = "";
    scanRun.value = "";
    await refreshProxy();
  }}, upstreamField, node("details", {}, node("summary", {}, "Advanced"), portField), authField);
  const stop = button("Stop proxy", event => work(event.currentTarget, "Stopping proxy…", async () => {
    await call("proxy-stop");
    await refreshProxy();
  }));
  const proxyTools = node("section", {class: "panel"}, heading("Start the measurement proxy", "h3"), next, start, connection, stop);

  const inventory = new Map(project.operations.map(item => [item.key, item]));
  const clients = Object.values(state.cases).filter(item => item.source === "http" &&
    inventory.has(item.operation) && prerequisite(item, inventory.get(item.operation)).ready);
  const defaultClient = clients.some(item => item.name === context.clientCase) ? context.clientCase :
    clients.length === 1 ? clients[0].name : "";
  const [clientField, clientSelect] = field("Client request", "select", {}, [
    option("", "Choose a ready GET case", defaultClient),
    ...clients.map(item => option(item.name, caseLabel(item.name, item.operation), defaultClient))
  ]);
  const clientPlan = node("div", {tabindex: -1});
  const clientProgress = node("p", {role: "status", class: "quiet"});
  const reviewClient = button("Review client request", event => {
    const name = clientSelect.value;
    return preparePlan("scan", clientPlan, event.currentTarget, [name],
      () => clientSelect.value === name && Boolean(status?.running), 0, async run => {
        context.clientRun = run.id;
        replace(clientPlan);
        if (connection.isConnected) await refreshProxy();
      });
  });
  clientSelect.addEventListener("change", () => {
    context.clientCase = clientSelect.value;
    replace(clientPlan);
    update();
  });
  const cancel = button("Cancel measurement", event => work(event.currentTarget, "Cancelling measurement…", async () => {
    const run = clientRun();
    if (inFlight(run)) await api("cancel", {project: project.id, run: run.id});
    await call("proxy-stop");
    await refreshProxy();
  }));
  const clientTools = node("section", {class: "panel"}, heading("Send a client request", "h3"),
    clients.length ? [clientField, reviewClient] : node("p", {},
      node("a", {href: `#${project.id}/0`}, "Prepare a client request in Operations")),
    clientPlan, clientProgress, cancel);

  const [traceField, trace] = fileField("Saved proxy trace", ".jsonl");
  const [observationField, observation] = fileField("Client observation", ".json");
  const [scanField, scan] = fileField("Saved scan evidence", ".json");
  const [assessmentField, assessmentFile] = fileField("Saved proxy assessment", ".json");
  const external = node("details", {class: "details"}, node("summary", {}, "Import existing evidence"),
    observationField, traceField, scanField, assessmentField);
  const measured = runs.filter(run => run.kind === "scan" && run.has_observation);
  const defaultRun = measured.some(run => run.id === context.measurementRun) ? context.measurementRun :
    measured.length === 1 ? measured[0].id : "";
  const [runField, runSelect] = field("Measurement from a run", "select", {}, [
    option("", "Choose a measured run", defaultRun), ...measured.map(run => option(run.id, runLabel(run), defaultRun))
  ]);
  const scans = runs.filter(run => run.kind === "scan" && run.has_evidence);
  const defaultScan = context.scanRun ?? defaultRun;
  const [scanRunField, scanRun] = field("Scan evidence from history", "select", {}, [
    option("", "Choose scan evidence", defaultScan), ...scans.map(run => option(run.id, runLabel(run), defaultScan))
  ]);
  runSelect.addEventListener("change", () => {
    context.measurementRun = runSelect.value;
    context.measurementLinked = false;
    if (!context.scanRun || latestRuns.some(run => run.id === runSelect.value && run.has_evidence)) {
      scanRun.value = runSelect.value;
      context.scanRun = scanRun.value;
    }
    update();
  });
  scanRun.addEventListener("change", () => { context.scanRun = scanRun.value; update(); });
  for (const input of [trace, observation, scan, assessmentFile]) input.addEventListener("change", update);
  async function measurement() {
    if (observation.files[0]) return {observation: await read(observation.files[0])};
    return {run: runSelect.value};
  }
  const availability = hint("");
  const correlateHint = hint("");
  const link = button("Link client measurement", event => work(event.currentTarget, "Linking observation…", async () => {
    await call("proxy-link", await measurement());
    context.measurementLinked = true;
    await refreshProxy();
  }).finally(update));
  const assess = button("Assess client", event => work(event.currentTarget, "Assessing observation…", async () => {
    const artifact = await call("assess", {scenario: selected().text, trace: trace.files[0] ? await read(trace.files[0]) : "",
      ...await measurement(), include_text: true});
    context.assessment = artifact.text;
    showResult(artifact);
    update();
  }));
  const correlate = button("Correlate", event => work(event.currentTarget, "Correlating evidence…", async () => {
    showResult(await call("correlate", {...(scan.files[0] ? {scan: await read(scan.files[0])} : {run: scanRun.value}),
      assessment: assessmentFile.files[0] ? await read(assessmentFile.files[0]) : context.assessment, include_text: true}));
  }));
  const traceDownload = button("Download proxy trace", event => work(event.currentTarget, "Reading trace…", async () => {
    download(await call("proxy-trace"));
  }));

  function offerRuns() {
    const run = clientRun();
    const observations = latestRuns.filter(item => item.kind === "scan" && item.has_observation);
    const evidence = latestRuns.filter(item => item.kind === "scan" && item.has_evidence);
    const chosen = context.measurementRun || (run?.has_observation ? run.id : "") ||
      (!status?.running && observations.length === 1 ? observations[0].id : "");
    const chosenScan = context.scanRun || (evidence.some(item => item.id === chosen) ? chosen : "");
    replace(runSelect, option("", "Choose a measured run", chosen), ...observations.map(item => option(item.id, runLabel(item), chosen)));
    replace(scanRun, option("", "Choose scan evidence", chosenScan), ...evidence.map(item => option(item.id, runLabel(item), chosenScan)));
  }

  function update() {
    const scenario = selected();
    if (reviewedScenario !== scenario?.text) {
      reviewedScenario = scenario?.text;
      authorized.checked = false;
    }
    const ready = readyEvent();
    const running = status?.running;
    const run = clientRun();
    const measuring = inFlight(run);
    const haveMeasurement = Boolean(runSelect.value || observation.files[0]);
    stop.hidden = !running;
    start.hidden = Boolean(running);
    start.querySelector("[type=submit]").disabled = !selected() || status == null;
    next.textContent = !selected() && !ready ? "Choose a scenario before starting a proxy." : "";
    clientTools.hidden = !ready;
    clientField.hidden = !running || measuring || Boolean(run?.has_observation);
    reviewClient.hidden = clientField.hidden;
    reviewClient.disabled = !clientSelect.value || measuring;
    clientPlan.hidden = !running || measuring;
    cancel.hidden = !measuring;
    clientProgress.textContent = measuring ? "Client request in progress. You can return to this screen." :
      run?.has_observation ? "Client measurement is ready to link." :
      run ? "The client request ended without a measurement. Review the run or start a new proxy." : "";
    link.disabled = !haveMeasurement || !running || !ready || context.measurementLinked;
    assess.disabled = !selected() || !haveMeasurement || !(trace.files[0] || (ready && !running));
    traceDownload.hidden = !ready;
    correlate.disabled = !(context.assessment || assessmentFile.files[0]) || !(scanRun.value || scan.files[0]);
    availability.textContent = !haveMeasurement ? "Send a client request above or import a saved observation." :
      running ? (context.measurementLinked ? "Waiting for the proxy to finish." : "Link the measurement to finish the proxy trace.") :
      assess.disabled ? "Choose the matching scenario and a saved proxy trace." :
      context.assessment ? "Review the assessment or correlate it with the client run." : "Assess the recorded measurement.";
    correlateHint.textContent = correlate.disabled ? "Select scan evidence and complete or import a proxy assessment." : "";
  }
  async function refreshProxy() {
    clearTimeout(proxyTimer);
    const latest = await call("proxy-status");
    if (!connection.isConnected) return;
    const changed = JSON.stringify(status) !== JSON.stringify(latest);
    status = latest;
    context.measurementLinked = Boolean(status.linked);
    const ready = readyEvent();
    const observed = clientRun();
    if (inFlight(observed) || (context.clientRun && !latestRuns.some(item => item.id === context.clientRun))) {
      latestRuns = await api("history", {project: project.id});
      if (!connection.isConnected) return;
      offerRuns();
    } else if (changed) offerRuns();
    const finished = status.events.find(event => event.event === "finished");
    const attempts = status.events.filter(event => event.event === "step");
    if (changed) replace(connection, node("p", {class: "proxy-label", role: "status"}, status.running ? (ready ? "Proxy running" : "Waiting for proxy") :
      finished ? `Proxy stopped · ${caption(finished.reason)}` : "Proxy stopped"),
      ready && status.running ? node("p", {}, code(ready.origin + "/dependency"), node("span", {class: "quiet"}, " · ", code(ready.case))) : null,
      ready ? hint(`Authorized upstream · GET ${status.upstream}/dependency`) : null,
      ready && status.running ? hint("Set the client’s dependency URL to the proxy address above, then review the client request.") : null,
      attempts.length ? node("ol", {}, attempts.map(event => node("li", {}, `${event.status ?? event.outcome} · ${event.elapsed_ms} ms`))) : null);
    update();
    if (status.running || inFlight(clientRun())) proxyTimer = setTimeout(checkProxy, 550);
  }
  function checkProxy() {
    if (connection.isConnected) refreshProxy().catch(error => {
      status = {running: false, events: []};
      replace(connection, hint(error.message));
      update();
    });
  }
  setTimeout(checkProxy, 0);
  return {content: [proxyTools, clientTools,
    node("section", {class: "panel"}, heading("Evaluate client evidence", "h3"), runField, availability,
      node("div", {class: "case-actions"}, link, assess, traceDownload), external),
    node("section", {class: "panel"}, heading("Correlate with a scan", "h3"), scanRunField, correlateHint, correlate)], update};
}

window.addEventListener("hashchange", () => work(null, "Opening EndNext…", () => loadPage(true)));
work(null, "Opening EndNext…", () => loadPage());
