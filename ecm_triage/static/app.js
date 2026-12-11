/* ecm-triage single page UI: upload, poll, review. No build step. */
"use strict";

const state = {
  documents: [],
  selectedId: null,
  classes: [],
  health: null,
};

const el = (id) => document.getElementById(id);

function esc(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(body.detail || `${response.status} ${response.statusText}`);
  }
  return body;
}

async function loadHealth() {
  const health = await api("/api/health");
  state.health = health;
  state.classes = health.classes.map((c) => c.id);
  const pill = el("mode-pill");
  pill.textContent = health.mode === "demo" ? "demo mode" : "live mode";
  pill.className = `pill ${health.mode}`;
  el("model-label").textContent = `model ${health.model}`;
  el("threshold-label").textContent = `review below ${health.min_confidence.toFixed(2)}`;
  el("upload-hint").textContent =
    health.mode === "demo"
      ? "demo mode: bundled samples replay recorded responses; other files need live mode"
      : "live mode: every document is sent to the xAI API";
}

function selectFromQuery() {
  if (state.selectedId) return;
  const wanted = new URLSearchParams(window.location.search).get("doc");
  if (wanted) state.selectedId = wanted;
}

async function refresh() {
  const data = await api("/api/documents?limit=100");
  state.documents = data.documents;
  renderStats(data.stats);
  selectFromQuery();
  renderRows();
  if (state.selectedId) {
    const current = state.documents.find((d) => d.id === state.selectedId);
    if (current) renderDetail(current);
  }
}

function renderStats(stats) {
  const parts = [`${stats.total} total`];
  for (const [status, count] of Object.entries(stats.by_status)) {
    parts.push(`${count} ${status}`);
  }
  el("stats").textContent = parts.join(" · ");
}

function renderRows() {
  const tbody = el("doc-rows");
  if (!state.documents.length) {
    tbody.innerHTML =
      '<tr><td colspan="5" class="muted empty">No documents yet. Upload one, or load the demo samples.</td></tr>';
    return;
  }
  tbody.innerHTML = state.documents
    .map((doc) => {
      const confidence =
        typeof doc.confidence === "number" ? doc.confidence.toFixed(2) : "—";
      return `<tr data-id="${esc(doc.id)}" class="${doc.id === state.selectedId ? "selected" : ""}">
        <td>${esc(doc.filename)}</td>
        <td><span class="badge ${esc(doc.status)}">${esc(doc.status)}</span></td>
        <td>${esc(doc.document_class || "—")}</td>
        <td class="num">${confidence}</td>
        <td class="muted">${esc((doc.created_at || "").replace("T", " ").replace("+00:00", " UTC"))}</td>
      </tr>`;
    })
    .join("");
  tbody.querySelectorAll("tr").forEach((row) => {
    row.addEventListener("click", () => {
      state.selectedId = row.dataset.id;
      renderRows();
      const doc = state.documents.find((d) => d.id === state.selectedId);
      if (doc) renderDetail(doc);
    });
  });
}

function field(label, value) {
  const shown = value === null || value === undefined || value === "" ? "—" : value;
  return `<dt>${esc(label)}</dt><dd>${esc(shown)}</dd>`;
}

function renderDetail(doc) {
  const panel = el("detail");
  const result = doc.result || {};
  const parts = [];

  parts.push(`<h3>${esc(doc.filename)}</h3>`);
  parts.push(
    `<div class="detail-meta">
       <span class="badge ${esc(doc.status)}">${esc(doc.status)}</span>
       &nbsp;${esc(doc.mode)} mode &middot; ${esc(doc.model || "no model")}
       &middot; ${esc(doc.source ? doc.source.format : "")}
       ${doc.source && doc.source.pages ? `&middot; ${doc.source.pages} page(s)` : ""}
       &middot; ${doc.size_bytes ? Math.round(doc.size_bytes / 1024) + " KB" : ""}
     </div>`
  );

  if (doc.error) parts.push(`<p class="error">${esc(doc.error)}</p>`);

  if (Array.isArray(doc.warnings) && doc.warnings.length) {
    parts.push(`<ul class="warnings">${doc.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>`);
  }

  if (doc.status === "review") {
    const options = state.classes
      .map((id) => `<option value="${esc(id)}" ${id === doc.document_class ? "selected" : ""}>${esc(id)}</option>`)
      .join("");
    parts.push(`<div class="actions">
        <select id="review-class" aria-label="Document class">${options}</select>
        <input id="review-note" type="text" placeholder="Reviewer note (optional)" maxlength="500">
        <button class="primary small" id="accept-btn">Accept classification</button>
        <button class="small" id="correct-btn">Save correction</button>
      </div>`);
  }

  if (result.document_class) {
    parts.push(`<dl class="fields">
      ${field("Class", result.document_class)}
      ${field("Confidence", typeof result.confidence === "number" ? result.confidence.toFixed(2) : null)}
      ${field("Title", result.title)}
      ${field("Author", result.author)}
      ${field("Document date", result.document_date)}
      ${field("Department", result.department)}
      ${field("Retention hint", result.retention_hint)}
      ${field("Keywords", (result.keywords || []).join(", "))}
      ${field("Summary", result.summary)}
      ${field("Rationale", result.rationale)}
      ${field("Needs review", result.needs_review ? "Yes" : "No")}
    </dl>`);
  }

  if (doc.review) {
    parts.push(`<dl class="fields">
      ${field("Decision", doc.review.action)}
      ${field("Class after review", doc.review.document_class)}
      ${field("Note", doc.review.note)}
      ${field("Decided", (doc.review.decided_at || "").replace("T", " ").replace("+00:00", " UTC"))}
    </dl>`);
  }

  parts.push(`<div class="subhead"><h2>Content Server payload</h2>
      <button class="ghost small" id="copy-btn">Copy JSON</button></div>`);
  parts.push(
    `<pre class="json" id="payload">${esc(JSON.stringify(doc.metadata || {}, null, 2))}</pre>`
  );

  panel.innerHTML = parts.join("");

  if (doc.status === "review") {
    el("accept-btn").addEventListener("click", () =>
      decide(doc.id, "accept", el("review-class").value, el("review-note").value)
    );
    el("correct-btn").addEventListener("click", () =>
      decide(doc.id, "correct", el("review-class").value, el("review-note").value)
    );
  }
  el("copy-btn").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(doc.metadata || {}, null, 2));
      el("copy-btn").textContent = "Copied";
      setTimeout(() => (el("copy-btn").textContent = "Copy JSON"), 1500);
    } catch (err) {
      el("copy-btn").textContent = "Copy failed";
    }
  });
}

async function decide(docId, action, documentClass, note) {
  try {
    await api(`/api/documents/${docId}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, document_class: documentClass || null, note: note || null }),
    });
    await refresh();
  } catch (err) {
    alert(err.message);
  }
}

async function uploadFiles(files) {
  if (!files || !files.length) return;
  const form = new FormData();
  for (const file of files) form.append("files", file);
  el("upload-btn").disabled = true;
  try {
    await api("/api/documents", { method: "POST", body: form });
    await refresh();
  } catch (err) {
    alert(err.message);
  } finally {
    el("upload-btn").disabled = !el("file-input").files.length;
    el("file-input").value = "";
  }
}

function wireEvents() {
  const input = el("file-input");
  const dropzone = el("dropzone");

  input.addEventListener("change", () => {
    el("upload-btn").disabled = !input.files.length;
  });
  el("upload-btn").addEventListener("click", () => uploadFiles(input.files));

  ["dragenter", "dragover"].forEach((name) =>
    dropzone.addEventListener(name, (event) => {
      event.preventDefault();
      dropzone.classList.add("dragover");
    })
  );
  ["dragleave", "drop"].forEach((name) =>
    dropzone.addEventListener(name, (event) => {
      event.preventDefault();
      dropzone.classList.remove("dragover");
    })
  );
  dropzone.addEventListener("drop", (event) => uploadFiles(event.dataTransfer.files));

  el("samples-btn").addEventListener("click", async () => {
    try {
      await api("/api/demo/samples", { method: "POST" });
      await refresh();
    } catch (err) {
      alert(err.message);
    }
  });
}

async function main() {
  wireEvents();
  try {
    await loadHealth();
  } catch (err) {
    el("mode-pill").textContent = "server unreachable";
  }
  await refresh();
  setInterval(refresh, 2500);
}

main();
