"use strict";

const releases = ["before", "after"];
const releaseLabel = { before: "Before audit", after: "After audit" };
const expectedCommits = { before: 8, after: 11 };
const organizations = { Org1MSP: "Affected company", Org2MSP: "Independent laboratory" };
const roleLabel = { responder: "Responder", "response-lead": "Response lead", "lab-examiner": "Lab examiner" };
const eventLabel = {
  registered: "Evidence registered",
  "step-signed": "Checklist step signed",
  "checklist-finalized": "Checklist digest finalized",
  "checklist-approved": "Checklist approved",
  "transfer-proposed": "Lab handoff proposed",
  "transfer-accepted": "Lab handoff accepted",
  "transfer-rejected": "Lab rejected the copy",
  "transfer-cancelled": "Lab handoff withdrawn",
};
const actionLabel = {
  register: eventLabel.registered,
  "sign-step": eventLabel["step-signed"],
  finalize: eventLabel["checklist-finalized"],
  approve: eventLabel["checklist-approved"],
  propose: eventLabel["transfer-proposed"],
  accept: eventLabel["transfer-accepted"],
  reject: eventLabel["transfer-rejected"],
  cancel: eventLabel["transfer-cancelled"],
};

const state = { recorded: null, live: null, view: "recorded", history: "after", launching: false };
const byId = (id) => document.getElementById(id);
const runButton = byId("run-demo");
const runStatus = byId("run-status");
const runError = byId("run-error");
const caseTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Amman", hour: "2-digit", minute: "2-digit", second: "2-digit",
});
let pollTimer;

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== "") node.textContent = text;
  return node;
}

async function readJson(url, options) {
  const response = await fetch(url, options);
  if (!response.ok && response.status !== 409) {
    const message = await response.json();
    throw new Error(message.error || "Could not load the demo.");
  }
  return response.json();
}

function pressed(id, selected) {
  byId(id).setAttribute("aria-pressed", String(selected));
}

function selection(key) {
  if (state.view === "recorded") {
    const recording = state.recorded[key];
    return {
      channel: recording.channel,
      caseData: recording.case,
      transactions: recording.case.transactions,
      pending: recording.case.pending,
      active: false,
      evidenceId: recording.case.evidenceId,
    };
  }
  const data = state.live.releases[key];
  return {
    channel: data.channel,
    caseData: data.case,
    transactions: data.transactions,
    pending: data.pending,
    active: state.live.status === "running" && state.live.active === key,
    evidenceId: state.live.evidenceId,
  };
}

function custodian(label, org, isFinal = false) {
  const box = el("div", isFinal && org ? "custodian final" : "custodian");
  box.append(el("span", "", label), el("strong", "", organizations[org] || org || "Awaiting record"));
  return box;
}

function metric(label, value) {
  const group = el("div");
  group.append(el("dt", "", label), el("dd", "", value));
  return group;
}

function rejectionChecks(caseData) {
  return caseData.controls.concat(caseData.auditControls ?? []);
}

function releaseCard(key) {
  const d = selection(key);
  const card = el("article", "release-card " + key);
  const heading = el("div", "release-heading");
  const labels = el("div");
  labels.append(el("h3", "", releaseLabel[key]), el("code", "release-channel", d.channel));
  const final = d.caseData?.final;
  const accept = d.caseData?.transactions.at(-1);
  const status = accept ? accept.status : d.active ? "Running" : "Waiting";
  const mode = accept ? " valid" : d.active ? " working" : "";
  heading.append(labels, el("span", "badge" + mode, status));
  card.append(heading, el("p", "release-case", d.evidenceId || "Waiting for a demo case"));

  const custody = el("div", "custody-pair");
  const arrow = el("span", "custody-connector");
  arrow.setAttribute("aria-hidden", "true");
  custody.append(custodian("Pending transfer", d.pending?.currentCustodian), arrow,
    custodian("After valid commit", final?.currentCustodian, true));
  card.append(custody);

  if (d.active && !final) {
    const progress = el("div", "release-progress");
    const stage = actionLabel[d.transactions.at(-1)?.action] || "Registering the synthetic image";
    const meter = el("progress");
    meter.max = expectedCommits[key];
    meter.value = d.transactions.length;
    meter.setAttribute("aria-label", releaseLabel[key] + " committed transactions");
    progress.append(el("p", "", stage), meter);
    card.append(progress);
  }

  const measures = el("dl", "release-metrics");
  const checks = d.caseData ? rejectionChecks(d.caseData).length : null;
  measures.append(
    metric("Committed events", String(d.transactions.length)),
    metric("Acceptance block", accept ? String(accept.block) : "Pending"),
    metric("Rejections verified", checks === null ? "Pending" : String(checks)),
  );
  card.append(measures);
  return card;
}

function eventRow(index, title, role, at, special) {
  const row = el("li");
  const number = el("span", "event-index", String(index));
  number.setAttribute("aria-hidden", "true");
  const description = el("div");
  description.append(el("strong", special ? "event-audit" : "", title));
  if (role) description.append(el("span", "event-role", role));
  row.append(number, description);
  if (at) {
    const timestamp = el("time", "event-time", caseTime.format(new Date(at)));
    timestamp.dateTime = at;
    timestamp.title = at;
    row.append(timestamp);
  }
  return row;
}

function renderHistory(d) {
  pressed("history-before", state.history === "before");
  pressed("history-after", state.history === "after");
  const suffix = d.caseData ? " \u00b7 Commit times shown in Amman time" : " \u00b7 Transactions as they commit";
  byId("history-description").textContent = releaseLabel[state.history] + suffix;
  const panel = byId("history-panel");
  const ordered = el("ol", "history-list");
  if (d.caseData) {
    for (const event of d.caseData.history) {
      const title = event.kind === "step-signed" ?
        eventLabel[event.kind] + " \u00b7 " + event.detail.replaceAll("-", " ") : eventLabel[event.kind];
      ordered.append(eventRow(event.sequence, title, roleLabel[event.actor.role], event.recordedAt ?? event.assertedAt, ["checklist-finalized", "transfer-rejected"].includes(event.kind)));
    }
  } else {
    d.transactions.forEach((tx, index) => {
      ordered.append(eventRow(index + 1, actionLabel[tx.action], "Block " + tx.block, null, tx.action === "finalize"));
    });
  }
  panel.replaceChildren(ordered.childElementCount ? ordered : el("p", "empty-state", "There are no committed transactions for this release yet."));
}

function proofField(label, value) {
  const group = el("div");
  const detail = el("dd");
  detail.append(el("code", "", value));
  group.append(el("dt", "", label), detail);
  return group;
}

function renderProof(d) {
  const panel = byId("proof-panel");
  panel.replaceChildren(el("h3", "", "Acceptance proof"));
  if (!d.caseData) {
    panel.append(el("p", "empty-state", "The acceptance transaction and evidence digests appear after the handoff is verified."));
    return;
  }
  const last = d.caseData.transactions.at(-1);
  const details = el("dl");
  details.append(proofField("Transaction ID", last.transactionId), proofField("Image SHA-256", d.caseData.final.imageHash));
  if (d.caseData.final.imageCommitment) {
    details.append(proofField("Image commitment (registered)", d.caseData.final.imageCommitment));
  }
  if (d.caseData.final.checklistHash) {
    details.append(proofField("Checklist SHA-256", d.caseData.final.checklistHash));
  }
  panel.append(details);
  const copyRow = el("div", "copy-row");
  const copyButton = el("button", "copy-button", "Copy transaction ID");
  copyButton.type = "button";
  const copyState = el("span", "copy-status");
  copyState.setAttribute("role", "status");
  copyButton.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(last.transactionId);
      copyState.textContent = "Copied";
    } catch {
      copyState.textContent = "Select the transaction ID above to copy it.";
    }
  });
  copyRow.append(copyButton, copyState);
  panel.append(copyRow);
  const controls = el("details", "controls-summary");
  const list = el("ul");
  rejectionChecks(d.caseData).forEach((name) => {
    list.append(el("li", "", name.charAt(0).toUpperCase() + name.slice(1)));
  });
  controls.append(el("summary", "", "Rejection checks"), list);
  panel.append(controls);
}

function renderMetrics() {
  const b = state.recorded.before.summary;
  const a = state.recorded.after.summary;
  const ratio = (result, total) => String(result) + "/" + String(total);
  const seconds = (ms) => (ms / 1000).toFixed(3) + " s";
  const rows = [
    ["Valid handoffs", ratio(b.successfulHandoffs, b.handoffsAttempted), ratio(a.successfulHandoffs, a.handoffsAttempted)],
    ["Shared rejection checks", ratio(b.correctRejections, b.rejectionChecks), ratio(a.correctRejections, a.rejectionChecks)],
    ["Complete histories on both peers", ratio(b.completeConsistentHistories, b.handoffsAttempted), ratio(a.completeConsistentHistories, a.handoffsAttempted)],
    ["Median valid-commit time", seconds(b.medianCommitMs), seconds(a.medianCommitMs)],
    ["95th-percentile valid-commit time", seconds(b.p95CommitMs), seconds(a.p95CommitMs)],
    ["Failed verifications recorded on the ledger", "Not recorded", String(a.committedRejections)],
    ["Additional audit checks rejected", "Added after audit", String(a.additionalAuditRejections)],
  ];
  const table = el("table");
  table.setAttribute("aria-label", "Recorded before- and after-audit results");
  const header = el("tr");
  for (const name of ["Measure", "Before", "After"]) {
    const cell = el("th", "", name);
    cell.scope = "col";
    header.append(cell);
  }
  const head = el("thead");
  head.append(header);
  const body = el("tbody");
  for (const [name, before, after] of rows) {
    const row = el("tr");
    const label = el("th", "", name);
    label.scope = "row";
    row.append(label, el("td", "", before), el("td", "", after));
    body.append(row);
  }
  table.append(head, body);
  byId("metrics").replaceChildren(table);
}

function render() {
  if (!state.recorded || !state.live) return;
  const live = state.live;
  const running = live.status === "running";
  runButton.disabled = running || state.launching;
  runButton.textContent = running || state.launching ? "Replay in progress" : "Run live comparison";
  let message = "The recorded comparison is ready. Start a live run to write a fresh synthetic case to Fabric.";
  if (state.launching) message = "Starting the local Fabric replay.";
  else if (running) message = live.active ? releaseLabel[live.active] + " \u00b7 Running " + live.evidenceId : "Preparing the live comparison.";
  else if (live.status === "complete") message = live.evidenceId + " completed on both Fabric channels.";
  else if (live.status === "failed") message = "The live comparison stopped. The recorded run is still available.";
  if (runStatus.textContent !== message) runStatus.textContent = message;

  byId("view-live").disabled = live.status === "ready";
  pressed("view-recorded", state.view === "recorded");
  pressed("view-live", state.view === "live");
  runError.hidden = state.view !== "live" || !live.error;
  runError.textContent = live.error || "";
  byId("comparison-description").textContent = state.view === "recorded"
    ? "Recorded case " + state.recorded.before.case.evidenceId + " from the project evaluation."
    : "Live case " + live.evidenceId + " on the local Fabric channels.";
  const cards = byId("release-cards");
  cards.replaceChildren(...releases.map(releaseCard));
  cards.setAttribute("aria-busy", "false");
  const current = selection(state.history);
  renderHistory(current);
  renderProof(current);
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if (state.live?.status === "running") {
    pollTimer = setTimeout(refreshLive, 1000);
  }
}

async function refreshLive() {
  try {
    const latest = await readJson("/api/live");
    if (JSON.stringify(latest) !== JSON.stringify(state.live)) {
      state.live = latest;
      render();
    }
  } catch {
    runStatus.textContent = "Waiting for the local demo server to report progress.";
  }
  schedulePoll();
}

async function start() {
  state.launching = true;
  render();
  try {
    state.live = await readJson("/api/live", { method: "POST", headers: { "X-Demo-Action": "run" } });
    state.view = "live";
    state.history = "before";
  } catch {
    runStatus.textContent = "Could not start a replay. Check that the local demo server is running.";
    state.launching = false;
    runButton.disabled = false;
    runButton.textContent = "Run live comparison";
    return;
  }
  state.launching = false;
  render();
  schedulePoll();
}

for (const name of ["recorded", "live"]) {
  byId("view-" + name).addEventListener("click", () => {
    state.view = name;
    render();
  });
}

for (const key of releases) {
  byId("history-" + key).addEventListener("click", () => {
    state.history = key;
    if (!state.recorded || !state.live) return;
    const current = selection(key);
    renderHistory(current);
    renderProof(current);
  });
}

runButton.addEventListener("click", start);

Promise.all([readJson("/api/recorded"), readJson("/api/live")])
  .then(([recorded, live]) => {
    state.recorded = recorded;
    state.live = live;
    if (live.status === "running") {
      state.view = "live";
      state.history = live.active || "before";
    }
    renderMetrics();
    render();
    schedulePoll();
  })
  .catch(() => {
    runStatus.textContent = "Could not load the local demo. Start the demo server and reload this page.";
    byId("release-cards").setAttribute("aria-busy", "false");
  });
