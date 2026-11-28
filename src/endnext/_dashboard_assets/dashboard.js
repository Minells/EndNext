(() => {
  "use strict";

  const pageSize = 100;
  const main = document.querySelector("[data-initial-view]");
  const views = new Map();
  const viewLinks = [...main.querySelectorAll("[data-view-link]")];
  let active;

  function select(view, detail) {
    view.selected?.removeAttribute("data-selected");
    view.trigger?.removeAttribute("aria-current");
    view.selected = detail;
    view.trigger = view.links.get(detail.id);
    detail.setAttribute("data-selected", "");
    view.trigger.setAttribute("aria-current", "true");
  }

  for (const element of main.querySelectorAll("[data-view]")) {
    const view = {
      element,
      frame: element.querySelector(".table-frame"),
      links: new Map(),
    };
    views.set(element.id, view);

    const form = element.querySelector(".filters");
    if (!form) continue;
    const rows = [...element.querySelectorAll("tbody tr")].map(row => {
      const link = row.querySelector("[data-detail-link]");
      view.links.set(link.hash.slice(1), link);
      return { row, search: row.dataset.search.toLowerCase() };
    });
    select(view, element.querySelector("[data-default]"));

    const search = form.querySelector("input");
    const [status, source] = form.querySelectorAll("select");
    const tally = element.querySelector("[data-tally]");
    const empty = element.querySelector("[data-no-match]");
    const controls = element.querySelector("[data-page-controls]");
    const [previous, next] = controls.querySelectorAll("button");
    const noun = element.id === "results" ? "assertions" : "changes";

    let matched = rows;
    let visible = new Set(rows);
    let page = 0;

    function showPage(resetScroll) {
      const start = page * pageSize;
      const shown = new Set(matched.slice(start, start + pageSize));
      for (const entry of visible) {
        if (!shown.has(entry)) entry.row.hidden = true;
      }
      for (const entry of shown) {
        if (!visible.has(entry)) entry.row.hidden = false;
      }
      visible = shown;

      const pages = Math.ceil(matched.length / pageSize);
      const range = pages > 1 ? ` · Rows ${start + 1}–${start + shown.size}` : "";
      tally.textContent = `${matched.length} of ${rows.length} ${noun}${range}`;
      empty.hidden = matched.length > 0;
      controls.hidden = pages <= 1;
      previous.disabled = page === 0;
      next.disabled = page + 1 >= pages;
      if (resetScroll) view.frame.scrollTop = 0;
    }

    function filter() {
      const terms = search.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
      matched = rows.filter(({ row, search: text }) =>
        (!status.value || row.dataset.status === status.value) &&
        (!source.value || row.dataset.source === source.value) &&
        terms.every(term => text.includes(term))
      );
      page = 0;
      showPage(true);
    }

    view.revealRow = link => {
      const row = link.closest("tr");
      if (!row.hidden) return;
      const index = matched.findIndex(entry => entry.row === row);
      if (index >= 0) {
        page = Math.floor(index / pageSize);
        showPage(false);
      }
    };
    search.addEventListener("input", filter);
    status.addEventListener("change", filter);
    source.addEventListener("change", filter);
    form.addEventListener("submit", event => event.preventDefault());
    form.addEventListener("reset", () => requestAnimationFrame(() => {
      filter();
      search.focus();
    }));
    controls.addEventListener("click", event => {
      const button = event.target.closest("[data-page-step]");
      if (!button) return;
      page += Number(button.dataset.pageStep);
      showPage(true);
      if (button.disabled) (button === previous ? next : previous).focus();
    });
    showPage(false);
  }

  function applyLocation(moveFocus) {
    const target = document.getElementById(location.hash.slice(1));
    const viewId = target?.closest("[data-view]")?.id ?? main.dataset.initialView;
    const view = views.get(viewId);
    const returning = active === view && view.element.hasAttribute("data-detail-open");
    const detail = target?.matches(".detail") ? target : null;

    for (const [id, candidate] of views) candidate.element.hidden = id !== viewId;
    for (const link of viewLinks) {
      if (link.hash === `#${viewId}`) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
    active = view;
    view.element.toggleAttribute("data-detail-open", Boolean(detail));

    if (detail) {
      select(view, detail);
      view.revealRow(view.trigger);
      if (moveFocus) {
        const heading = detail.querySelector("h3");
        heading.focus({ preventScroll: true });
        heading.scrollIntoView({ block: "nearest" });
      }
    } else if (moveFocus && returning && view.trigger && !view.trigger.closest("tr").hidden) {
      view.trigger.focus({ preventScroll: true });
      if (view.returnPosition) {
        view.frame.scrollTop = view.returnPosition.table;
        window.scrollTo(0, view.returnPosition.page);
      } else {
        view.trigger.scrollIntoView({ block: "nearest" });
      }
    } else if (moveFocus) {
      const heading = view.element.querySelector("h2");
      heading.focus({ preventScroll: true });
      heading.scrollIntoView({ block: "nearest" });
    }
  }

  main.addEventListener("click", event => {
    if (event.defaultPrevented || event.button !== 0 ||
        event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest("[data-view-link], [data-detail-link], [data-back]");
    if (!link) return;
    event.preventDefault();

    if (link.hasAttribute("data-back") && history.state?.endnextDetail) {
      history.back();
      return;
    }

    if (link.hasAttribute("data-detail-link")) {
      active.returnPosition = { page: window.scrollY, table: active.frame.scrollTop };
      const method = history.state?.endnextDetail ? "replaceState" : "pushState";
      history[method]({ endnextDetail: true }, "", link.hash);
    } else {
      const fragment = link.hasAttribute("data-back") ? `#${active.element.id}` : link.hash;
      if (location.hash !== fragment) history.pushState(null, "", fragment);
    }
    applyLocation(true);
  });

  const breakdown = main.querySelector(".comparison-breakdown");
  if (breakdown) {
    const wide = matchMedia("(min-width: 40rem)");
    const followWidth = () => { breakdown.open = wide.matches; };
    followWidth();
    wide.addEventListener("change", followWidth);
  }

  history.scrollRestoration = "manual";
  window.addEventListener("popstate", () => applyLocation(true));
  for (const element of main.querySelectorAll("[data-enhance]")) element.hidden = false;
  document.documentElement.classList.add("enhanced");
  applyLocation(Boolean(location.hash));
})();
