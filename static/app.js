const pipelineSelect = document.getElementById("pipeline");
const pipelineLink = document.getElementById("pipeline-link");
const runSelect = document.getElementById("run");
const runBuildOption = document.getElementById("run-build-option");
const buildField = document.getElementById("build-field");
const buildInput = document.getElementById("build");
const userInput = document.getElementById("user");
const tokenInput = document.getElementById("token");
const insecureInput = document.getElementById("insecure");
const fetchOneButton = document.getElementById("fetch-one");
const fetchAllButton = document.getElementById("fetch-all");
const statusEl = document.getElementById("status");
const resultsEl = document.getElementById("results");
const jenkinsBaseEl = document.getElementById("jenkins-base");

let pipelineCatalog = [];
let lastReportData = null;

const pipelineSearch = document.getElementById("pipeline-search");
const pipelineCount = document.getElementById("pipeline-count");
const selectAllButton = document.getElementById("select-all");
const clearAllButton = document.getElementById("clear-all");

function pipelineBoxes() {
  return Array.from(pipelineSelect.querySelectorAll("input[type=checkbox]"));
}

function selectedPipelines() {
  return pipelineBoxes().filter((box) => box.checked).map((box) => box.value);
}

function updateCount() {
  const n = selectedPipelines().length;
  pipelineCount.textContent = `${n} selected`;
}

function applyPipelineFilter() {
  const text = pipelineSearch.value.trim().toLowerCase();
  pipelineSelect.querySelectorAll(".pick").forEach((row) => {
    row.hidden = Boolean(text) && !row.dataset.text.includes(text);
  });
}

function onSelectionChange() {
  updateCount();
  updatePipelineLink();
  syncRunOptions();
}

function syncRunOptions() {
  const multi = selectedPipelines().length > 1;
  runBuildOption.disabled = multi;
  runBuildOption.hidden = multi;
  if (multi && runSelect.value === "build") {
    runSelect.value = "completed";
  }
  buildField.hidden = runSelect.value !== "build" || multi;
}

function setStatus(message, isError = false) {
  statusEl.textContent = message || "";
  statusEl.classList.toggle("error", Boolean(isError));
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function badgeClass(status) {
  return String(status || "UNKNOWN").toUpperCase().replaceAll(" ", "-");
}

function formatSeconds(value) {
  if (value === null || value === undefined || value === "") return "-";
  const number = Number(value);
  if (Number.isNaN(number)) return String(value);
  return `${number}s`;
}

function updatePipelineLink() {
  const selectedNames = selectedPipelines();
  if (selectedNames.length === 1) {
    const selected = pipelineCatalog.find((item) => item.name === selectedNames[0]);
    if (selected?.url) {
      pipelineLink.hidden = false;
      pipelineLink.href = selected.url;
      pipelineLink.textContent = "Open selected pipeline in Jenkins";
      return;
    }
  }
  pipelineLink.href = "#";
  pipelineLink.hidden = true;
}

async function loadPipelines() {
  const response = await fetch("/api/pipelines");
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Could not load pipelines.");
  if (data.jenkinsBase) jenkinsBaseEl.textContent = data.jenkinsBase;
  pipelineCatalog = data.pipelines || [];
  pipelineSelect.innerHTML = "";
  for (const item of pipelineCatalog) {
    const row = document.createElement("label");
    row.className = "pick";
    row.dataset.text = `${item.label} ${item.name}`.toLowerCase();
    const box = document.createElement("input");
    box.type = "checkbox";
    box.value = item.name;
    const text = document.createElement("span");
    text.textContent = item.label;
    row.append(box, text);
    pipelineSelect.appendChild(row);
  }
  const first = pipelineBoxes()[0];
  if (first) first.checked = true;
  onSelectionChange();
  if (!pipelineCatalog.length) {
    setStatus("No pipelines found in pipelines.txt.", true);
  }
}

function payload(all) {
  const pipelines = all
    ? pipelineCatalog.map((item) => item.name)
    : selectedPipelines();
  return {
    pipelines,
    pipeline: pipelines[0] || "",
    all: Boolean(all),
    run: runSelect.value,
    build: buildInput.value,
    user: userInput.value,
    token: tokenInput.value,
    insecure: insecureInput.checked,
  };
}

function selectAllPipelines() {
  pipelineBoxes().forEach((box) => {
    box.checked = true;
  });
  onSelectionChange();
}

function renderStages(stages) {
  if (!stages?.length) return `<p class="muted">No stage details.</p>`;
  return `<ul class="stage-list">${stages
    .map((stage) => {
      const error = stage.error
        ? `<span class="muted">${escapeHtml(stage.error)}</span>`
        : "";
      return `<li>
        <span class="name">${escapeHtml(stage.name || "stage")}</span>
        <span class="badge ${badgeClass(stage.status)}">${escapeHtml(stage.status || "-")}</span>
        <span class="muted">${escapeHtml(stage.durationMillis != null ? `${Math.round(stage.durationMillis / 1000)}s` : "-")}</span>
        ${error}
      </li>`;
    })
    .join("")}</ul>`;
}

function renderParams(parameters) {
  if (!parameters?.length) return `<p class="muted">No parameters.</p>`;
  return `<ul class="param-list">${parameters
    .map((item) => {
      const name = String(item.name || "");
      const value = item.value;
      let valueHtml = escapeHtml(value);
      if (name === "CONFIG_FILE_ID" && value) {
        const showUrl = `${jenkinsBaseEl.textContent.replace(/\/$/, "")}/configfiles/show?id=${encodeURIComponent(value)}`;
        valueHtml = `<a href="${escapeHtml(showUrl)}" target="_blank" rel="noreferrer">${escapeHtml(value)}</a>`;
      }
      return `<li>
        <span class="name">${escapeHtml(name)}</span>
        <span>${valueHtml}</span>
      </li>`;
    })
    .join("")}</ul>`;
}

function renderConfigFile(configFile) {
  if (!configFile) {
    return `<p class="muted">No CONFIG_FILE_ID on this run.</p>`;
  }
  const links = [];
  if (configFile.url) {
    links.push(`<a href="${escapeHtml(configFile.url)}" target="_blank" rel="noreferrer">Open in Jenkins</a>`);
  }
  if (configFile.editUrl) {
    links.push(`<a href="${escapeHtml(configFile.editUrl)}" target="_blank" rel="noreferrer">Edit in Jenkins</a>`);
  }
  const meta = [
    configFile.id ? `ID ${escapeHtml(configFile.id)}` : "",
    configFile.name ? escapeHtml(configFile.name) : "",
  ]
    .filter(Boolean)
    .join(" · ");

  if (configFile.error && !configFile.content) {
    return `<p class="muted">${meta}</p>
      <p class="error">${escapeHtml(configFile.error)}</p>
      <p>${links.join(" · ")}</p>`;
  }

  return `<p class="muted">${meta}${links.length ? ` · ${links.join(" · ")}` : ""}</p>
    <pre class="config-box">${escapeHtml(configFile.content || "")}</pre>
    ${configFile.error ? `<p class="muted">${escapeHtml(configFile.error)}</p>` : ""}`;
}

function renderTests(reportId, cases) {
  if (!cases?.length) return `<p class="muted">No test cases in the Jenkins report.</p>`;
  const options = ["ALL", "FAILED", "PASSED", "SKIPPED", "REGRESSION"]
    .map((status) => `<option value="${status}">${status}</option>`)
    .join("");
  return `
    <div class="toolbar">
      <input data-filter-text="${reportId}" type="search" placeholder="Filter tests">
      <select data-filter-status="${reportId}">
        ${options}
      </select>
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Test</th>
            <th>Status</th>
            <th>Duration</th>
            <th>Error</th>
          </tr>
        </thead>
        <tbody data-test-body="${reportId}">
          ${cases
            .map((test) => {
              const status = String(test.status || "UNKNOWN").toUpperCase();
              const haystack = `${test.name || ""} ${test.suite || ""} ${test.error || ""}`.toLowerCase();
              return `<tr data-status="${escapeHtml(status)}" data-text="${escapeHtml(haystack)}">
                <td class="test-name">${escapeHtml(test.name || "")}</td>
                <td><span class="badge ${badgeClass(status)}">${escapeHtml(status)}</span></td>
                <td>${escapeHtml(formatSeconds(test.durationSeconds))}</td>
                <td class="error">${escapeHtml(test.error || "")}${
                  test.stackTrace
                    ? `\n${escapeHtml(test.stackTrace)}`
                    : ""
                }</td>
              </tr>`;
            })
            .join("")}
        </tbody>
      </table>
    </div>`;
}

function bindFilters(root) {
  root.querySelectorAll("[data-filter-text]").forEach((input) => {
    const id = input.getAttribute("data-filter-text");
    const body = root.querySelector(`[data-test-body="${id}"]`);
    const statusSelect = root.querySelector(`[data-filter-status="${id}"]`);
    const apply = () => {
      const text = input.value.trim().toLowerCase();
      const status = statusSelect.value;
      body.querySelectorAll("tr").forEach((row) => {
        const matchText = !text || row.dataset.text.includes(text);
        const matchStatus =
          status === "ALL" ||
          row.dataset.status === status ||
          (status === "FAILED" && row.dataset.status === "REGRESSION");
        row.hidden = !(matchText && matchStatus);
      });
    };
    input.addEventListener("input", apply);
    statusSelect.addEventListener("change", apply);
  });
}

function bindReportControls(root) {
  root.querySelectorAll("[data-download-format]").forEach((button) => {
    button.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      const index = Number(button.getAttribute("data-report-index"));
      const format = button.getAttribute("data-download-format");
      downloadSingleReport(index, format, button);
    });
  });
}

function renderReport(report, requestedRun, index) {
  const tests = report.tests || {};
  const cases = tests.cases || [];
  const reportId = `r${index}`;
  const duration = report.building
    ? `${report.duration} so far (estimate ${report.estimatedDuration})`
    : report.duration;
  const pipelineHref = report.pipelineUrl || report.url;
  return `<details class="report" open>
    <summary class="report-head">
      <div class="report-head-main">
        <h2>${escapeHtml(report.label || report.job)}</h2>
        <p class="muted">${escapeHtml(requestedRun)} · ${escapeHtml(report.displayName || report.number || "")}${
          pipelineHref
            ? ` · <a href="${escapeHtml(pipelineHref)}" target="_blank" rel="noreferrer">Pipeline</a>`
            : ""
        }</p>
      </div>
      <div class="report-head-aside">
        <span class="badge ${badgeClass(report.status)}">${escapeHtml(report.status || "-")}</span>
        <div class="report-actions">
          <button type="button" class="ghost" data-report-index="${index}" data-download-format="csv">Download CSV</button>
          <button type="button" class="ghost" data-report-index="${index}" data-download-format="json">Download JSON</button>
        </div>
        <span class="collapse-hint"></span>
      </div>
    </summary>
    <div class="report-body">
      <div class="summary">
        <div class="stat"><span class="label">Started</span><span class="value">${escapeHtml(report.startedAt || "-")}</span></div>
        <div class="stat"><span class="label">Duration</span><span class="value">${escapeHtml(duration || "-")}</span></div>
        <div class="stat"><span class="label">Tests</span><span class="value">${escapeHtml(`${tests.passed ?? 0} passed / ${tests.failed ?? 0} failed / ${tests.skipped ?? 0} skipped`)}</span></div>
        <div class="stat"><span class="label">Build URL</span><span class="value">${
          report.url
            ? `<a href="${escapeHtml(report.url)}" target="_blank" rel="noreferrer">Open in Jenkins</a>`
            : "-"
        }</span></div>
      </div>
      <div class="section">
        <h3>Triggered by</h3>
        <p>${escapeHtml((report.triggeredBy || []).join(" | ") || "-")}</p>
      </div>
      <div class="section">
        <h3>Parameters</h3>
        ${renderParams(report.parameters || [])}
      </div>
      <div class="section">
        <h3>Config file</h3>
        ${renderConfigFile(report.configFile)}
      </div>
      <div class="section">
        <h3>Stages</h3>
        ${renderStages(report.stages || [])}
      </div>
      <div class="section">
        <h3>Tests</h3>
        ${renderTests(reportId, cases)}
      </div>
    </div>
  </details>`;
}

function renderResponse(data) {
  lastReportData = data;
  const parts = [];
  for (const item of data.errors || []) {
    parts.push(`<div class="error-card"><strong>${escapeHtml(item.pipeline)}</strong><div>${escapeHtml(item.error)}</div></div>`);
  }
  data.reports.forEach((report, index) => {
    parts.push(renderReport(report, data.requestedRun, index));
  });
  resultsEl.innerHTML = parts.join("") || `<p class="muted">No results.</p>`;
  bindFilters(resultsEl);
  bindReportControls(resultsEl);
}

async function downloadPayload(payloadData, format, busyButton) {
  setStatus(`Preparing ${format.toUpperCase()} download...`);
  if (busyButton) busyButton.disabled = true;
  try {
    const response = await fetch("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...payloadData,
        format,
      }),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.error || "Download failed.");
    }
    const blob = await response.blob();
    const disposition = response.headers.get("Content-Disposition") || "";
    const match = /filename="([^"]+)"/.exec(disposition);
    const filename = match ? match[1] : `jenkins_run_details.${format}`;
    const objectUrl = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = objectUrl;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(objectUrl);
    const saved = response.headers.get("X-Saved-Path");
    setStatus(saved ? `Downloaded ${filename}. Also saved to ${saved}.` : `Downloaded ${filename}.`);
  } catch (error) {
    setStatus(error.message || String(error), true);
  } finally {
    if (busyButton) busyButton.disabled = false;
  }
}

async function downloadSingleReport(index, format, button) {
  if (!lastReportData?.reports?.[index]) {
    setStatus("That report is no longer available. Load details again.", true);
    return;
  }
  await downloadPayload(
    {
      requestedRun: lastReportData.requestedRun,
      reports: [lastReportData.reports[index]],
      errors: [],
    },
    format,
    button
  );
}

async function fetchReport(all) {
  if (all) {
    selectAllPipelines();
  }
  const selected = selectedPipelines();
  if (!selected.length) {
    setStatus("Select at least one pipeline.", true);
    return;
  }
  if (selected.length > 1 && runSelect.value === "build") {
    setStatus("Specific build number is only available for a single pipeline.", true);
    syncRunOptions();
    return;
  }

  setStatus(
    selected.length > 1
      ? `Fetching ${selected.length} pipelines...`
      : "Fetching pipeline details..."
  );
  fetchOneButton.disabled = true;
  fetchAllButton.disabled = true;
  lastReportData = null;
  resultsEl.innerHTML = "";
  try {
    const response = await fetch("/api/report", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload(false)),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Request failed.");
    renderResponse(data);
    const ok = data.reports?.length || 0;
    const bad = data.errors?.length || 0;
    setStatus(`Loaded ${ok} report(s)${bad ? `, ${bad} error(s)` : ""}.`);
  } catch (error) {
    setStatus(error.message || String(error), true);
  } finally {
    fetchOneButton.disabled = false;
    fetchAllButton.disabled = false;
  }
}

runSelect.addEventListener("change", syncRunOptions);
pipelineSelect.addEventListener("change", onSelectionChange);
pipelineSearch.addEventListener("input", applyPipelineFilter);
selectAllButton.addEventListener("click", () => {
  // Select only what the search currently shows.
  pipelineSelect.querySelectorAll(".pick:not([hidden]) input").forEach((box) => {
    box.checked = true;
  });
  onSelectionChange();
});
clearAllButton.addEventListener("click", () => {
  pipelineBoxes().forEach((box) => {
    box.checked = false;
  });
  onSelectionChange();
});

fetchOneButton.addEventListener("click", () => fetchReport(false));
fetchAllButton.addEventListener("click", () => fetchReport(true));

loadPipelines().catch((error) => setStatus(error.message || String(error), true));
