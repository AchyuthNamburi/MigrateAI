"use strict";

const endpoint = "/api/v1/repository-migrations";
const operationsEndpoint = "/api/v1/migration-operations";
const $ = (selector) => document.querySelector(selector);
const views = ["new", "job", "history", "support", "operation"];
const labels = { new: "New migration", job: "Review migration", history: "History", support: "Migration paths", operation: "Migration operation" };
const states = { review: "Ready for review", exported: "ZIP ready", unsupported: "Needs manual review" };
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
let navigation = 0;
let capabilities;
const defaultPath = "pydantic-v1-to-v2";
const reviewLabels = {
  install_dependencies: "Reinstall dependencies for the target versions",
  run_regression_tests: "Run the project's regression tests",
  review_serialization: "Compare validation and serialized responses",
  review_rendering: "Check the entry point and rendering behavior",
  review_unhandled_patterns: "Review migration patterns left unchanged",
};

function element(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined) item.textContent = text;
  return item;
}

async function request(path = "", method = "GET", body, base = endpoint) {
  let response;
  try {
    response = await fetch(base + path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      cache: "no-store",
    });
  } catch {
    throw new Error("The local migration service is unavailable. Refresh and try again.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const validation = Array.isArray(data.detail) && data.detail[0]?.msg;
    throw new Error(data.message || validation || "The migration request could not be completed.");
  }
  return data;
}

function feedback(target, text = "", variant = "") {
  target.className = `feedback ${variant}`;
  target.textContent = text;
  target.hidden = text.length === 0;
}

function countLabel(count, singular, plural = `${singular}s`) {
  return `${count} ${count === 1 ? singular : plural}`;
}

function jobRow(job) {
  const link = element("a", "job-row");
  link.href = `#job/${job.id}`;
  const detail = element("div");
  detail.append(
    element("strong", "", job.repository),
    element("small", "", `${job.ref} · ${job.file_count} files · ${new Date(job.created_at).toLocaleDateString()}`),
  );
  link.append(detail, element("span", `status-pill ${job.state}`, states[job.state] || "Saved"));
  return link;
}

async function renderHistory(target, limit, sequence) {
  target.replaceChildren(element("div", "empty-list", "Loading migrations…"));
  try {
    const { jobs } = await request();
    if (sequence !== navigation) return;
    target.replaceChildren(...jobs.slice(0, limit).map(jobRow));
    if (jobs.length === 0) target.append(element("div", "empty-list", "Your imported repositories will appear here."));
  } catch (error) {
    if (sequence === navigation) target.replaceChildren(element("div", "feedback error", error.message));
  }
}

async function renderOperations(sequence) {
  const list = $("#operation-list");
  $("#history-operations").hidden = true;
  try {
    const operations = await request("", "GET", undefined, operationsEndpoint);
    if (sequence !== navigation || operations.length === 0) return;
    const names = { import: "GitHub import", example: "Bundled example", export: "ZIP export" };
    const states = { queued: "Queued", running: "Running", failed: "Failed", cancelled: "Cancelled" };
    list.replaceChildren(...operations.map((operation) => {
      const link = element("a", "job-row");
      link.href = `#operation/${operation.id}`;
      const text = element("div");
      text.append(element("strong", "", names[operation.kind]), element("small", "", new Date(operation.updated_at).toLocaleString()));
      link.append(text, element("span", "status-pill", states[operation.state]));
      return link;
    }));
    $("#history-operations").hidden = false;
  } catch {
    // The saved migration list remains accessible if the operation list is unavailable.
  }
}

function renderDiffPanel(panel, changes) {
  panel.replaceChildren();
  if (!changes.length) {
    panel.append(element("p", "empty-list", "No automatic changes are available for this snapshot."));
    return;
  }
  const list = element("div", "diff-files");
  const preview = element("pre", "diff");
  const hint = element("p", "diff-hint");
  preview.tabIndex = 0;
  preview.setAttribute("role", "region");
  const buttons = [];
  function select(change, selected) {
    for (const button of buttons) button.setAttribute("aria-pressed", String(button === selected));
    const code = element("code");
    for (const line of change.diff.split("\n")) {
      const type = line.startsWith("+") ? "addition" : line.startsWith("-") ? "deletion" : line.startsWith("@@") ? "context" : "";
      code.append(element("span", type, line || " "));
    }
    preview.replaceChildren(code);
    preview.setAttribute("aria-label", `Changes to ${change.path}`);
    preview.scrollTop = 0;
    preview.scrollLeft = 0;
    hint.textContent = `+${countLabel(change.additions, "addition")} · −${countLabel(change.deletions, "deletion")}${change.truncated ? " · Preview shortened" : ""}`;
  }
  for (const change of changes) {
    const button = element("button", "", change.path);
    button.type = "button";
    button.addEventListener("click", () => select(change, button));
    buttons.push(button);
    list.append(button);
  }
  panel.append(list, preview, hint);
  select(changes[0], buttons[0]);
}

function renderAgentStages(job) {
  const section = $("#agent-activity");
  section.hidden = !job.engine;
  if (section.hidden) return;
  const labels = {
    discovery: "Framework detection",
    migration: "Rule-based analysis",
    review: "Plan summary",
    approval: "User approval",
    verified: "Approved diff and ZIP checks",
  };
  const stages = job.state === "exported" ? [...job.agent_stages, "approval", "verified"] : job.agent_stages;
  $("#agent-stages").replaceChildren(...stages.map((stage) => element("li", "", labels[stage] || stage)));
  const detail = $("#agent-workflow-detail");
  detail.textContent = job.migration_title || "Repository capability review";
  if (job.evidence_url) {
    const evidence = element("a", "text-link", " Migration guide ↗");
    evidence.href = job.evidence_url;
    evidence.target = "_blank";
    evidence.rel = "noopener";
    detail.append(evidence);
  }
  const review = $("#agent-review");
  review.replaceChildren();
  const advisory = job.review;
  if (advisory?.status === "completed") {
    const list = element("ul");
    for (const check of advisory.checks) list.append(element("li", "", reviewLabels[check]));
    review.append(element("p", "agent-review", `AI review checklist · ${advisory.model}`), list);
  } else {
    const status = {
      not_requested: "AI review was off for this job.",
      skipped: "AI review was skipped for this job.",
      disabled: "AI review is disabled for this deployment.",
      unavailable: "The AI reviewer was unavailable for this job.",
    };
    const message = capabilities?.public_preview
      ? "AI review is off in the public preview. The selected framework rules produced this draft."
      : status[advisory?.status] || "AI review status unavailable.";
    review.append(element("p", "agent-review", message));
  }
}

function renderJob(job) {
  $("#job-title").textContent = job.repository;
  $("#job-ref").textContent = `${job.ref} · ${job.commit.slice(0, 12)}`;
  $("#job-ref").title = job.commit;
  $("#job-kicker").textContent = job.state === "exported" ? "Migration export" : "Migration review";
  const state = $("#job-state");
  state.textContent = states[job.state];
  state.className = `status-pill ${job.state}`;
  const metrics = [
    [job.file_count, "Files imported"],
    [job.edits, "Code rewrites"],
    [job.changes.length, "Files changed"],
  ];
  $("#job-metrics").replaceChildren(...metrics.map(([value, description]) => {
    const metric = element("div", "metric");
    metric.append(element("strong", "", String(value)), element("span", "", description));
    return metric;
  }));
  const scope = job.edits === 0 && job.changes.length ? "Dependency changes only" : countLabel(job.edits, "code rewrite");
  $("#changes-summary").textContent = job.reason || [scope, ...job.detected].join(" · ");
  renderDiffPanel($("#changes-panel"), job.changes);
  $("#job-notices").replaceChildren(...job.notices.map((notice) => element("li", "", notice)));
  feedback($("#export-feedback"));
  const actions = $("#export-actions");
  actions.replaceChildren();
  if (job.state === "exported") {
    $("#export-summary").textContent = "The ZIP includes the approved edits and the rest of the imported snapshot.";
    const download = element("a", "button primary", "Download ZIP ↓");
    download.href = `${endpoint}/${job.id}/archive`;
    download.download = "";
    actions.append(download);
  } else if (job.state === "review") {
    $("#export-summary").textContent = "Approve these changes to prepare the full source ZIP.";
    const approve = element("button", "button primary", "Approve and prepare ZIP →");
    approve.type = "button";
    approve.addEventListener("click", () => approveJob(job, approve));
    actions.append(approve);
  } else {
    $("#export-summary").textContent = "This snapshot needs manual changes before it can be exported here.";
  }
  renderAgentStages(job);
  $("#job-content").hidden = false;
}

async function approveJob(job, button) {
  const sequence = navigation;
  button.disabled = true;
  const status = $("#export-feedback");
  feedback(status, "Preparing the complete source ZIP…", "busy");
  try {
    if (capabilities?.background_operations) {
      const operation = await request("", "POST", { kind: "export", job_id: job.id, plan_digest: job.plan_digest }, operationsEndpoint);
      if (navigation === sequence) location.hash = `operation/${operation.id}`;
      return;
    }
    const exported = await request(`/${job.id}/approve`, "POST", { plan_digest: job.plan_digest });
    if (navigation === sequence) {
      renderJob(exported);
      $("#export-actions a")?.focus();
    }
  } catch (error) {
    if (sequence === navigation) feedback(status, error.message, "error");
  } finally {
    button.disabled = false;
  }
}

async function watchOperation(id, sequence) {
  const status = $("#operation-feedback");
  const cancel = $("#cancel-operation");
  cancel.hidden = true;
  feedback(status, "Reading the operation…", "busy");
  try {
    if (!uuid.test(id || "")) throw new Error("This operation link is invalid.");
    while (sequence === navigation) {
      const operation = await request(`/${id}`, "GET", undefined, operationsEndpoint);
      if (sequence !== navigation) return;
      $("#operation-title").textContent = operation.kind === "export" ? "Preparing your ZIP" : "Analyzing your repository";
      $("#operation-subtitle").textContent = operation.kind === "export" ? "The approved plan is being packaged." : "The worker checks the snapshot and prepares a reviewable draft.";
      cancel.hidden = !["queued", "running"].includes(operation.state);
      cancel.onclick = async () => {
        cancel.disabled = true;
        try {
          await request(`/${id}/cancel`, "POST", {}, operationsEndpoint);
        } catch (error) {
          if (sequence === navigation) feedback(status, error.message, "error");
        } finally { cancel.disabled = false; }
      };
      if (operation.state === "succeeded") {
        location.replace(`#job/${operation.job_id}`);
        return;
      }
      if (operation.state === "failed" || operation.state === "cancelled") {
        feedback(status, operation.error_message || "The operation was cancelled.", operation.state === "failed" ? "error" : "");
        return;
      }
      const retry = operation.error_message ? ` Retrying after ${new Date(operation.next_attempt_at).toLocaleTimeString()}.` : "";
      feedback(status, operation.state === "running" ? "A worker is processing this operation…" : `${operation.error_message || "Waiting for a worker."}${retry}`, "busy");
      await new Promise((resolve) => setTimeout(resolve, 900));
    }
  } catch (error) {
    if (sequence === navigation) {
      feedback(status, error.message, "error");
      cancel.hidden = true;
    }
  }
}

async function route(initial = false) {
  const sequence = ++navigation;
  const [segment, id] = location.hash.slice(1).split("/");
  const view = views.includes(segment) ? segment : "new";
  for (const name of views) $(`#view-${name}`).hidden = name !== view;
  for (const link of document.querySelectorAll("[data-route]")) {
    if (link.dataset.route === view || (view === "job" && link.dataset.route === "new")) {
      link.setAttribute("aria-current", "page");
    } else link.removeAttribute("aria-current");
  }
  $("#breadcrumb").textContent = labels[view];
  document.title = `${labels[view]} · Migrate AI`;
  if (!initial) window.scrollTo(0, 0);
  if (view === "new" || view === "history") {
    if (view === "history" && capabilities?.background_operations) renderOperations(sequence);
    await renderHistory(view === "new" ? $("#recent-list") : $("#history-list"), view === "new" ? 3 : 8, sequence);
  } else if (view === "support") {
    renderCapabilities();
  } else if (view === "operation") {
    await watchOperation(id, sequence);
  } else if (view === "job") {
    $("#job-title").textContent = "Loading migration…";
    $("#job-state").textContent = "";
    $("#job-ref").textContent = "";
    $("#job-content").hidden = true;
    feedback($("#job-error"));
    try {
      if (!uuid.test(id || "")) throw new Error("This migration link is invalid.");
      const job = await request(`/${id}`);
      if (navigation === sequence) {
        renderJob(job);
        if (!initial) $("#job-title").focus({ preventScroll: true });
      }
    } catch (error) {
      if (navigation === sequence) {
        $("#job-title").textContent = "Migration unavailable";
        feedback($("#job-error"), error.message, "error");
      }
    }
  }
}

async function startMigration(useExample) {
  const sequence = navigation;
  const buttons = [$("#analyze-button"), $("#example-button")];
  const status = $("#import-feedback");
  for (const button of buttons) button.disabled = true;
  feedback(status, useExample ? "Analyzing the bundled example…" : "Importing the GitHub snapshot and analyzing its files…", "busy");
  try {
    const selected = $("#migration-path").value;
    const aiReview = $("#review-request").checked;
    if (capabilities?.background_operations) {
      const body = useExample ? { kind: "example", migration_id: selected === "auto" ? defaultPath : selected, ai_review: aiReview } : {
        kind: "import", migration_id: selected, ai_review: aiReview,
        repository_url: $("#repository-url").value.trim(), ref: $("#repository-ref").value.trim() || null,
      };
      const operation = await request("", "POST", body, operationsEndpoint);
      feedback(status);
      if (sequence === navigation) location.hash = `operation/${operation.id}`;
      return;
    }
    const options = capabilities ? { migration_id: selected, ai_review: aiReview } : {};
    const exampleQuery = new URLSearchParams({ migration_id: selected === "auto" ? defaultPath : selected, ai_review: String(aiReview) });
    const job = useExample ? await request(capabilities ? `/example?${exampleQuery}` : "/example", "POST") : await request("", "POST", {
      repository_url: $("#repository-url").value.trim(), ref: $("#repository-ref").value.trim() || null,
      ...options,
    });
    feedback(status);
    if (sequence === navigation) location.hash = `job/${job.id}`;
  } catch (error) {
    feedback(status, error.message, "error");
  } finally {
    for (const button of buttons) button.disabled = false;
  }
}

function updateScope() {
  const selected = $("#migration-path").value;
  const path = capabilities?.paths.find((item) => item.id === selected);
  $("#scope-path-title").textContent = path?.title || "Pydantic, React, and Django";
  $("#scope-path-detail").textContent = path?.ecosystem || "Choose a path or detect from the repository";
}

function renderCapabilities() {
  const list = $("#capability-list");
  list.replaceChildren();
  if (!capabilities) {
    list.append(element("p", "empty-list", "Migration paths could not be loaded. Check the local service."));
    return;
  }
  for (const path of capabilities.paths) {
    const tile = element("article", "card capability-tile");
    const available = path.status === "static_preview";
    tile.append(
      element("span", `status-pill ${available ? "exported" : ""}`, available ? "Static preview" : "Planned"),
      element("h2", "", path.title), element("small", "", path.ecosystem), element("p", "", path.description),
    );
    if (available) {
      const link = element("a", "text-link", "Start migration →");
      link.href = "#new";
      link.addEventListener("click", () => { $("#migration-path").value = path.id; updateScope(); });
      tile.append(link);
    }
    list.append(tile);
  }
}

async function loadCapabilities() {
  try {
    const response = await fetch("/api/v1/capabilities", { cache: "no-store" });
    if (!response.ok) return;
    capabilities = await response.json();
    const select = $("#migration-path");
    const selected = select.value;
    select.replaceChildren(new Option("Auto-detect from repository", "auto"));
    for (const path of capabilities.paths.filter((item) => item.status === "static_preview")) {
      select.add(new Option(path.title, path.id));
    }
    if (Array.from(select.options).some((option) => option.value === selected)) select.value = selected;
    $("#cloud-review-settings").hidden = !capabilities.cloud_review_configured;
    if (capabilities.public_preview) {
      $("#workspace-mode").textContent = "Free public preview";
      $("#api-docs").hidden = true;
      $("#preview-retention").hidden = false;
      $("#scope-input").textContent = "Public GitHub · ZIP up to 6 MiB";
    }
    if (capabilities.private_import_configured) {
      $("#hero-description").textContent = "Import a GitHub repository, review the proposed changes, and download the updated source.";
      $("#import-description").textContent = "Use a public repository or a private repository approved for this GitHub App installation.";
      $("#scope-input").textContent = "GitHub + approved private";
    }
    updateScope();
    if (location.hash === "#support") renderCapabilities();
    if (location.hash === "#history" && capabilities.background_operations) renderOperations(navigation);
  } catch {
    // The import form reports connection failures when it submits.
  }
}

$("#import-form").addEventListener("submit", (event) => {
  event.preventDefault();
  startMigration(false);
});
$("#example-button").addEventListener("click", () => startMigration(true));
$("#migration-path").addEventListener("change", updateScope);
window.addEventListener("hashchange", () => route());
loadCapabilities();
route(true);
