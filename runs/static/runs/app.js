(() => {
  "use strict";

  // ---------------------------------------------------------------- utilities
  const $ = (sel, root = document) => root.querySelector(sel);

  /** Creates an element. All text goes through textContent/nodes - HTML from data is never executed. */
  function el(tag, props = {}, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      node.append(typeof kid === "object" && kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return node;
  }

  function firstError(data) {
    if (!data || typeof data !== "object") return "";
    for (const v of Object.values(data)) {
      if (Array.isArray(v) && v.length) return String(v[0]);
      if (typeof v === "string") return v;
    }
    return "";
  }

  async function api(path, opts) {
    const resp = await fetch("/api" + path, opts);
    let data = null;
    try { data = await resp.json(); } catch (_) { /* not JSON */ }
    if (!resp.ok) {
      if (resp.status === 429) throw new Error("Too many runs in a row. Please wait and try again later.");
      throw new Error((data && (data.detail || firstError(data))) || `Server error (${resp.status})`);
    }
    return data;
  }

  const STATUS_LABEL = { queued: "queued", running: "running", done: "done", failed: "failed" };
  const SEV_ORDER = ["critical", "major", "minor"];

  function fmtDate(iso) {
    try { return new Date(iso).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" }); }
    catch (_) { return ""; }
  }

  function locLabel(lines, page) {
    if (!lines) return "";
    const base = lines[0] === lines[1] ? `line ${lines[0]}` : `lines ${lines[0]}–${lines[1]}`;
    return page ? `${base}, p. ${page}` : base;
  }

  // ---------------------------------------------------------------- state
  const state = {
    ready: false, maxMb: 10, formats: [],
    file: null, runId: null, timer: null, pollFails: 0,
  };

  const work = $("#work");
  const form = $("#upload-form");
  const fileInput = $("#file");
  const drop = $("#drop");
  const submitBtn = $("#submit");
  const formError = $("#form-error");

  // ---------------------------------------------------------------- start
  async function init() {
    try {
      const st = await api("/status/");
      state.ready = st.ready;
      state.maxMb = st.max_upload_mb;
      state.formats = st.formats;
      const chip = $("#status-chip");
      if (st.ready) {
        chip.textContent = `Model: ${st.model}`;
        chip.className = "chip ok";
      } else {
        chip.textContent = "Gemini API key is not set";
        chip.className = "chip bad";
        showFormError("Add GEMINI_API_KEY to the .env file and restart the server.");
      }
      $("#drop-hint").textContent = `PDF, DOCX, Markdown or TXT, up to ${st.max_upload_mb} MB`;
    } catch (e) {
      const chip = $("#status-chip");
      chip.textContent = "Server unavailable";
      chip.className = "chip bad";
    }
    refreshHistory();
    updateSubmit();
  }

  function showFormError(msg) {
    formError.textContent = msg || "";
    formError.hidden = !msg;
  }

  function updateSubmit() {
    submitBtn.disabled = !(state.file && state.ready);
  }

  // ---------------------------------------------------------------- file
  function setFile(file) {
    showFormError("");
    if (!file) return;
    const ext = "." + (file.name.split(".").pop() || "").toLowerCase();
    if (state.formats.length && !state.formats.includes(ext)) {
      state.file = null;
      showFormError(`Format '${ext}' is not supported. Supported: ${state.formats.join(", ")}.`);
    } else if (file.size > state.maxMb * 1024 * 1024) {
      state.file = null;
      showFormError(`The file is larger than ${state.maxMb} MB.`);
    } else if (file.size === 0) {
      state.file = null;
      showFormError("The file is empty.");
    } else {
      state.file = file;
    }
    $("#drop-title").textContent = state.file ? state.file.name : "Choose a file or drop it here";
    drop.classList.toggle("has-file", !!state.file);
    updateSubmit();
  }

  fileInput.addEventListener("change", () => setFile(fileInput.files[0]));
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => {
    e.preventDefault(); drop.classList.add("over");
  }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => {
    e.preventDefault(); drop.classList.remove("over");
  }));
  drop.addEventListener("drop", (e) => {
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) {
      try { fileInput.files = e.dataTransfer.files; } catch (_) { /* old browsers */ }
      setFile(f);
    }
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.file || !state.ready) return;
    submitBtn.disabled = true;
    showFormError("");
    const fd = new FormData();
    fd.append("file", state.file);
    fd.append("no_cache", $("#no-cache").checked ? "true" : "false");
    try {
      const run = await api("/runs/", { method: "POST", body: fd });
      state.runId = run.id;
      showProgress(run);
      poll(run.id);
      refreshHistory();
    } catch (err) {
      showFormError(err.message);
    } finally {
      updateSubmit();
    }
  });

  // ---------------------------------------------------------------- history
  async function refreshHistory() {
    const list = $("#history");
    try {
      const runs = await api("/runs/");
      list.replaceChildren();
      if (!runs.length) { list.append(el("li", { class: "muted", text: "Nothing yet" })); return; }
      for (const r of runs) {
        list.append(el("li", {}, el("button", {
          type: "button", "aria-current": r.id === state.runId ? "true" : null,
          onclick: () => openRun(r.id),
        }, el("span", { class: "name", text: r.original_name }),
          el("span", { class: "meta", text: `${STATUS_LABEL[r.status] || r.status} · ${fmtDate(r.created_at)}` }))));
      }
    } catch (_) { /* history is not critical */ }
  }

  function openRun(id) {
    stopPolling();
    state.runId = id;
    work.replaceChildren(el("p", { class: "muted", text: "Loading…" }));
    poll(id);
    refreshHistory();
  }

  // ---------------------------------------------------------------- status polling
  function stopPolling() { if (state.timer) { clearTimeout(state.timer); state.timer = null; } }

  async function poll(id) {
    stopPolling();
    try {
      const run = await api(`/runs/${id}/`);
      if (state.runId !== id) return;
      state.pollFails = 0;
      if (run.status === "done") { showResult(run); refreshHistory(); return; }
      if (run.status === "failed") { showFailure(run); refreshHistory(); return; }
      showProgress(run);
      state.timer = setTimeout(() => poll(id), 1500);
    } catch (e) {
      if (state.runId !== id) return;
      state.pollFails += 1;
      if (state.pollFails >= 5) {
        showFailure({ original_name: "", error: "No connection to the server: " + e.message });
        return;
      }
      state.timer = setTimeout(() => poll(id), 3000);
    }
  }

  // ---------------------------------------------------------------- progress and error
  function showProgress(run) {
    const pct = Math.round((run.progress || 0) * 100);
    const queued = run.status === "queued";
    work.replaceChildren(el("section", { class: "progress" },
      el("h2", { text: queued ? "Run queued" : "Review in progress" }),
      el("p", { class: "muted", text: run.original_name }),
      el("div", { class: "bar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(pct) },
        el("div", { style: `width:${pct}%` })),
      el("p", { text: `${pct}% · ${queued ? "waiting for a free slot" : (run.message || "…")}` }),
      el("p", { class: "muted", text: "The Gemini free tier is rate-limited: a run may take several minutes. You can keep this page open." })));
  }

  function showFailure(run) {
    work.replaceChildren(el("section", { class: "error-box", role: "alert" },
      el("h2", { text: "Run failed" }),
      el("p", { text: run.error || "Unknown error." }),
      el("p", { class: "muted", text: "Fix the cause and start the review again." })));
  }

  // ---------------------------------------------------------------- result
  function worstSeverity(findings) {
    for (const s of SEV_ORDER) if (findings.some((f) => f.severity === s)) return s;
    return null;
  }

  /** Underlines the places in the requirement text that findings refer to. */
  function marked(text, findings) {
    const lower = text.toLowerCase();
    const ranges = [];
    for (const f of findings) {
      const q = (f.quote || "").replace(/\s+/g, " ").trim().toLowerCase();
      if (!q) continue;
      const i = lower.indexOf(q);
      if (i >= 0) ranges.push({ s: i, e: i + q.length, sev: f.severity });
    }
    ranges.sort((a, b) => a.s - b.s || b.e - a.e);
    const out = [];
    let pos = 0;
    for (const r of ranges) {
      if (r.s < pos) continue;
      if (r.s > pos) out.push(text.slice(pos, r.s));
      out.push(el("mark", { class: "sev-" + r.sev }, text.slice(r.s, r.e)));
      pos = r.e;
    }
    if (pos < text.length) out.push(text.slice(pos));
    return out;
  }

  function quoteBlock(label, quote, lines, page, severity) {
    return el("blockquote", { class: `qt sev-${severity}` },
      el("span", { class: "loc", text: [label, locLabel(lines, page)].filter(Boolean).join(" · ") }),
      el("span", { class: "t", text: quote }));
  }

  function findingCard(f, result) {
    const legend = result.legend;
    const segByRid = Object.fromEntries(result.segments.map((s) => [s.rid, s]));
    const children = [
      el("div", { class: "head" },
        el("span", { class: "fid", text: f.fid }),
        el("span", { class: `crit sev-${f.severity}`, text: `${legend.criteria[f.criterion] || f.criterion} · ${legend.severity[f.severity]}` }),
        f.source === "rule" ? el("span", { class: "tag", text: "rule" }) : null),
      quoteBlock("", f.quote, f.lines, f.page, f.severity),
    ];
    if (f.related_quote) children.push(quoteBlock("Related location", f.related_quote, f.related_lines, null, f.severity));
    if (f.scope === "set" && f.req_ids && f.req_ids.length) {
      children.push(el("div", { class: "chips" }, f.req_ids.map((rid) => {
        const s = segByRid[rid];
        return el("span", { text: s && s.doc_id ? `${rid} · ${s.doc_id}` : rid });
      })));
    }
    if (f.explanation) children.push(el("p", {}, el("span", { class: "lbl", text: "Problem. " }), f.explanation));
    if (f.suggestion) children.push(el("p", {}, el("span", { class: "lbl", text: "How to fix. " }), f.suggestion));
    return el("article", { class: "finding" }, children);
  }

  function showResult(run) {
    const r = run.result;
    const v = r.verdict;
    const s = r.summary;
    const sev = s.by_severity;

    const verdict = el("section", { class: `verdict ${v.code}` },
      el("p", { class: "q", text: "Can development and testing start from this document?" }),
      el("p", { class: "a", text: v.answer.charAt(0).toUpperCase() + v.answer.slice(1) }),
      el("p", { text: v.text }),
      el("div", { class: "counts" },
        el("span", { text: `Requirements: ${s.requirements}` }),
        el("span", { class: "sev-critical", text: `${sev.critical} critical` }),
        el("span", { class: "sev-major", text: `${sev.major} major` }),
        el("span", { class: "sev-minor", text: `${sev.minor} minor` }),
        s.unchecked ? el("span", { text: `Not checked: ${s.unchecked}` }) : null),
      r.warnings && r.warnings.length ? el("ul", { class: "warns" }, r.warnings.map((w) => el("li", { text: w }))) : null);

    const tabs = [
      ["req", "Requirements", () => reqTab(r)],
      ["set", `Set (${s.findings_set})`, () => setTab(r)],
      ["seg", `Segmentation (${s.requirements})`, () => segTab(r)],
      ["md", "Report", () => reportTab(run)],
    ];
    const tabBar = el("div", { class: "tabs", role: "tablist" });
    const panel = el("div", { role: "tabpanel" });
    const buttons = {};

    function select(key) {
      for (const [k, b] of Object.entries(buttons)) b.setAttribute("aria-selected", String(k === key));
      panel.replaceChildren(tabs.find((t) => t[0] === key)[2]());
    }
    for (const [key, label] of tabs) {
      buttons[key] = el("button", { type: "button", role: "tab", onclick: () => select(key), text: label });
      tabBar.append(buttons[key]);
    }
    work.replaceChildren(verdict, tabBar, panel);
    select("req");
  }

  // --- "Requirements" tab
  function reqTab(r) {
    const byReq = {};
    for (const f of r.findings) if (f.scope === "req" && f.req_id) (byReq[f.req_id] = byReq[f.req_id] || []).push(f);
    const hasDefects = Object.keys(byReq).length > 0 || Object.keys(r.unchecked).length > 0;
    let onlyDefects = hasDefects;
    let current = null;

    const list = el("div", { class: "reqlist" });
    const detail = el("div", { class: "detail" });

    function visible() {
      return r.segments.filter((s) => !onlyDefects || byReq[s.rid] || r.unchecked[s.rid]);
    }

    function drawList() {
      list.replaceChildren(el("label", { class: "filter" },
        el("input", { type: "checkbox", checked: onlyDefects ? "checked" : null,
          onchange: (e) => { onlyDefects = e.target.checked; current = null; drawList(); } }),
        "Only with findings"));
      const items = visible();
      if (!current || !items.some((s) => s.rid === current)) current = items.length ? items[0].rid : null;
      for (const s of items) {
        const fs = byReq[s.rid] || [];
        const unchecked = !!r.unchecked[s.rid];
        const worst = unchecked ? "unchecked" : (worstSeverity(fs) || "ok");
        list.append(el("button", {
          type: "button", class: `req-item s-${worst}`, "aria-current": s.rid === current ? "true" : null,
          onclick: () => { current = s.rid; drawList(); },
        }, el("span", { class: "rid", text: s.rid }),
          el("span", { class: "did", text: s.doc_id || "no ID" }),
          el("span", { class: `n ${fs.length ? "sev-" + worst : ""}`, text: unchecked ? "?" : (fs.length ? String(fs.length) : "") }),
          el("span", { class: "sum", text: s.summary })));
      }
      drawDetail();
    }

    function drawDetail() {
      const s = r.segments.find((x) => x.rid === current);
      if (!s) { detail.replaceChildren(el("p", { class: "muted", text: "No requirements to show." })); return; }
      const fs = byReq[s.rid] || [];
      const kids = [
        el("h3", { text: `${s.rid}${s.doc_id ? " · " + s.doc_id : ""}` }),
        el("p", { class: "meta", text: `${r.legend.kinds[s.kind] || s.kind} · ${locLabel([s.line_start, s.line_end], s.page)}` }),
        el("p", { class: "doctext" }, marked(s.quote, fs)),
      ];
      if (r.unchecked[s.rid]) {
        kids.push(el("p", { class: "sev-major", text: `Not checked: ${r.unchecked[s.rid]}. Re-run the review.` }));
      } else if (!fs.length) {
        kids.push(el("p", { class: "clean", text: "No defects found." }));
      } else {
        for (const f of fs) kids.push(findingCard(f, r));
      }
      detail.replaceChildren(...kids);
    }

    drawList();
    return el("div", { class: "split" }, list, detail);
  }

  // --- "Set" tab
  function setTab(r) {
    const fs = r.findings.filter((f) => f.scope === "set");
    const kids = [];
    if (r.set_review_failed) {
      kids.push(el("p", { class: "sev-major", text: `The model-based set review was not performed: ${r.set_review_failed}` }));
    }
    if (!fs.length) kids.push(el("p", { class: "clean", text: "No set-level defects found." }));
    for (const f of fs) kids.push(el("div", { class: "card" }, findingCard(f, r)));
    return el("div", { class: "stack" }, kids);
  }

  // --- "Segmentation" tab
  function segTab(r) {
    const rows = r.segments.map((s) => el("tr", {},
      el("td", { text: s.rid }),
      el("td", { text: s.doc_id || "—" }),
      el("td", { text: r.legend.kinds[s.kind] || s.kind }),
      el("td", { text: s.summary }),
      el("td", { text: locLabel([s.line_start, s.line_end], s.page) }),
      el("td", { class: "q", text: s.quote })));
    const table = el("div", { class: "table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {}, ["Report ID", "Document ID", "Type", "Short statement", "Location", "Quote"].map((h) => el("th", { text: h })))),
      el("tbody", {}, rows)));
    const kids = [table];
    if (r.unsegmented && r.unsegmented.length) {
      kids.push(el("div", { class: "card" },
        el("h2", { text: "Lines not included in the segmentation" }),
        el("p", { class: "muted", text: "Template service fields, table headers and code samples are excluded. Check these lines for missed requirements." }),
        el("ul", {}, r.unsegmented.slice(0, 40).map((u) => el("li", { text: `line ${u.line}: ${u.text}` })))));
    }
    return el("div", { class: "stack" }, kids);
  }

  // --- "Report" tab
  function reportTab(run) {
    const status = el("span", { class: "muted" });
    const copyBtn = el("button", {
      type: "button", class: "btn ghost", text: "Copy",
      onclick: async () => {
        try { await navigator.clipboard.writeText(run.report_md); status.textContent = "Copied"; }
        catch (_) { status.textContent = "Copy failed: select the text manually"; }
      },
    });
    return el("div", {},
      el("div", { class: "report-bar" },
        el("a", { class: "btn", href: `/api/runs/${run.id}/report/?download=1`, text: "Download report.md" }),
        copyBtn, status),
      el("pre", { class: "md", text: run.report_md }));
  }

  init();
})();
