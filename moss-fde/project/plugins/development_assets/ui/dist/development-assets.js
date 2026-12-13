import "./public-demo/chunk-SMTLCKKR.js";

// packages/dsh-ui/file-preview.mjs
function openFilePreview(container, { title, load, loadBytes, download, pdfRenderer, embedded = false }) {
  const make = (tag, text) => {
    const n = document.createElement(tag);
    if (text !== void 0) n.textContent = String(text);
    return n;
  };
  const dialog = make(embedded ? "section" : "dialog"), body = make("div"), head = make("div"), foot = make("div"), style = make("style");
  let generation = 0, urls = [], pdfView, pdfAbort;
  dialog.className = "dsh-original-preview" + (embedded ? " dsh-original-embedded" : "");
  dialog.setAttribute("aria-label", title || "\u539F\u4EF6\u9884\u89C8");
  body.className = "dsh-original-body";
  head.className = "dsh-original-head";
  foot.className = "dsh-original-foot";
  style.textContent = ".dsh-original-preview{margin:auto;inset:0;width:min(1120px,calc(100vw - 40px));max-width:calc(100vw - 40px);padding:0;border:1px solid var(--border,var(--rl2-line,#d8dee8));border-radius:14px;background:var(--card,var(--rl2-card,#fff));color:var(--ink,var(--rl2-text,#172336))}.dsh-original-embedded{width:100%;max-width:100%;border:0;border-radius:0}.dsh-original-preview::backdrop{background:#10203855}.dsh-original-head,.dsh-original-foot{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:16px 22px;border-bottom:1px solid var(--border,var(--rl2-line,#d8dee8))}.dsh-original-head h2{margin:0;font-size:18px;overflow-wrap:anywhere}.dsh-original-body{padding:20px;max-height:72vh;overflow:auto}.dsh-original-body iframe{width:100%;height:62vh;border:0}.dsh-original-body pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;line-height:1.8}.dsh-original-scroll{max-width:100%;overflow:auto}.dsh-original-body table{border-collapse:collapse;font-size:13px;width:100%}.dsh-original-body th,.dsh-original-body td{padding:9px;border:1px solid var(--border,var(--rl2-line,#d8dee8));min-width:100px;white-space:pre-wrap;vertical-align:top}.dsh-original-tools{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:16px}.dsh-original-foot{border-top:1px solid var(--border,var(--rl2-line,#d8dee8));border-bottom:0}.dsh-original-preview button,.dsh-original-preview select{font:inherit;padding:7px 12px;border:1px solid var(--border,var(--rl2-line,#d8dee8));border-radius:7px;background:var(--card,var(--rl2-card,#fff));color:inherit;white-space:nowrap;flex-shrink:0}.dsh-original-preview button:disabled{opacity:.45}.dsh-original-preview small{color:var(--ink-2,var(--rl2-muted,#667085))}@media(max-width:600px){.dsh-original-preview{margin:auto;inset:0;width:calc(100vw - 16px);max-width:calc(100vw - 16px)}.dsh-original-body{padding:12px}.dsh-original-head,.dsh-original-foot{padding:12px}}";
  const button = (text, fn) => {
    const b = make("button", text);
    b.type = "button";
    b.onclick = fn;
    return b;
  };
  head.append(make("h2", title || "\u539F\u4EF6\u9884\u89C8"));
  if (!embedded) head.append(button("\u5173\u95ED", () => dialog.close()));
  foot.append(make("small", "\u67E5\u770B\u539F\u59CB\u6587\u4EF6\uFF1B\u6574\u7406\u7ED3\u679C\u4E0E\u539F\u4EF6\u5206\u522B\u4FDD\u7559\u3002"), button("\u4E0B\u8F7D\u539F\u4EF6", () => download()));
  dialog.append(style, head, body, foot);
  container.append(dialog);
  const destroy = () => {
    generation++;
    pdfAbort?.abort();
    pdfAbort = null;
    pdfView?.destroy();
    pdfView = null;
    for (const u of urls) URL.revokeObjectURL(u);
    urls = [];
    dialog.remove();
  };
  if (!embedded) {
    dialog.addEventListener("close", destroy);
    dialog.showModal();
  }
  const grid = (rows) => {
    const wrap = make("div"), table = make("table"), tbody = make("tbody");
    wrap.className = "dsh-original-scroll";
    for (const row of rows) {
      const tr = make("tr");
      for (const value of row) tr.append(make("td", value ?? ""));
      tbody.append(tr);
    }
    table.append(tbody);
    wrap.append(table);
    return wrap;
  };
  async function render(options = {}) {
    const ticket = ++generation;
    pdfAbort?.abort();
    pdfAbort = null;
    pdfView?.destroy();
    pdfView = null;
    body.replaceChildren(make("p", "\u6B63\u5728\u8BFB\u53D6\u539F\u4EF6\u2026"));
    try {
      const value = await load(options);
      if (ticket !== generation || !dialog.isConnected) return;
      body.replaceChildren(make("small", (value.filename || title || "\u539F\u4EF6") + " \xB7 " + (value.representation || (value.sha256 ? "SHA " + value.sha256.slice(0, 12) : "\u539F\u4EF6"))));
      if (value.kind === "pdf" || value.kind === "text") {
        const bytes = value.kind === "text" && typeof value.text === "string" ? new TextEncoder().encode(value.text) : await loadBytes(() => ticket !== generation || !dialog.isConnected);
        if (ticket !== generation || !dialog.isConnected) return;
        if (value.kind === "pdf") {
          const renderer = pdfRenderer || (await import("./public-demo/pdf-renderer-OFS66QUA.js")).renderPdf;
          if (ticket !== generation || !dialog.isConnected) return;
          const controller = new AbortController();
          pdfAbort = controller;
          const view = await renderer(body, bytes, { signal: controller.signal, isCancelled: () => ticket !== generation || !dialog.isConnected });
          if (ticket !== generation || !dialog.isConnected) {
            view.destroy();
            return;
          }
          pdfView = view;
        } else {
          const text = new TextDecoder("utf-8").decode(bytes);
          body.append(make("pre", text.slice(0, 12e4)));
          if (value.truncated || text.length > 12e4) body.append(make("p", "\u5F53\u524D\u9884\u89C8\u524D120000\u5B57\uFF0C\u5B8C\u6574\u539F\u6587\u8BF7\u4E0B\u8F7D\u67E5\u770B\u3002"));
        }
      } else if (value.kind === "sheet") {
        const tools = make("div"), select = make("select");
        tools.className = "dsh-original-tools";
        select.setAttribute("aria-label", "\u539F\u4EF6\u5DE5\u4F5C\u8868");
        for (const name of value.sheets) {
          const option = make("option", name);
          option.value = name;
          select.append(option);
        }
        select.value = value.sheet;
        select.onchange = () => render({ sheet: select.value, page: 1 });
        const page = value.page || 1, total = Math.max(1, Math.ceil((value.total_rows || 0) / 50)), previous = button("\u4E0A\u4E00\u6BB5", () => render({ sheet: value.sheet, page: page - 1 })), next = button("\u4E0B\u4E00\u6BB5", () => render({ sheet: value.sheet, page: page + 1 }));
        previous.disabled = page <= 1;
        next.disabled = page >= total;
        tools.append(select, previous, make("span", page + " / " + total), next);
        body.append(tools, make("p", "\u539F\u4EF6\u8303\u56F4 " + value.range + "\uFF1B\u663E\u793A\u524D28\u5217\u3002\u516C\u5F0F\u663E\u793A\u539F\u5F0F\uFF0C\u672A\u91CD\u7B97\u3002"));
        const start = (page - 1) * 50 + 1, rows = Array.from({ length: Math.min(50, Math.max(0, (value.total_rows || 50) - start + 1)) }, (_, i) => [start + i, ...Array(28).fill("")]);
        for (const cell of value.cells || []) {
          const match = /^([A-Z]+)(\d+)$/.exec(cell.cell);
          if (!match) continue;
          let col = 0;
          for (const c of match[1]) col = col * 26 + c.charCodeAt(0) - 64;
          const index = Number(match[2]) - start;
          if (rows[index] && col <= 28) rows[index][col] = cell.value;
        }
        body.append(grid(rows));
      } else if (value.kind === "document") {
        body.append(make("p", "Word\u6B63\u6587\u4E0E\u8868\u683C\u5185\u5BB9\u9884\u89C8\uFF1B\u539F\u6392\u7248\u8BF7\u4E0B\u8F7D\u67E5\u770B\u3002"));
        for (const p of value.paragraphs || []) body.append(make("p", p.text));
        for (const table of value.tables || []) body.append(make("h3", "\u539F\u8868 " + (table.index + 1)), grid(table.rows));
        const page = value.page || 1, total = Math.max(1, Math.ceil((value.paragraph_count || 0) / 50)), tools = make("div"), prev = button("\u4E0A\u4E00\u6BB5", () => render({ page: page - 1 })), next = button("\u4E0B\u4E00\u6BB5", () => render({ page: page + 1 }));
        tools.className = "dsh-original-tools";
        prev.disabled = page <= 1;
        next.disabled = page >= total;
        tools.append(prev, make("span", page + " / " + total), next);
        body.append(tools);
        if (value.truncated) body.append(make("p", "\u5F53\u524D\u4EC5\u9884\u89C8\u8FD9\u4E00\u6BB5\u6B63\u6587\u53CA\u524D10\u5F20\u8868\u3001\u6BCF\u8868\u524D50\u884C\uFF1B\u5B8C\u6574\u5185\u5BB9\u8BF7\u4E0B\u8F7D\u539F\u4EF6\u3002"));
      } else body.append(make("p", "\u8BE5\u683C\u5F0F\u6682\u4E0D\u652F\u6301\u6D4F\u89C8\u5668\u9884\u89C8\uFF0C\u8BF7\u4E0B\u8F7D\u539F\u4EF6\u67E5\u770B\u3002"));
    } catch (error) {
      if (ticket !== generation || !dialog.isConnected) return;
      const message = make("p", error.message || "\u539F\u4EF6\u8BFB\u53D6\u5931\u8D25");
      message.setAttribute("role", "alert");
      body.replaceChildren(message, button("\u91CD\u8BD5", () => render(options)));
    }
  }
  return { dialog: embedded ? void 0 : dialog, element: dialog, destroy, ready: render() };
}

// packages/dsh-ui/file-input-runner.js
var escape = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
function mountFileInputRunner(element, context, definition) {
  const { client } = context;
  let method = context.methodId || null;
  let file = context.initialDraft?.file || null, results = context.initialDraft?.results || {}, state = null, status = null, busy = false, alive = true, sequence = 0, error = "", notice = "", controller = null, action = context.initialDraft?.action || definition.action, path = context.initialDraft?.path || "", content = context.initialDraft?.content || "", toFormat = context.initialDraft?.toFormat || "txt", preview = "";
  if (file?.type?.startsWith("image/")) preview = URL.createObjectURL(file);
  const owner = [context.identity?.tenant_id, context.identity?.account_id].join(":");
  const editable = (context.identity?.permissions || []).includes("platform:admin");
  const explicitMethod = editable && Boolean(context.methodId);
  const invocationReady = () => typeof status?.invocation_ready === "boolean" ? status.invocation_ready : status?.state === "ready";
  const methodLabel = () => definition.methods.find((m) => m.id === method)?.label || method || "\u6B63\u5728\u8BFB\u53D6\u9ED8\u8BA4\u65B9\u6CD5";
  const css2 = `.dsh-file-runner{font:inherit;color:var(--ink);min-width:0}.dsh-file-runner .runner-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:18px}.dsh-file-runner article{border:1px solid var(--border);border-radius:9px;padding:20px;background:var(--card);min-width:0}.dsh-file-runner h3{font-size:16px;font-weight:600;margin:0 0 8px}.dsh-file-runner p{font-size:12px;color:var(--ink-3);line-height:1.8}.dsh-file-runner .runner-picker{padding:18px;border:1px dashed var(--border);border-radius:8px;display:flex;align-items:center;gap:12px;margin:18px 0;flex-wrap:wrap}.dsh-file-runner .runner-picker span{overflow-wrap:anywhere}.dsh-file-runner .runner-actions{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}.dsh-file-runner pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.8 inherit;max-height:480px;overflow:auto;background:var(--bg);padding:14px;border-radius:7px}.dsh-file-runner summary{cursor:pointer}.dsh-file-runner .runner-error{color:var(--danger);padding:10px 0}@media(max-width:700px){.dsh-file-runner .runner-grid{grid-template-columns:1fr}}`;
  function render() {
    return typeof context.preserveView === "function" ? context.preserveView(JSON.stringify([method, action]), renderContent) : renderContent();
  }
  function renderContent() {
    if (!alive) return;
    const unavailable = !state ? "\u6B63\u5728\u8BFB\u53D6\u914D\u7F6E" : state.available === false ? "\u914D\u7F6E\u670D\u52A1\u672A\u63A5\u5165" : !invocationReady() ? "\u63D2\u4EF6\u5C1A\u672A\u5C31\u7EEA" : !state.config.enabled ? "\u672C\u79DF\u6237\u672A\u542F\u7528" : state.config[method + "_enabled"] !== true ? "\u5F53\u524D\u65B9\u6CD5\u672A\u542F\u7528" : "";
    const r = results[method];
    element.innerHTML = `<style>${css2}</style><section class="dsh-file-runner"><div class="runner-grid"><article><h3>${escape(definition.title)} \xB7 ${escape(methodLabel())}</h3><p>\u6B64\u5904\u6267\u884C\u4E13\u4E1A\u5904\u7406\uFF0C\u65B9\u6CD5\u5F00\u5173\u548C\u65E5\u5E38\u9ED8\u8BA4\u7EDF\u4E00\u5728\u6CBB\u7406\u6982\u89C8\u914D\u7F6E\u3002</p><p>\u88C5\u8F7D ${escape(status?.version || "\u672A\u8BFB\u53D6")} \xB7 \u914D\u7F6E ${state ? "r" + state.revision : "\u672A\u8BFB\u53D6"}</p>${error ? `<div role="alert" class="runner-error">${escape(error)}</div>` : ""}${notice ? `<p role="status">${escape(notice)}</p>` : ""}${definition.actions ? `<label>\u5904\u7406\u52A8\u4F5C<select aria-label="\u5904\u7406\u52A8\u4F5C" data-field="action">${definition.actions.map((a) => `<option value="${escape(a.id)}" ${a.id === action ? "selected" : ""}>${escape(a.label)}</option>`).join("")}</select></label>` : ""}<div class="runner-picker"><button class="btn" data-action="pick" ${busy ? "disabled" : ""}>\u9009\u62E9\u6587\u4EF6</button><span>${escape(file?.name || "\u5C1A\u672A\u9009\u62E9\u6587\u4EF6")}</span><input type="file" aria-label="\u5904\u7406\u6587\u4EF6" hidden accept="${escape(definition.accept)}"/></div>${file ? '<button class="btn sm" data-action="remove">\u79FB\u9664\u6587\u4EF6</button>' : ""}${preview ? `<img alt="\u6587\u4EF6\u9884\u89C8" src="${escape(preview)}" style="max-width:100%;max-height:220px;object-fit:contain"/>` : ""}<details ${action !== definition.action ? "open" : ""}><summary>\u670D\u52A1\u5668\u8DEF\u5F84\u4E0E\u9AD8\u7EA7\u5904\u7406</summary><label>\u5DF2\u6388\u6743\u7684\u6587\u4EF6\u8DEF\u5F84<input data-field="path" aria-label="\u6587\u4EF6\u8DEF\u5F84" value="${escape(path)}" placeholder="\u4EC5\u8BBF\u95EE\u5F53\u524D\u8D26\u53F7\u6709\u6743\u9650\u7684\u6587\u4EF6"/></label>${action === "write" ? `<label>\u5199\u5165\u5185\u5BB9<textarea aria-label="\u5199\u5165\u5185\u5BB9" data-field="content">${escape(content)}</textarea></label>` : ""}${action === "convert" ? `<label>\u76EE\u6807\u683C\u5F0F<input aria-label="\u76EE\u6807\u683C\u5F0F" data-field="toFormat" value="${escape(toFormat)}"/></label>` : ""}<p>\u8DEF\u5F84\u4E0E\u5199\u5165\u6743\u9650\u7531\u670D\u52A1\u7AEF\u6838\u9A8C\u3002\u5199\u5165\u53CA\u8F6C\u6362\u53EA\u6709\u70B9\u51FB\u5F00\u59CB\u5904\u7406\u540E\u6267\u884C\u3002</p></details>${method !== "native" && action !== definition.action ? '<p role="status">\u6B64\u52A8\u4F5C\u5C5E\u4E8E\u539F\u751F\u65B9\u6CD5\uFF0C\u8BF7\u5207\u6362\u5230\u539F\u751F\u65B9\u6CD5\u3002</p>' : ""}<p>${escape(definition.formats)} \xB7 \u6700\u5927 ${definition.maxMB} MB\u3002\u6587\u4EF6\u4E0D\u4F1A\u81EA\u52A8\u52A0\u5165\u4E2A\u4EBA\u7A7A\u95F4\u3002</p><div class="runner-actions"><button class="btn primary" data-action="run" ${busy || !file && !path.trim() || unavailable || method !== "native" && action !== definition.action || file && action !== definition.action ? "disabled" : ""}>${busy ? "\u5904\u7406\u4E2D\u2026" : "\u5F00\u59CB\u5904\u7406"}</button>${busy ? '<button class="btn" data-action="cancel">\u505C\u6B62\u7B49\u5F85</button>' : ""}<button class="btn" data-action="refresh" ${busy ? "disabled" : ""}>\u5237\u65B0\u72B6\u6001</button></div>${file && action !== definition.action ? '<p role="status">\u6B64\u52A8\u4F5C\u9700\u8981\u670D\u52A1\u5668\u8DEF\u5F84\uFF0C\u8BF7\u79FB\u9664\u6587\u4EF6\u6216\u5207\u6362\u52A8\u4F5C\u3002</p>' : ""}<p role="status">${escape(unavailable || "\u4F7F\u7528\u5DF2\u4FDD\u5B58\u8BBE\u7F6E\uFF1B\u672C\u6B21\u9009\u62E9\u4E0D\u4FEE\u6539\u9ED8\u8BA4\u3002")}</p></article><article><h3>\u5904\u7406\u7ED3\u679C</h3>${r ? `<p>${escape(r.filename)} \xB7 ${escape(r.engine)} \xB7 ${r.elapsed} ms \xB7 ${escape(r.time)}</p>${r.error ? `<div role="alert" class="runner-error">${escape(r.error)}</div>` : ""}<pre>${escape(r.text || "\u672A\u8FD4\u56DE\u6587\u672C\uFF0C\u8BF7\u5C55\u5F00\u5B8C\u6574\u7ED3\u6784\u67E5\u770B")}</pre><button class="btn" data-action="download">\u4E0B\u8F7D\u5B8C\u6574\u7ED3\u679C</button><details><summary>\u7248\u672C\u4E0E\u5B8C\u6574\u7ED3\u6784</summary><pre>${escape(JSON.stringify(r, null, 2))}</pre></details>` : "<p>\u9009\u62E9\u6587\u4EF6\u5E76\u6267\u884C\u540E\uFF0C\u5C55\u793A\u5F53\u524D\u65B9\u6CD5\u7684\u5B9E\u9645\u7ED3\u679C\u3002</p>"}</article></div>${Object.entries(results).filter(([id]) => id !== method).map(([id, r2]) => `<details><summary>\u5176\u4ED6\u65B9\u6CD5\u7ED3\u679C \xB7 ${escape(id)}</summary><pre>${escape(JSON.stringify(r2, null, 2))}</pre></details>`).join("")}</section>`;
  }
  async function load() {
    const n = ++sequence;
    error = "";
    try {
      const [s, h] = await Promise.all([client.settings.get(), client.runtime.status()]);
      if (!alive || n !== sequence) return;
      state = s;
      status = h;
      method = context.methodId || s.config?.default_engine || definition.methods[0].id;
      render();
    } catch (e) {
      if (alive && n === sequence) {
        error = e.message || "\u8BFB\u53D6\u5931\u8D25";
        render();
      }
    }
  }
  async function run() {
    if (!file && !path.trim() || busy || !state) return;
    const n = ++sequence, source = file, selectedAction = action, inputPath = path;
    controller = new AbortController();
    busy = true;
    error = "";
    notice = "";
    render();
    const start = performance.now();
    try {
      const base64 = source && selectedAction === definition.action ? await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = () => reject(Error("\u65E0\u6CD5\u8BFB\u53D6\u6587\u4EF6"));
        reader.readAsDataURL(source);
      }) : null;
      if (!alive || n !== sequence) return;
      const value = await client.invoke({ action: selectedAction, ...base64 ? { filename: source.name, base64 } : { path: inputPath }, ...selectedAction === "write" ? { content } : {}, ...selectedAction === "convert" ? { to_format: toFormat } : {}, ...explicitMethod ? { engine: method } : {} }, { signal: controller.signal });
      if (!alive || n !== sequence) return;
      const result = value?.result || {};
      results[method] = { filename: source?.name || inputPath, engine: value.meta?.engine || result.engine || "\u540E\u7AEF\u672A\u63D0\u4F9B\u65B9\u6CD5\u56DE\u6267", version: status?.version, config_revision: value.meta?.configuration_receipt?.revision ?? null, elapsed: Math.round(performance.now() - start), time: (/* @__PURE__ */ new Date()).toLocaleString(), response: value, error: value.ok === true ? "" : String(value.message || value.error || "\u5904\u7406\u5931\u8D25"), text: typeof result.text === "string" ? result.text : typeof result.content === "string" ? result.content : typeof result === "string" ? result : JSON.stringify(result, null, 2) };
    } catch (e) {
      if (alive && n === sequence) error = e.message || "\u5904\u7406\u5931\u8D25";
    } finally {
      if (alive && n === sequence) {
        busy = false;
        render();
      }
    }
  }
  const click = (e) => {
    const button = e.target.closest("[data-action]");
    if (!button) return;
    switch (button.dataset.action) {
      case "pick":
        element.querySelector("input[type=file]")?.click();
        break;
      case "remove":
        if (preview) URL.revokeObjectURL(preview);
        preview = "";
        sequence++;
        controller?.abort();
        busy = false;
        file = null;
        results = {};
        render();
        break;
      case "run":
        void run();
        break;
      case "cancel":
        sequence++;
        controller?.abort();
        busy = false;
        notice = "\u5DF2\u505C\u6B62\u7B49\u5F85\uFF0C\u4E0D\u663E\u793A\u8FDF\u5230\u7ED3\u679C\u3002";
        render();
        break;
      case "refresh":
        void load();
        break;
      case "download": {
        const blob = new Blob([JSON.stringify(results[method], null, 2)], { type: "application/json" }), url = URL.createObjectURL(blob), a = document.createElement("a");
        a.href = url;
        a.download = (file?.name || definition.title) + "." + method + ".json";
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 0);
        break;
      }
    }
  };
  const changed = (e) => {
    if (e.target.type !== "file") return;
    const value = e.target.files?.[0];
    error = "";
    if (preview) URL.revokeObjectURL(preview);
    preview = "";
    file = null;
    path = "";
    results = {};
    if (value) {
      const ext = "." + value.name.split(".").pop().toLowerCase();
      if (!definition.accept.split(",").includes(ext)) error = "\u6587\u4EF6\u7C7B\u578B\u4E0D\u652F\u6301";
      else if (value.size > definition.maxMB * 1024 * 1024) error = "\u6587\u4EF6\u8D85\u8FC7 " + definition.maxMB + " MB";
      else {
        file = value;
        if (value.type.startsWith("image/")) preview = URL.createObjectURL(value);
      }
    }
    render();
  };
  const input = (e) => {
    const field = e.target.dataset.field;
    if (field === "path") {
      path = e.target.value;
      if (file) {
        file = null;
        if (preview) URL.revokeObjectURL(preview);
        preview = "";
      }
    }
    if (field === "content") content = e.target.value;
    if (field === "toFormat") toFormat = e.target.value;
    const runButton = element.querySelector("[data-action=run]");
    if (runButton) runButton.disabled = busy || !file && !path.trim() || !state || !invocationReady() || !state.config.enabled || state.config[method + "_enabled"] !== true || method !== "native" && action !== definition.action || file && action !== definition.action;
  };
  const select = (e) => {
    if (e.target.dataset.field === "action") {
      action = e.target.value;
      error = "";
      render();
    }
  };
  element.addEventListener("input", input);
  element.addEventListener("change", select);
  element.addEventListener("click", click);
  element.addEventListener("change", changed);
  render();
  void load();
  return { getDraft: () => ({ owner, file, results, action, path, content, toFormat }), destroy() {
    alive = false;
    sequence++;
    controller?.abort();
    if (preview) URL.revokeObjectURL(preview);
    element.removeEventListener("input", input);
    element.removeEventListener("change", select);
    element.removeEventListener("click", click);
    element.removeEventListener("change", changed);
    element.replaceChildren();
  } };
}

// plugins/development_assets/ui/public-demos.mjs
var SAMPLE = "\u6F14\u793A\u6587\u5B57\uFF1A<script>\u4E0D\u53EF\u6267\u884C<\/script>";
function mountPublicDemo(type, stage) {
  let alive = true, dispose = () => {
  };
  stage.replaceChildren();
  const note = document.createElement("p");
  note.className = "da-copy";
  note.textContent = "\u539F\u516C\u5171\u63A7\u4EF6\u6F14\u793A \xB7 \u5408\u6210\u6587\u4EF6\u4E0E\u56DE\u6267 \xB7 \u4E0D\u8C03\u7528\u4E1A\u52A1\uFF0C\u4E0D\u9A8C\u8BC1\u8EAB\u4EFD\u3001\u6743\u9650\u6216\u771F\u5B9E\u6D88\u8D39\u8005\u3002";
  const controls = document.createElement("div");
  controls.className = "da-demo-controls";
  const host = document.createElement("div");
  host.className = "da-demo";
  stage.append(note, controls, host);
  const button = (label, action) => {
    const node = document.createElement("button");
    node.type = "button";
    node.textContent = label;
    node.onclick = () => {
      if (alive) action();
    };
    controls.append(node);
    return node;
  };
  if (type === "file-preview") {
    let viewer, failNext = false;
    const urls = /* @__PURE__ */ new Set();
    const open = () => {
      viewer?.destroy();
      viewer = openFilePreview(host, { title: "\u5408\u6210TXT\u9884\u89C8 \xB7 \u975E\u4E1A\u52A1\u539F\u4EF6", load: async () => {
        if (failNext) {
          failNext = false;
          throw Error("\u6F14\u793A\u8BFB\u53D6\u5931\u8D25\uFF1B\u70B9\u51FB\u91CD\u8BD5\uFF0C\u4E0D\u8BBF\u95EE\u4E1A\u52A1\u6765\u6E90\u3002");
        }
        return { kind: "text", filename: "synthetic-demo.txt", text: SAMPLE, representation: "\u5408\u6210\u6587\u5B57\u6837\u672C" };
      }, download: () => {
        const url = URL.createObjectURL(new Blob([SAMPLE], { type: "text/plain;charset=utf-8" }));
        urls.add(url);
        const link = document.createElement("a");
        link.href = url;
        link.download = "synthetic-demo.txt";
        link.click();
        setTimeout(() => {
          URL.revokeObjectURL(url);
          urls.delete(url);
        }, 0);
      } });
    };
    button("\u6253\u5F00\u5408\u6210\u6587\u5B57\u9884\u89C8", open);
    button("\u6A21\u62DF\u8BFB\u53D6\u5931\u8D25", () => {
      failNext = true;
      open();
    });
    const limit = document.createElement("p");
    limit.className = "da-foot";
    limit.textContent = "\u6B64\u5904\u53EA\u6F14\u793A\u5408\u6210\u6587\u5B57\u9884\u89C8\u3001\u5931\u8D25\u91CD\u8BD5\u548C\u4E0B\u8F7D\uFF1BPDF\u9010\u9875\u4E0EOffice\u539F\u4EF6\u4E1A\u52A1\u8BFB\u53D6\u4ECD\u987B\u6CBF\u539F\u6D88\u8D39\u8005\u9A8C\u8BC1\u3002";
    host.append(limit);
    dispose = () => {
      viewer?.destroy();
      for (const url of urls) URL.revokeObjectURL(url);
      urls.clear();
    };
  } else if (type === "file-input-runner") {
    let runner, slow = false, fail2 = false;
    const timers = /* @__PURE__ */ new Set();
    const mount = (file) => {
      runner?.destroy();
      const client = { settings: { get: async () => ({ revision: 0, available: true, config: { enabled: true, default_engine: "native", native_enabled: true } }) }, runtime: { status: async () => ({ state: "ready", version: "synthetic-demo" }) }, invoke: async (payload) => {
        if (payload.path) throw Error("\u6F14\u793A\u4E0D\u8BBF\u95EE\u670D\u52A1\u5668\u8DEF\u5F84\uFF1B\u8BF7\u4F7F\u7528\u5408\u6210TXT\u6837\u672C\u3002");
        if (slow) await new Promise((resolve) => {
          const timer = setTimeout(() => {
            timers.delete(timer);
            resolve();
          }, 1e3);
          timers.add(timer);
        });
        return fail2 ? { ok: false, error: "\u6F14\u793A\u5931\u8D25\uFF1B\u6CA1\u6709\u4E1A\u52A1\u5904\u7406\u3002" } : { ok: true, result: { text: "\u5408\u6210\u56DE\u6267\uFF1A\u6837\u672C\u6587\u5B57\u5DF2\u5C55\u793A\uFF1B\u6CA1\u6709\u4E1A\u52A1\u5904\u7406\u3002" }, meta: { engine: "synthetic-native", configuration_receipt: { revision: 0 } } };
      } };
      runner = mountFileInputRunner(host, { client, identity: { tenant_id: "synthetic-demo", account_id: "synthetic-demo", permissions: [] }, initialDraft: file ? { file } : void 0 }, { title: "\u5408\u6210\u6587\u4EF6\u63A7\u4EF6\u6F14\u793A", action: "read", methods: [{ id: "native", label: "\u5408\u6210\u539F\u751F\u65B9\u6CD5" }], accept: ".txt", formats: "\u5408\u6210TXT\u6837\u672C\uFF1B\u9009\u62E9\u7684\u672C\u5730\u6587\u4EF6\u4E0D\u4F1A\u4E0A\u4F20\u670D\u52A1", maxMB: 1 });
    };
    button("\u4F7F\u7528\u5408\u6210TXT\u6837\u672C", () => mount(new File(["\u5408\u6210\u6837\u672C\u6587\u5B57"], "synthetic-demo.txt", { type: "text/plain" })));
    const delay = button("\u6A21\u62DF\u6162\u56DE\u6267", () => {
      slow = !slow;
      delay.setAttribute("aria-pressed", String(slow));
    });
    delay.setAttribute("aria-pressed", "false");
    const failure = button("\u6A21\u62DF\u5904\u7406\u5931\u8D25", () => {
      fail2 = !fail2;
      failure.setAttribute("aria-pressed", String(fail2));
    });
    failure.setAttribute("aria-pressed", "false");
    mount();
    dispose = () => {
      runner?.destroy();
      for (const timer of timers) clearTimeout(timer);
      timers.clear();
    };
  } else if (type === "react") {
    host.textContent = "\u6B63\u5728\u88C5\u914D\u539FReact\u516C\u5171\u63A7\u4EF6\u2026";
    import("./public-demo/react-demo-6M3EWDBB.js").then(({ mountReactDemo }) => {
      if (alive) dispose = mountReactDemo(host);
    }).catch(() => {
      if (alive) host.textContent = "React\u516C\u5171\u4F9D\u8D56\u6216\u63A7\u4EF6\u88C5\u914D\u5931\u8D25\uFF0C\u8BF7\u6838\u5BF9\u5DF2\u58F0\u660E\u7684peer\u53CA\u6784\u5EFA\u4EA7\u7269\u3002";
    });
  }
  return () => {
    alive = false;
    dispose();
    for (const node of controls.querySelectorAll("button")) node.onclick = null;
    stage.replaceChildren();
  };
}

// packages/dsh-ui/pagination.mjs
function pageWindow(page, totalPages) {
  const count = Math.max(1, Math.trunc(Number(totalPages) || 1)), current = Math.min(count, Math.max(1, Math.trunc(Number(page) || 1)));
  const start = Math.max(1, Math.min(current - 3, count - 6)), end = Math.min(count, start + 6);
  const selected = [.../* @__PURE__ */ new Set([1, ...Array.from({ length: end - start + 1 }, (_, i) => start + i), count])].sort((a, b) => a - b), out = [];
  for (const n of selected) {
    const last = out.at(-1);
    if (last && n - last === 2) out.push(last + 1);
    else if (last && n - last > 2) out.push("\u2026");
    out.push(n);
  }
  return out;
}
var css = `.dsh-pagination{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin:16px 0;font-family:inherit;font-size:12px;line-height:1.6;color:var(--ink-3,#68758a)}.dsh-pagination *{box-sizing:border-box}.dsh-pagination .dsh-page-controls,.dsh-pagination .dsh-page-numbers,.dsh-pagination .dsh-page-jump{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.dsh-pagination .dsh-page-controls{gap:16px}.dsh-pagination button{font:inherit;min-width:32px;height:32px;padding:4px 8px;border:1px solid var(--border,#e6eaf0);border-radius:7px;background:var(--card,#fff);color:var(--ink,#202b3d);cursor:pointer}.dsh-pagination button:disabled{opacity:.45;cursor:default}.dsh-pagination button[aria-current=page]{background:var(--accent,#4176e6);border-color:var(--accent,#4176e6);color:white;opacity:1}.dsh-pagination .dsh-page-input{font:inherit;width:54px;min-width:0;height:32px;padding:4px 6px;text-align:center;background:var(--card,#fff);color:var(--ink,#202b3d);border:1px solid var(--border,#e6eaf0);border-radius:7px;appearance:textfield}.dsh-page-input::-webkit-inner-spin-button{appearance:none}.dsh-pagination .dsh-page-jump{flex-wrap:nowrap}.dsh-pagination :focus-visible{outline:2px solid var(--accent,#4176e6);outline-offset:2px}.dsh-pagination .dsh-page-gap{padding:0 2px}.dsh-pagination .dsh-page-error{width:100%;color:var(--danger,#bf423b)}.dsh-pagination .dsh-page-error:empty{display:none}@media(max-width:650px){.dsh-pagination .dsh-page-controls{width:100%;gap:8px}.dsh-pagination .dsh-page-numbers{gap:4px}.dsh-pagination .dsh-page-jump{margin-left:auto}}`;
function createPagination({ total = 0, page = 1, pageSize = 20, onPage, onError, position = "bottom" } = {}) {
  const count = Math.max(1, Math.ceil(Math.max(0, Number(total) || 0) / Math.max(1, Number(pageSize) || 20)));
  page = Math.min(count, Math.max(1, Math.trunc(Number(page) || 1)));
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== void 0) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  const root = el("nav", void 0, "dsh-pagination"), top = position === "top", suffix = top ? "\uFF08\u9876\u90E8\uFF09" : "";
  root.setAttribute("aria-label", top ? "\u7ED3\u679C\u9876\u90E8\u7FFB\u9875" : "\u7ED3\u679C\u5E95\u90E8\u7FFB\u9875");
  root.append(el("style", css), el("span", top ? `\u7B2C ${page} / ${count} \u9875 \xB7 \u5171 ${total} \u6761` : `\u5171 ${total} \u6761 \xB7 \u7B2C ${page} / ${count} \u9875`));
  const controls = el("div", void 0, "dsh-page-controls"), numbers = el("div", void 0, "dsh-page-numbers"), jump = el("div", void 0, "dsh-page-jump"), error = el("div", void 0, "dsh-page-error");
  error.setAttribute("role", "alert");
  const report = (e) => {
    if (onError) onError(e);
    else error.textContent = e.message || String(e);
  };
  let busy = false;
  const go = async (n) => {
    if (busy || n === page) return;
    busy = true;
    error.textContent = "";
    const buttons = [...root.querySelectorAll("button")], states = buttons.map((b) => b.disabled);
    buttons.forEach((b) => b.disabled = true);
    root.setAttribute("aria-busy", "true");
    try {
      await onPage(n);
    } catch (e) {
      report(e);
    } finally {
      busy = false;
      root.removeAttribute("aria-busy");
      buttons.forEach((b, i) => b.disabled = states[i]);
    }
  };
  const button = (text, label, fn, disabled = false) => {
    const b = el("button", text);
    b.type = "button";
    b.setAttribute("aria-label", label + suffix);
    b.disabled = disabled;
    b.onclick = fn;
    return b;
  };
  numbers.append(button("\u2039", "\u4E0A\u4E00\u9875", () => go(page - 1), page <= 1));
  for (const n of pageWindow(page, count)) {
    if (n === "\u2026") {
      const gap = el("span", "\u2026", "dsh-page-gap");
      gap.setAttribute("aria-hidden", "true");
      numbers.append(gap);
    } else {
      const b = button(String(n), `\u7B2C ${n} \u9875`, () => go(n), n === page);
      if (n === page) b.setAttribute("aria-current", "page");
      numbers.append(b);
    }
  }
  numbers.append(button("\u203A", "\u4E0B\u4E00\u9875", () => go(page + 1), page >= count));
  const input = el("input", void 0, "dsh-page-input");
  input.type = "number";
  input.value = String(page);
  input.min = "1";
  input.max = String(count);
  input.step = "1";
  input.setAttribute("aria-label", "\u8DF3\u8F6C\u9875\u7801" + suffix);
  const submit = () => {
    const n = Number(input.value);
    if (!input.value || !Number.isInteger(n) || n < 1 || n > count) {
      report(Error(`\u8BF7\u8F93\u5165 1\u2013${count} \u4E4B\u95F4\u7684\u6574\u6570\u9875\u7801`));
      return;
    }
    return go(n);
  };
  input.onkeydown = (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      submit();
    }
  };
  jump.append(el("span", "\u524D\u5F80"), input, el("span", "\u9875"), button("\u8DF3\u8F6C", "\u8DF3\u8F6C", submit));
  controls.append(numbers, jump);
  root.append(controls, error);
  return root;
}

// packages/dsh-ui/notice.mjs
function createTransientNotice(target, { className = "", errorClassName = className, closeClassName = "", successMs = 4e3, errorMs = 6e3 } = {}) {
  let timer, destroyed = false;
  const clear = () => {
    clearTimeout(timer);
    timer = void 0;
    target.replaceChildren();
  };
  const show = (text, failed = false) => {
    if (destroyed) return;
    clear();
    target.className = failed ? errorClassName : className;
    target.setAttribute("role", failed ? "alert" : "status");
    if (!text) return;
    const message = document.createElement("span"), close = document.createElement("button");
    message.textContent = String(text);
    close.type = "button";
    close.textContent = "\xD7";
    close.className = closeClassName;
    close.setAttribute("aria-label", "\u5173\u95ED\u63D0\u793A");
    close.onclick = () => show("");
    target.append(message, close);
    timer = setTimeout(() => show(""), failed ? errorMs : successMs);
  };
  return { show, destroy() {
    destroyed = true;
    clear();
  } };
}

// plugins/development_assets/ui/model.mjs
var SNAPSHOT_FIELDS = /* @__PURE__ */ new Set(["schemaVersion", "revision", "records", "rules"]);
var RECORD_FIELDS = /* @__PURE__ */ new Set([
  "id",
  "name",
  "category",
  "summary",
  "publicEntry",
  "source",
  "verification",
  "purposeTags",
  "serviceKeys",
  "errorCodes",
  "failureModes",
  "details"
]);
var SOURCE_FIELDS = /* @__PURE__ */ new Set(["reference", "revision", "sha256"]);
var RULE_FIELDS = /* @__PURE__ */ new Set(["id", "name", "description", "source"]);
var INTERFACE_STATES = /* @__PURE__ */ new Set(["declared", "missing", "none"]);
var SHA256 = /^[0-9a-f]{64}$/;
var SNAPSHOT_UNAVAILABLE = "\u5F00\u53D1\u8D44\u4EA7\u76EE\u5F55\u6682\u4E0D\u53EF\u7528\uFF0C\u6765\u6E90\u672A\u63A5\u5165\u6216\u8D44\u6599\u65E0\u6CD5\u8BFB\u53D6\u3002";
var SnapshotValidationError = class extends TypeError {
  constructor(code, index) {
    super(index === void 0 ? code : `${code} (index=${index})`);
    this.name = "SnapshotValidationError";
    this.code = code;
    if (index !== void 0) this.index = index;
  }
};
function fail(code, index) {
  throw new SnapshotValidationError(code, index);
}
function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}
function copyJson(value, index, depth = 0, active = /* @__PURE__ */ new Set()) {
  if (depth > 40) fail("invalid_json", index);
  if (value === null || typeof value === "string" || typeof value === "boolean") return value;
  if (typeof value === "number") {
    if (!Number.isFinite(value)) fail("invalid_json", index);
    return value;
  }
  if (!Array.isArray(value) && !isPlainObject(value)) fail("invalid_json", index);
  if (active.has(value)) fail("invalid_json", index);
  active.add(value);
  try {
    if (Array.isArray(value)) return value.map((item) => copyJson(item, index, depth + 1, active));
    const copied = /* @__PURE__ */ Object.create(null);
    for (const [key, item] of Object.entries(value)) copied[key] = copyJson(item, index, depth + 1, active);
    return copied;
  } finally {
    active.delete(value);
  }
}
function exactFields(value, required, allowed = required, index) {
  if (!isPlainObject(value)) fail("invalid_object", index);
  for (const field of required) if (!Object.hasOwn(value, field)) fail("missing_field", index);
  for (const field of Object.keys(value)) if (!allowed.has(field)) fail("unknown_field", index);
}
function requiredString(value, field, index, nonempty = false) {
  const result = value[field];
  if (typeof result !== "string" || nonempty && result.length === 0) fail("invalid_field_type", index);
  return result;
}
function normalizeSource(source, index) {
  exactFields(source, SOURCE_FIELDS, SOURCE_FIELDS, index);
  const reference = requiredString(source, "reference", index, true);
  const revision = requiredString(source, "revision", index, true);
  const sha256 = requiredString(source, "sha256", index, true);
  if (!SHA256.test(sha256)) fail("invalid_source", index);
  return Object.freeze({ reference, revision, sha256 });
}
function normalizeStringArray(record, field, index) {
  const values = Object.hasOwn(record, field) ? record[field] : [];
  if (!Array.isArray(values) || values.some((value) => typeof value !== "string")) fail("invalid_field_type", index);
  return Object.freeze([...values]);
}
function deepFreeze(value) {
  if (!value || typeof value !== "object" || Object.isFrozen(value)) return value;
  for (const child of Object.values(value)) deepFreeze(child);
  return Object.freeze(value);
}
function normalizeRecord(value, index) {
  const required = /* @__PURE__ */ new Set(["id", "name", "category", "summary", "publicEntry", "source", "verification"]);
  exactFields(value, required, RECORD_FIELDS, index);
  const id = requiredString(value, "id", index, true);
  const name = requiredString(value, "name", index, true);
  const category = requiredString(value, "category", index, true);
  const summary = requiredString(value, "summary", index);
  const publicEntry = requiredString(value, "publicEntry", index);
  const source = normalizeSource(value.source, index);
  exactFields(value.verification, /* @__PURE__ */ new Set(["runtime"]), /* @__PURE__ */ new Set(["runtime"]), index);
  const verification = Object.freeze({ runtime: requiredString(value.verification, "runtime", index) });
  const detailsValue = Object.hasOwn(value, "details") ? value.details : {};
  if (!isPlainObject(detailsValue)) fail("invalid_field_type", index);
  const details = deepFreeze(copyJson(detailsValue, index));
  if (category === "\u63A5\u53E3") {
    if (typeof details.provider !== "string" || details.provider.length === 0) fail("invalid_interface_provider", index);
    if (typeof details.providerId !== "string" || details.providerId.length === 0) fail("invalid_interface_provider", index);
    if (!INTERFACE_STATES.has(details.declaration)) fail("invalid_interface_declaration", index);
    if (!Array.isArray(details.consumes) || details.consumes.some((value2) => typeof value2 !== "string")) fail("invalid_interface_consumes", index);
    for (const field of ["input", "output", "permissions"]) {
      if (Object.hasOwn(details, field) && typeof details[field] !== "string") fail("invalid_interface_detail", index);
    }
  }
  return Object.freeze({
    id,
    name,
    category,
    summary,
    publicEntry,
    source,
    verification,
    purposeTags: normalizeStringArray(value, "purposeTags", index),
    serviceKeys: normalizeStringArray(value, "serviceKeys", index),
    errorCodes: normalizeStringArray(value, "errorCodes", index),
    failureModes: normalizeStringArray(value, "failureModes", index),
    details
  });
}
function normalizeRule(value, index) {
  exactFields(value, RULE_FIELDS, RULE_FIELDS, index);
  return Object.freeze({
    id: requiredString(value, "id", index, true),
    name: requiredString(value, "name", index, true),
    description: requiredString(value, "description", index),
    source: normalizeSource(value.source, index)
  });
}
function uniqueIds(items, code) {
  const seen = /* @__PURE__ */ new Set();
  items.forEach((item, index) => {
    if (seen.has(item.id)) fail(code, index);
    seen.add(item.id);
  });
}
function validateSnapshot(value) {
  exactFields(value, SNAPSHOT_FIELDS, SNAPSHOT_FIELDS);
  if (value.schemaVersion !== 1) fail("unknown_schema_version");
  if (typeof value.revision !== "string" || !SHA256.test(value.revision)) fail("invalid_snapshot_revision");
  if (!Array.isArray(value.records) || !Array.isArray(value.rules)) fail("invalid_snapshot_collections");
  const records = value.records.map(normalizeRecord);
  const rules = value.rules.map(normalizeRule);
  uniqueIds(records, "duplicate_id");
  uniqueIds(rules, "duplicate_rule_id");
  return Object.freeze({ schemaVersion: 1, revision: value.revision, records: Object.freeze(records), rules: Object.freeze(rules) });
}
function appendSearchValues(value, output) {
  if (value === null || typeof value !== "object") {
    if (value !== null) output.push(String(value));
    return;
  }
  if (Array.isArray(value)) {
    for (const item of value) appendSearchValues(item, output);
    return;
  }
  for (const item of Object.values(value)) appendSearchValues(item, output);
}
function searchValues(record) {
  const values = [record.id, record.name, record.category, record.summary, record.publicEntry];
  values.push(...record.purposeTags || [], ...record.serviceKeys || [], ...record.errorCodes || [], ...record.failureModes || []);
  appendSearchValues(record.details || {}, values);
  return values;
}
function queryTerms(query) {
  if (typeof query !== "string") fail("invalid_query");
  return query.trim().replace(/^(我要|我想|想要|想)/, "").toLocaleLowerCase().split(/\s+/u).filter(Boolean);
}
function matchesQuery(record, terms) {
  if (!terms.length) return true;
  const haystack = searchValues(record).join("\n").toLocaleLowerCase();
  return terms.every((term) => haystack.includes(term));
}
function searchRecords(records, query = "", { category, page = 1, pageSize = 20 } = {}) {
  if (!Array.isArray(records)) fail("invalid_records");
  if (category !== void 0 && typeof category !== "string") fail("invalid_category");
  if (!Number.isSafeInteger(page) || page < 1) fail("invalid_page");
  if (!Number.isSafeInteger(pageSize) || pageSize < 1 || pageSize > 100) fail("invalid_page_size");
  const terms = queryTerms(query);
  const items = records.filter((record) => (category === void 0 || record.category === category) && matchesQuery(record, terms));
  const offset = (page - 1) * pageSize;
  return Object.freeze({ items: Object.freeze(items.slice(offset, offset + pageSize)), total: items.length, page, pageSize });
}
function filterInterfaces(records, { query = "", declaration = "all" } = {}) {
  if (!Array.isArray(records)) fail("invalid_records");
  if (!["all", ...INTERFACE_STATES].includes(declaration)) fail("invalid_interface_filter");
  const terms = queryTerms(query);
  return records.filter((record) => record.category === "\u63A5\u53E3" && (declaration === "all" || record.details.declaration === declaration) && matchesQuery(record, terms));
}
function groupInterfaceProviders(filteredRecords) {
  const groups = /* @__PURE__ */ new Map();
  for (const record of filteredRecords) {
    const providerId = record.details.providerId;
    const key = providerId || record.details.provider || record.id;
    let group = groups.get(key);
    if (!group) {
      group = { providerId: key, provider: record.details.provider || key, records: [], declaredCount: 0, dependencies: [] };
      groups.set(key, group);
    }
    group.records.push(record);
    if (record.details.declaration === "declared") group.declaredCount += 1;
    for (const dependency of record.details.consumes) if (!group.dependencies.includes(dependency)) group.dependencies.push(dependency);
  }
  return [...groups.values()].sort((a, b) => Number(b.declaredCount > 0) - Number(a.declaredCount > 0)).map((group) => Object.freeze({
    ...group,
    records: Object.freeze(group.records),
    dependencies: Object.freeze(group.dependencies)
  }));
}
function buildAiView(record) {
  if (!record || typeof record !== "object") fail("invalid_record");
  return deepFreeze(copyJson(record, 0));
}
function snapshotsDiffer(previous, next) {
  return previous?.revision !== next?.revision;
}
function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]);
}
function scopePrototypeCss(css2, instance) {
  if (typeof css2 !== "string" || instance !== null && !/^[A-Za-z0-9_-]+$/.test(String(instance))) fail("invalid_css_scope");
  let scoped = instance === null ? css2 : css2.replace(/-95(?![\w-])/g, "-95-" + String(instance));
  const root = instance === null ? "#dev-assets-95" : "#dev-assets-95-" + String(instance);
  scoped = scoped.replaceAll(root + " button,", root + " button:not(:where(.dsh-pagination button)),").replaceAll(root + " button{", root + " button:not(:where(.dsh-pagination button)){").replaceAll(root + " button:hover{", root + " button:not(:where(.dsh-pagination button)):hover{").replaceAll(root + " button:disabled{", root + " button:not(:where(.dsh-pagination button)):disabled{");
  return scoped;
}
function createSnapshotReader(loadSnapshot) {
  let generation = 0;
  let controller = null;
  let destroyed = false;
  return Object.freeze({
    async reload() {
      if (destroyed) return Object.freeze({ status: "stale" });
      const currentGeneration = ++generation;
      controller?.abort();
      controller = new AbortController();
      if (typeof loadSnapshot !== "function") return Object.freeze({ status: "unavailable", message: SNAPSHOT_UNAVAILABLE });
      try {
        const received = await loadSnapshot({ signal: controller.signal });
        const snapshot = validateSnapshot(received);
        if (destroyed || currentGeneration !== generation) return Object.freeze({ status: "stale" });
        return Object.freeze({ status: "ready", snapshot });
      } catch {
        if (destroyed || currentGeneration !== generation || controller.signal.aborted) return Object.freeze({ status: "stale" });
        return Object.freeze({ status: "unavailable", message: SNAPSHOT_UNAVAILABLE });
      }
    },
    destroy() {
      destroyed = true;
      generation += 1;
      controller?.abort();
      controller = null;
    }
  });
}
function resolveInterfaceTarget(snapshot, target) {
  const result = (value) => Object.freeze(value);
  if (target === void 0) return result({ ok: true, code: "no_interface_target" });
  if (!isPlainObject(target) || typeof target.id !== "string" || !target.id || target.revision !== void 0 && (typeof target.revision !== "string" || !SHA256.test(target.revision))) {
    return result({ ok: false, code: "invalid_interface_target" });
  }
  if (!snapshot) return result({ ok: false, code: "interface_target_unavailable" });
  if (target.revision !== void 0 && target.revision !== snapshot.revision) {
    return result({ ok: false, code: "interface_target_revision_mismatch" });
  }
  const record = snapshot.records.find((item) => item.id === target.id);
  if (!record) return result({ ok: false, code: "interface_target_missing" });
  if (record.category !== "\u63A5\u53E3") return result({ ok: false, code: "interface_target_wrong_kind" });
  return result({
    ok: true,
    code: "interface_opened",
    id: record.id,
    revision: snapshot.revision,
    providerId: record.details.providerId
  });
}

// plugins/development_assets/ui/styles.mjs
var approvedCss = '\n    #dev-assets-95{--da-bg:light-dark(#f6f7f9,#121720);--da-surface:light-dark(#fff,#1b212c);--da-ink:light-dark(#202b3d,#e7ecf4);--da-muted:light-dark(#68758a,#a2afc1);--da-border:light-dark(#e6eaf0,#2e3746);--da-accent:light-dark(#4176e6,#679efe);--da-soft:light-dark(#edf3fe,#1e3a5f);--da-warn:light-dark(#976118,#efbc73);--da-warnbg:light-dark(#fff7e9,#34291d);color:var(--da-ink);font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;position:relative;background:var(--da-bg);min-height:680px}\n    #dev-assets-95 *{box-sizing:border-box}\n    #dev-assets-95 button,#dev-assets-95 input,#dev-assets-95 textarea{font:inherit;color:inherit}\n    #dev-assets-95 button{background:var(--da-surface);border:1px solid var(--da-border);border-radius:9px;padding:7px 12px}\n    #dev-assets-95 button:hover{background:var(--da-soft)}\n    #dev-assets-95 button:disabled{opacity:.5}\n    #dev-assets-95 .da-shell{display:grid;grid-template-columns:148px minmax(0,1fr)}\n    #dev-assets-95 .da-nav{background:var(--da-surface);padding:22px 14px;border-right:1px solid var(--da-border)}\n    #dev-assets-95 .da-brand{font-size:17px;font-weight:600;padding:0 8px 22px}\n    #dev-assets-95 .da-nav p{padding:0 10px;margin:16px 0 8px;color:var(--da-muted);font-size:12px}\n    #dev-assets-95 .da-nav span{display:block;padding:9px 10px;margin-bottom:4px;border-radius:9px}\n    #dev-assets-95 .da-nav .da-active{color:var(--da-accent);background:var(--da-soft);font-weight:600}\n    #dev-assets-95 .da-main{padding:26px;min-width:0}\n    #dev-assets-95 .da-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:22px;padding-right:76px}\n    #dev-assets-95 h1{font-size:23px;line-height:1.4;margin:0 0 5px;font-weight:600}\n    #dev-assets-95 .da-muted{color:var(--da-muted)}\n    #dev-assets-95 .da-sub{margin:0;font-size:13px;color:var(--da-muted)}\n    #dev-assets-95 .da-proto{font-size:12px;color:var(--da-warn);white-space:nowrap}\n    #dev-assets-95 .da-search{display:flex;align-items:center;gap:9px;border:1px solid var(--da-border);background:var(--da-surface);border-radius:9px;padding:9px 12px;margin-bottom:14px}\n    #dev-assets-95 .da-search input{border:0;background:transparent;min-width:0;width:100%;padding:0}\n    #dev-assets-95 .da-search i{color:var(--da-muted)}\n    #dev-assets-95 .da-categories{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:20px}\n    #dev-assets-95 .da-categories button{border-color:transparent;background:transparent;padding:6px 11px}\n    #dev-assets-95 .da-categories button[aria-pressed=true]{background:var(--da-soft);color:var(--da-accent)}\n    #dev-assets-95 .da-work{display:grid;grid-template-columns:minmax(230px,.85fr) minmax(290px,1.15fr);gap:18px;align-items:start}\n    #dev-assets-95 .da-list{background:var(--da-surface);border:1px solid var(--da-border);border-radius:12px;overflow:hidden}\n    #dev-assets-95 .da-listhead{padding:12px 16px;border-bottom:1px solid var(--da-border);display:flex;justify-content:space-between;color:var(--da-muted);font-size:12px}\n    #dev-assets-95 .da-row{display:block;width:100%;text-align:left;border:0;border-bottom:1px solid var(--da-border);border-radius:0;padding:13px 16px}\n    #dev-assets-95 .da-row:last-child{border-bottom:0}\n    #dev-assets-95 .da-row[aria-pressed=true]{background:var(--da-soft);box-shadow:inset 3px 0 var(--da-accent)}\n    #dev-assets-95 .da-row strong{font-weight:600;display:block;margin-bottom:2px}\n    #dev-assets-95 .da-row .da-purpose{font-size:13px;display:block;color:var(--da-muted)}\n    #dev-assets-95 .da-row .da-origin{font-size:11px;display:flex;gap:6px;justify-content:space-between;flex-wrap:wrap;margin-top:7px;color:var(--da-muted)}\n    #dev-assets-95 .da-empty{padding:28px 16px;color:var(--da-muted);text-align:center}\n    #dev-assets-95 .da-detail{background:var(--da-surface);border:1px solid var(--da-border);border-radius:12px;min-width:0;padding:20px}\n    #dev-assets-95 .da-eyebrow{font-size:12px;color:var(--da-muted);margin-bottom:9px}\n    #dev-assets-95 h2{font-size:19px;line-height:1.4;margin:0 0 8px;font-weight:600}\n    #dev-assets-95 .da-detaildesc{color:var(--da-muted);margin:0 0 15px;font-size:13px}\n    #dev-assets-95 .da-actions{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:18px}\n    #dev-assets-95 .da-primary{background:var(--da-accent);color:var(--da-surface);border-color:var(--da-accent)}\n    #dev-assets-95 .da-primary:hover{background:var(--da-accent);filter:brightness(.94)}\n    #dev-assets-95 .da-tabs{display:flex;flex-wrap:wrap;border-bottom:1px solid var(--da-border);gap:17px;margin-bottom:17px}\n    #dev-assets-95 .da-tabs button{border:0;border-radius:0;background:transparent;padding:8px 0;color:var(--da-muted);border-bottom:2px solid transparent;font-size:13px}\n    #dev-assets-95 .da-tabs button[aria-selected=true]{border-bottom-color:var(--da-accent);color:var(--da-accent)}\n    #dev-assets-95 h3{font-size:13px;font-weight:600;margin:18px 0 6px}\n    #dev-assets-95 .da-copy{margin:0;font-size:13px}\n    #dev-assets-95 .da-steps{list-style:none;padding:0;margin:0;display:grid;gap:12px}\n    #dev-assets-95 .da-steps li{display:grid;grid-template-columns:22px 1fr;gap:8px;font-size:13px}\n    #dev-assets-95 .da-steps b{font-weight:500;color:var(--da-accent)}\n    #dev-assets-95 .da-path{overflow-wrap:anywhere;font-size:12px;color:var(--da-muted)}\n    #dev-assets-95 .da-status{display:flex;gap:7px;flex-wrap:wrap;font-size:12px;margin-top:14px;color:var(--da-warn)}\n    #dev-assets-95 .da-status span{background:var(--da-warnbg);padding:3px 7px;border-radius:5px}\n    #dev-assets-95 .da-link{color:var(--da-accent);border:0;background:transparent;padding:0;border-radius:0;text-align:left}\n    #dev-assets-95 .da-foot{margin-top:17px;font-size:12px;color:var(--da-muted)}\n    #dev-assets-95 .da-demo{background:var(--da-bg);border:1px solid var(--da-border);border-radius:9px;padding:14px;margin-top:12px}\n    #dev-assets-95 .da-demo-controls{display:flex;gap:7px;flex-wrap:wrap;margin:12px 0}\n    #dev-assets-95 .da-demo-controls button[aria-pressed=true]{background:var(--da-soft);color:var(--da-accent);border-color:var(--da-accent)}\n    #dev-assets-95 .da-notice{display:flex;align-items:center;gap:10px;background:var(--da-surface);border-left:3px solid light-dark(#34855d,#77c39e);border-radius:6px;padding:13px 12px;margin:12px 0}\n    #dev-assets-95 .da-notice[data-result=failure]{border-left-color:light-dark(#c34e48,#f0918b)}\n    #dev-assets-95 .da-notice strong{font-size:18px;color:light-dark(#34855d,#77c39e)}\n    #dev-assets-95 .da-notice[data-result=failure] strong{color:light-dark(#c34e48,#f0918b)}\n    #dev-assets-95 .da-container-demo{background:var(--da-surface);border:1px solid var(--da-border);border-radius:9px;overflow:hidden;margin-top:12px}\n    #dev-assets-95 .da-container-head{padding:14px;border-bottom:1px solid var(--da-border);display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:13px}\n    #dev-assets-95 .da-container-tabs{display:flex;gap:8px;flex-wrap:wrap;padding:10px 14px;border-bottom:1px solid var(--da-border)}\n    #dev-assets-95 .da-container-tabs button[aria-pressed=true]{background:var(--da-soft);color:var(--da-accent)}\n    #dev-assets-95 .da-slot{padding:18px 14px;font-size:13px;min-height:140px}\n    #dev-assets-95 .da-slot label{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:10px}\n    #dev-assets-95 .da-slot input[type=text]{border:1px solid var(--da-border);border-radius:7px;background:var(--da-bg);padding:7px 9px;min-width:0;width:100%}\n    #dev-assets-95 .da-slot input[type=checkbox]{accent-color:var(--da-accent)}\n    #dev-assets-95 .da-code-toggle{margin-top:16px;font-size:12px;color:var(--da-muted)}\n    #dev-assets-95 .da-code-toggle summary{margin-bottom:8px}\n    #dev-assets-95 .da-demo .da-demo-row{padding:9px 0;border-bottom:1px solid var(--da-border);font-size:13px}\n    #dev-assets-95 .da-pagination{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-top:12px;font-size:12px}\n    #dev-assets-95 .da-pagination button{padding:3px 9px;min-width:30px}\n    #dev-assets-95 .da-pagination button[aria-current=page]{color:var(--da-accent);border-color:var(--da-accent)}\n    #dev-assets-95 pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.7 ui-monospace,SFMono-Regular,monospace;margin:0}\n    #dev-assets-95 .da-pairs{display:grid;grid-template-columns:64px minmax(0,1fr);gap:10px;font-size:13px;margin:0}\n    #dev-assets-95 .da-pairs dt{color:var(--da-muted)}\n    #dev-assets-95 .da-pairs dd{margin:0;overflow-wrap:anywhere}\n    #dev-assets-95 .da-related{display:flex;gap:12px;flex-wrap:wrap;margin-top:18px}\n    #dev-assets-95 .da-modal-shade{position:absolute;inset:0;z-index:4;background:light-dark(#202b3d66,#0009);display:flex;justify-content:center;align-items:flex-start;padding:60px 20px}\n    #dev-assets-95 .da-modal{background:var(--da-surface);border-radius:12px;padding:22px;width:min(600px,100%);border:1px solid var(--da-border)}\n    #dev-assets-95 .da-modalheader{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:12px}\n    #dev-assets-95 .da-modalheader h2{margin:0}\n    #dev-assets-95 textarea{width:100%;background:var(--da-bg);border:1px solid var(--da-border);border-radius:9px;resize:vertical;min-height:280px;padding:14px;font-size:13px;line-height:1.8}\n    #dev-assets-95 .da-modalfooter{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-top:14px}\n    #dev-assets-95 .da-back{display:none;margin-bottom:14px}\n    #dev-assets-95 [hidden]{display:none!important}\n    @media(max-width:900px){#dev-assets-95 .da-shell{grid-template-columns:112px 1fr}#dev-assets-95 .da-main{padding:20px}#dev-assets-95 .da-work{gap:12px;grid-template-columns:minmax(205px,.8fr) minmax(265px,1.2fr)}#dev-assets-95 .da-detail{padding:16px}#dev-assets-95 .da-nav{padding:20px 9px}#dev-assets-95 .da-head{padding-right:0}}\n    @media(max-width:720px){#dev-assets-95 .da-shell{display:block}#dev-assets-95 .da-nav{display:none}#dev-assets-95 .da-main{padding:18px}#dev-assets-95 .da-head{align-items:start}#dev-assets-95 .da-work{display:block}#dev-assets-95:not([data-mobile-detail]) .da-detail{display:none}#dev-assets-95[data-mobile-detail] .da-list{display:none}#dev-assets-95[data-mobile-detail] .da-back{display:inline-block}#dev-assets-95 .da-modal-shade{padding:22px 10px}#dev-assets-95 .da-modal{padding:16px}#dev-assets-95 h1{font-size:21px}}\n    @media(pointer:coarse){#dev-assets-95 button{min-height:44px}#dev-assets-95 input,#dev-assets-95 textarea{font-size:16px}}\n    #dev-assets-95 .da-work{display:block}\n    #dev-assets-95 .da-modebar{display:flex;gap:7px;margin-bottom:18px;flex-wrap:wrap}\n    #dev-assets-95 .da-modebar button{border-color:transparent;background:transparent}\n    #dev-assets-95 .da-modebar button[aria-pressed=true]{background:var(--da-surface);border-color:var(--da-border);color:var(--da-accent);border-bottom:0;border-color:color-mix(in srgb,var(--border) 70%,var(--ink-3))}\n    #dev-assets-95 .da-list{background:transparent;border:0;border-radius:0;overflow:visible}\n    #dev-assets-95 .da-listhead{padding:0 0 12px;border:0;font-size:13px}\n    #dev-assets-95 #da-rows-95{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}\n    #dev-assets-95 .da-row{display:flex;flex-direction:column;border:1px solid var(--da-border);border-radius:12px;padding:0;overflow:hidden;background:var(--da-surface)}\n    #dev-assets-95 .da-row:last-child{border-bottom:1px solid var(--da-border)}\n    #dev-assets-95 .da-row[aria-pressed=true]{box-shadow:none;background:var(--da-surface)}\n    #dev-assets-95 .da-row:hover{border-color:var(--da-accent);background:var(--da-surface)}\n    #dev-assets-95 .da-tile-text{display:block;padding:13px 14px;text-align:left;flex:1;width:100%}\n    #dev-assets-95 .da-tile-text strong{font-size:14px}\n    #dev-assets-95 .da-tile-text .da-purpose{font-size:12px}\n    #dev-assets-95 .da-thumb{display:flex;flex-direction:column;justify-content:center;gap:7px;text-align:left;height:200px;flex:0 0 200px;width:100%;padding:17px;background:var(--da-bg);border-bottom:1px solid var(--da-border);font-size:11px}\n    #dev-assets-95 .da-thumb-bar{display:flex;gap:5px;align-items:center;justify-content:space-between}\n    #dev-assets-95 .da-thumb-bar span{background:var(--da-surface);padding:3px 6px;border-radius:4px;border:1px solid var(--da-border)}\n    #dev-assets-95 .da-thumb-lines{background:var(--da-surface);border:1px solid var(--da-border);border-radius:6px;padding:6px 9px}\n    #dev-assets-95 .da-thumb-line{display:flex;justify-content:space-between;border-bottom:1px solid var(--da-border);padding:5px 0}\n    #dev-assets-95 .da-thumb-line:last-child{border:0}\n    #dev-assets-95 .da-thumb-note{display:block;background:var(--da-surface);border-radius:5px;padding:8px 9px;border-left:3px solid light-dark(#34855d,#77c39e)}\n    #dev-assets-95 .da-thumb-note.da-failure{border-left-color:light-dark(#c34e48,#f0918b)}\n    #dev-assets-95 .da-flow{display:flex;flex-wrap:wrap;align-items:center;gap:7px}\n    #dev-assets-95 .da-flow span{background:var(--da-surface);border:1px solid var(--da-border);border-radius:7px;padding:7px 8px}\n    #dev-assets-95 .da-flow b{color:var(--da-muted);font-weight:400}\n    #dev-assets-95 .da-detail{padding:22px}\n    #dev-assets-95 .da-detail-layout{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(245px,1fr);gap:24px}\n    #dev-assets-95 .da-stage{min-width:0}\n    #dev-assets-95 .da-asset-note{min-width:0;border-left:1px solid var(--da-border);padding-left:22px}\n    #dev-assets-95 .da-asset-note h3{margin-top:0}\n    #dev-assets-95 .da-assembly{display:flex;gap:7px;flex-wrap:wrap;margin-top:15px}\n    #dev-assets-95 .da-assembly button{font-size:12px}\n    #dev-assets-95 .da-assembly button[aria-pressed=true]{background:var(--da-soft);border-color:var(--da-accent);color:var(--da-accent)}\n    #dev-assets-95 .da-purpose-page{display:grid;gap:16px}\n    #dev-assets-95 .da-purpose-card{background:var(--da-surface);border:1px solid var(--da-border);border-radius:12px;padding:18px}\n    #dev-assets-95 .da-purpose-card h2{font-size:16px}\n    #dev-assets-95 .da-purpose-assets{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}\n    #dev-assets-95 .da-machine{background:var(--da-surface);padding:20px;border:1px solid var(--da-border);border-radius:12px}\n    #dev-assets-95 .da-machine select{font:inherit;width:100%;background:var(--da-bg);color:var(--da-ink);border:1px solid var(--da-border);border-radius:9px;padding:9px;margin:12px 0}\n    #dev-assets-95 .da-machine pre{background:var(--da-bg);padding:16px;border-radius:9px;margin-top:14px}\n    #dev-assets-95 .da-rules{display:grid;gap:16px}\n    #dev-assets-95 .da-rule-block{background:var(--da-surface);border:1px solid var(--da-border);border-radius:12px;padding:20px}\n    #dev-assets-95 .da-rule-block h2{font-size:17px}\n    #dev-assets-95 .da-rule-list{display:grid;gap:0;margin-top:15px}\n    #dev-assets-95 .da-rule-item{padding:12px 0;border-top:1px solid var(--da-border);font-size:13px}\n    #dev-assets-95 .da-rule-item summary{display:flex;gap:12px;justify-content:space-between;align-items:center;flex-wrap:wrap}\n    #dev-assets-95 .da-rule-item summary span{color:var(--da-muted);font-size:12px}\n    #dev-assets-95 .da-rule-item .da-path{margin:9px 0 0}\n    #dev-assets-95 .da-back{display:inline-flex}\n    #dev-assets-95[data-view=home] .da-detail{display:none}\n    #dev-assets-95[data-view=detail] .da-list,#dev-assets-95[data-view=detail] .da-search,#dev-assets-95[data-view=detail] .da-categories,#dev-assets-95[data-view=detail] .da-modebar,#dev-assets-95[data-view=detail] #da-purpose-95,#dev-assets-95[data-view=detail] #da-machine-95,#dev-assets-95[data-view=detail] #da-rules-95{display:none}\n    #dev-assets-95[data-mode=rules] .da-search,#dev-assets-95[data-mode=rules] .da-categories{display:none}\n    @media(max-width:960px){#dev-assets-95 #da-rows-95{grid-template-columns:repeat(2,minmax(0,1fr))}}\n    @media(max-width:760px){#dev-assets-95 .da-detail-layout{display:block}#dev-assets-95 .da-asset-note{padding:18px 0 0;margin-top:20px;border-left:0;border-top:1px solid var(--da-border)}}\n    @media(max-width:500px){#dev-assets-95 #da-rows-95{grid-template-columns:1fr}#dev-assets-95 .da-detail{padding:16px}#dev-assets-95 .da-thumb{min-height:150px}}\n    #dev-assets-95[data-view=detail] .da-detail{display:block}\n  \n\n #dev-assets-95[data-mode=interfaces] .da-search,#dev-assets-95[data-mode=interfaces] .da-categories{display:none}\n #da-interfaces-95 .di-toolbar{display:flex;gap:12px;flex-wrap:wrap;margin:18px 0;align-items:center}\n #da-interfaces-95 input{flex:1;min-width:140px;background:var(--da-surface);border:1px solid var(--da-border);border-radius:8px;padding:10px}\n #da-interfaces-95 table{width:100%;border-collapse:collapse;text-align:left}#da-interfaces-95 th{font-weight:500;color:var(--da-muted);font-size:12px}#da-interfaces-95 td,#da-interfaces-95 th{padding:15px 8px;border-bottom:1px solid var(--da-border);vertical-align:top}\n #da-interfaces-95 .di-muted{color:var(--da-muted);font-size:12px}#da-interfaces-95 .di-id{font-family:monospace;overflow-wrap:anywhere;font-size:12px}#da-interfaces-95 h2{font-size:21px;margin:16px 0 6px}#da-interfaces-95 h3{font-size:15px;margin:24px 0 10px}#da-interfaces-95 .di-link{border:0;background:transparent;padding:0;color:var(--da-accent);font-weight:600;text-align:left}\n #da-interfaces-95 .di-info{display:grid;grid-template-columns:90px 1fr;gap:8px;margin:18px 0}#da-interfaces-95 .di-info dt{color:var(--da-muted)}#da-interfaces-95 .di-info dd{margin:0;overflow-wrap:anywhere}#da-interfaces-95 pre{padding:14px;background:var(--da-surface);white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}#da-interfaces-95 .di-status{color:var(--da-warn)}#da-interfaces-95 .di-tabs{display:flex;gap:8px;margin-top:22px;flex-wrap:wrap}#da-interfaces-95 .di-tabs [aria-selected=true]{color:var(--da-accent);border-color:var(--da-accent)}#da-interfaces-95 .di-origin{border-top:1px solid var(--da-border);padding-top:16px;margin-top:24px}\n @media(max-width:600px){#da-interfaces-95 .di-extra{display:none}#da-interfaces-95 th,#da-interfaces-95 td{padding:12px 4px}#da-interfaces-95 .di-info{grid-template-columns:70px 1fr}}\n ';
var hostedNarrowCss = `@media(max-width:500px){#dev-assets-95 .da-main{padding-top:52px}#dev-assets-95 .da-head{display:block;padding-right:0}#dev-assets-95 .da-proto{display:block;margin-top:8px;white-space:normal}}`;
var taskConsoleCss = `
#dev-assets-95{--da-bg:var(--bg,#f6f7f9);--da-surface:var(--card,#fff);--da-ink:var(--ink,#202b3d);--da-muted:var(--ink-2,#68758a);--da-border:var(--border,#e6eaf0);--da-accent:var(--accent,#4176e6);--da-soft:var(--accent-soft,#edf3fe);font-size:13px;border-radius:0;overflow:visible;container-type:inline-size;min-height:0}
#dev-assets-95 .da-main{padding:24px}
#dev-assets-95 .da-head{padding:0;margin:0 0 24px;border:0;background:transparent;gap:16px;align-items:flex-start;flex-wrap:wrap}
#dev-assets-95 .da-head>div{min-width:0}
#dev-assets-95 .da-modal{min-width:0;max-width:100%;overflow-wrap:anywhere}
#dev-assets-95 .da-crumb{display:none}
#dev-assets-95 h1{font-size:22px;font-weight:600;line-height:1.4;margin:0;overflow-wrap:anywhere}
#dev-assets-95 .da-sub{font-size:13px;line-height:1.6;margin:6px 0 0;color:var(--da-muted)}
#dev-assets-95 .da-proto{max-width:100%;font-size:12px;white-space:normal;overflow-wrap:anywhere}
#dev-assets-95 .da-modebar{margin:0;padding:0;gap:4px;border:0;background:transparent;flex-wrap:nowrap;overflow-x:auto;position:relative;z-index:1}
#dev-assets-95 .da-modebar button{flex:none;border:1px solid var(--border-soft,var(--border));border-bottom:1px solid var(--border-soft,var(--border));border-radius:7px 7px 0 0;background:color-mix(in srgb,var(--bg) 94%,var(--ink-3) 6%);padding:10px 20px;min-height:42px;font-size:13px;line-height:20px;color:var(--da-muted);white-space:nowrap}
#dev-assets-95 .da-modebar button[aria-pressed=true]{border:1px solid var(--da-border);border-bottom:0;background:var(--da-surface);color:var(--da-ink);font-weight:600;border-bottom:0;border-color:color-mix(in srgb,var(--border) 70%,var(--ink-3))}
#dev-assets-95 .da-page-body{padding:20px;border:1px solid var(--da-border);border-radius:0 10px 10px 10px;background:var(--da-surface);min-width:0;margin-top:-1px}
#dev-assets-95 #da-interfaces-95 h2{font-size:16px;margin:0 0 6px}
#dev-assets-95 .da-search{margin:0 0 12px;padding:8px 12px}
#dev-assets-95 .da-categories{margin:0 0 20px}
#dev-assets-95 .da-work{margin:0;padding:0;background:transparent;border:0;border-radius:0}
#dev-assets-95 .da-row[aria-pressed=true]{box-shadow:none}
#dev-assets-95 .da-foot{margin:16px 0 0}
@container(max-width:680px){#dev-assets-95 .da-main{padding:16px}#dev-assets-95 .da-head{display:block}#dev-assets-95 .da-head .da-proto{margin-top:8px}#dev-assets-95 .da-modebar button{padding-left:16px;padding-right:16px}#dev-assets-95 .da-page-body{padding:16px}}
`;
var prototypeCss = approvedCss + hostedNarrowCss + taskConsoleCss + "\n#da-interfaces-95 th:nth-child(3),#da-interfaces-95 td:nth-child(3),#da-interfaces-95 th:nth-child(4),#da-interfaces-95 td:nth-child(4){white-space:nowrap}#da-interfaces-95 .di-extra{overflow-wrap:anywhere}#dev-assets-95 .da-status span{min-width:0;max-width:100%;overflow-wrap:anywhere}#dev-assets-95 .da-machine pre{white-space:pre-wrap;overflow-wrap:anywhere}#dev-assets-95 .da-foot,#dev-assets-95 .da-pairs dd,#dev-assets-95 .da-rule-item p{min-width:0;overflow-wrap:anywhere}";

// plugins/development_assets/ui/index.mjs
var mountSequence = 0;
var mountedInstances = /* @__PURE__ */ new WeakMap();
var PAGE_SIZE = 8;
var MODES = ["gallery", "purpose", "interfaces", "machine", "rules"];
var CATEGORY_ORDER = ["\u754C\u9762\u7EC4\u4EF6", "\u540E\u53F0\u80FD\u529B", "\u5F00\u53D1\u89C4\u8303", "\u6D4B\u8BD5\u6750\u6599"];
var APPROVED_GALLERY = {
  "ui:pagination": ["\u5206\u9875", "\u957F\u6E05\u5355\u5206\u6210\u591A\u9875\uFF0C\u652F\u6301\u8DF3\u5230\u6307\u5B9A\u9875\u3002", "\u80FD\u7FFB\u9875\u7684\u6570\u636E\u6E05\u5355"],
  "ui:notice": ["\u64CD\u4F5C\u63D0\u793A", "\u4FDD\u5B58\u6210\u529F\u3001\u5931\u8D25\u539F\u56E0\uFF0C\u7528\u540C\u4E00\u79CD\u6837\u5F0F\u63D0\u9192\u3002", "\u6E05\u695A\u7684\u6210\u529F\u548C\u5931\u8D25\u63D0\u793A"],
  "ui:governance-container": ["\u6CBB\u7406\u9875\u9762\u5BB9\u5668", "\u65B9\u6CD5\u3001\u914D\u7F6E\u548C\u6D4B\u8BD5\u653E\u8FDB\u7EDF\u4E00\u9875\u9762\u5916\u58F3\u3002", "\u5E26\u65B9\u6CD5\u548C\u914D\u7F6E\u7684\u63D2\u4EF6\u9875\u9762"],
  "service:plugin-settings": ["\u63D2\u4EF6\u914D\u7F6E\u4FDD\u5B58", "\u4FDD\u5B58\u914D\u7F6E\uFF0C\u91CD\u65B0\u8BFB\u56DE\uFF0C\u5E76\u7531\u5B9E\u9645\u63D2\u4EF6\u4F7F\u7528\u3002", "\u914D\u7F6E\u4FDD\u5B58\u540E\u771F\u6B63\u751F\u6548"],
  "service:files-access": ["\u53EF\u4FE1\u6587\u4EF6\u8BBF\u95EE", "\u51ED\u6587\u4EF6\u6765\u6E90\u8BFB\u53D6\uFF0C\u4E0D\u80FD\u9760\u968F\u610F\u8DEF\u5F84\u53D6\u6587\u4EF6\u3002", "\u53EA\u6253\u5F00\u83B7\u51C6\u7684\u6587\u4EF6"],
  "sdk:office-reader": ["Office\u5206\u6BB5\u8BFB\u53D6", "\u8868\u683C\u6309Sheet\uFF0C\u6587\u6863\u6309\u6BB5\u6216\u9875\u8BFB\u53D6\u3002", "\u628A\u8868\u683C\u6309\u9875\u8BFB\u51FA\u6765"],
  "standard:plugin-development": ["\u63D2\u4EF6\u5F00\u53D1\u89C4\u8303", "\u77E5\u9053\u600E\u6837\u63A5\u5165\u3001\u9A8C\u8BC1\u548C\u4EA4\u4ED8\u4E00\u4E2A\u63D2\u4EF6\u3002", "\u6309\u7EDF\u4E00\u65B9\u6CD5\u5F00\u53D1\u63D2\u4EF6"],
  "test:business-regression": ["\u4E1A\u52A1\u4E3B\u7EBF\u56DE\u5F52\u6750\u6599", "\u91CD\u590D\u9A8C\u8BC1\u5F02\u5730\u5C31\u533B\u3001\u6587\u4E66\u548C\u5E74\u9650\u7B49\u6D41\u7A0B\u3002", "\u628A\u4E1A\u52A1\u6D41\u7A0B\u518D\u6D4B\u4E00\u904D"]
};
var PURPOSES = [
  {
    title: "\u505A\u4E00\u4E2A\u5E26\u914D\u7F6E\u7684\u63D2\u4EF6\u9875\u9762",
    need: "\u9875\u9762\u63D0\u4F9B\u64CD\u4F5C\u5185\u5BB9\uFF0C\u516C\u5171\u914D\u7F6E\u670D\u52A1\u8D1F\u8D23\u4FDD\u5B58\u3001\u8BFB\u56DE\u548C\u5B9E\u9645\u4F7F\u7528\u3002",
    ids: ["ui:governance-container", "service:plugin-settings"]
  },
  {
    title: "\u5C55\u793A\u5F88\u591A\u6761\u6570\u636E",
    need: "\u4E1A\u52A1\u63D0\u4F9B\u6570\u636E\uFF0C\u5206\u9875\u63A7\u4EF6\u8D1F\u8D23\u7FFB\u9875\uFF0C\u63D0\u793A\u63A7\u4EF6\u8BF4\u660E\u64CD\u4F5C\u7ED3\u679C\u3002",
    ids: ["ui:pagination", "ui:notice"]
  },
  {
    title: "\u8BFB\u53D6\u7528\u6237\u7684\u6587\u6863\u6216\u8868\u683C",
    need: "\u5148\u68C0\u67E5\u6587\u4EF6\u6743\u9650\uFF0C\u518D\u6309\u9700\u8BFB\u53D6\u6587\u6863\u6216\u8868\u683C\u5185\u5BB9\u3002",
    ids: ["service:files-access", "sdk:office-reader"]
  }
];
var APPROVED_USAGE = {
  "ui:pagination": {
    steps: [
      "\u7528\u539F\u5305\u7684\u5206\u9875\u63A7\u4EF6\uFF0C\u9875\u9762\u4E0D\u7528\u518D\u5199\u4E00\u5957\u3002",
      "\u8C03\u7528\u65B9\u63D0\u4F9B\u603B\u6761\u6570\u3001\u6BCF\u9875\u6761\u6570\u548C\u5F53\u524D\u9875\u3002",
      "\u7FFB\u9875\u56DE\u8C03\u7531\u4E1A\u52A1\u9875\u9762\u52A0\u8F7D\u4E0B\u4E00\u9875\uFF1B\u6743\u9650\u4ECD\u7531\u4E1A\u52A1\u63A5\u53E3\u68C0\u67E5\u3002"
    ],
    entry: "@dsh/ui-dom/pagination \u2192 createPagination",
    limit: "\u63A7\u4EF6\u4E0D\u8D1F\u8D23\u67E5\u8BE2\u6570\u636E\u5E93\uFF0C\u4E5F\u4E0D\u8D1F\u8D23\u51B3\u5B9A\u8C01\u80FD\u770B\u6570\u636E\u3002"
  },
  "ui:notice": {
    steps: [
      "\u590D\u7528\u539F\u5305\u63D0\u793A\u63A7\u4EF6\uFF0C\u907F\u514D\u6BCF\u9875\u5404\u753B\u5404\u7684\u3002",
      "\u64CD\u4F5C\u5B8C\u6210\u540E\u4F20\u5165\u771F\u5B9E\u7ED3\u679C\uFF0C\u5931\u8D25\u8BF4\u660E\u7528\u6237\u4E0B\u4E00\u6B65\u3002",
      "\u63D0\u793A\u4E0D\u4EE3\u66FF\u4FDD\u5B58\u6210\u529F\u7684\u670D\u52A1\u7AEF\u7ED3\u679C\u3002"
    ],
    entry: "@dsh/ui-dom/notice \u2192 createTransientNotice",
    limit: "\u6210\u529F\u3001\u5931\u8D25\u7531\u4E1A\u52A1\u5224\u65AD\uFF1B\u4E0D\u80FD\u70B9\u6309\u94AE\u5C31\u9ED8\u8BA4\u6210\u529F\u3002"
  }
};
var APPROVED_COMPOSITIONS = {
  "ui:pagination": ["ui:governance-container", "ui:pagination", "ui:notice"],
  "ui:notice": ["ui:notice"],
  "ui:governance-container": ["ui:governance-container", "service:plugin-settings"],
  "service:plugin-settings": ["service:plugin-settings", "ui:governance-container"],
  "service:files-access": ["service:files-access", "sdk:office-reader"],
  "sdk:office-reader": ["service:files-access", "sdk:office-reader"],
  "standard:plugin-development": ["standard:plugin-development"],
  "test:business-regression": ["standard:plugin-development", "test:business-regression"]
};
var PAGINATION_EXAMPLE = [
  "import { createPagination } from '@dsh/ui-dom/pagination';",
  "",
  "// onPage \u7531\u4E1A\u52A1\u9875\u9762\u63D0\u4F9B\uFF1B\u63A7\u4EF6\u4E0D\u67E5\u8BE2\u6570\u636E\uFF0C\u4E5F\u4E0D\u5224\u65AD\u6743\u9650\u3002",
  "createPagination({ total: 60, page: 1, pageSize: 20, onPage });"
].join("\n");
var BASE_HTML = [
  '<div id="dev-assets-95" data-view="home" data-mode="interfaces">',
  "<style></style>",
  '<main class="da-main">',
  '<header class="da-head"><div><div class="da-crumb">\u540E\u53F0 / FDE\u5F00\u53D1\u7BA1\u7406</div><h1>\u5F00\u53D1\u8D44\u4EA7\u76EE\u5F55</h1><p class="da-sub">\u5148\u770B\u80FD\u505A\u51FA\u4EC0\u4E48\uFF0C\u518D\u770B\u600E\u6837\u590D\u7528\u3002</p></div><span class="da-proto" data-preview-label></span></header>',
  '<div class="da-modebar" aria-label="\u6D4F\u89C8\u65B9\u5F0F">',
  '<button type="button" data-mode="gallery" aria-pressed="false">\u770B\u6548\u679C</button>',
  '<button type="button" data-mode="purpose" aria-pressed="false">\u6309\u7528\u9014\u627E</button>',
  '<button type="button" data-mode="interfaces" aria-pressed="true">\u63A5\u53E3\u76EE\u5F55</button>',
  '<button type="button" data-mode="machine" aria-pressed="false">AI\u8BFB\u53D6</button>',
  '<button type="button" data-mode="rules" aria-pressed="false">\u89C4\u8303</button></div>',
  '<div class="da-page-body">',
  '<label class="da-search"><i aria-hidden="true">\u2315</i><input id="da-search-95" aria-label="\u641C\u7D22\u5F00\u53D1\u8D44\u4EA7" placeholder="\u4F60\u60F3\u505A\u4EC0\u4E48\uFF1F\u4F8B\u5982\uFF1A\u6570\u636E\u6E05\u5355\u3001\u4FDD\u5B58\u914D\u7F6E\u3001\u8BFB\u53D6\u6587\u4EF6"></label>',
  '<div class="da-categories" id="da-categories-95" aria-label="\u8D44\u4EA7\u5206\u7C7B"></div>',
  '<div class="da-work">',
  '<section class="da-list" id="da-gallery-95" aria-label="\u8D44\u4EA7\u6548\u679C\u5C55\u5385"><div class="da-listhead"><span>\u70B9\u4E00\u4E2A\u6548\u679C\uFF0C\u6253\u5F00\u5B8C\u6574\u8D44\u6599</span><span id="da-count-95"></span></div><div id="da-rows-95"></div><div id="da-gallery-page-95"></div></section>',
  '<section class="da-purpose-page" id="da-purpose-95" aria-label="\u6309\u7528\u9014\u67E5\u627E" hidden></section>',
  '<section id="da-interfaces-95" aria-label="\u63A5\u53E3\u76EE\u5F55" hidden>',
  '<div id="di-list-95"><h2>\u63A5\u53E3\u63D0\u4F9B\u8005</h2><p class="da-copy da-muted">\u5148\u9009\u63D2\u4EF6\u6216\u670D\u52A1\uFF0C\u518D\u770B\u5B83\u63D0\u4F9B\u7684\u63A5\u53E3\u3002</p>',
  '<div class="di-toolbar"><input id="di-search-95" aria-label="\u641C\u7D22\u63A5\u53E3" placeholder="\u7528\u9014\u3001\u63D2\u4EF6\u540D\u79F0\u6216\u63A5\u53E3\u6807\u8BC6"><label>\u58F0\u660E\u72B6\u6001 <select id="di-filter-95" aria-label="\u7B5B\u9009\u63A5\u53E3\u72B6\u6001"><option value="all">\u5168\u90E8</option><option value="declared">\u6E90\u7801\u5DF2\u58F0\u660E</option><option value="missing">\u7F3A\u5C11\u58F0\u660E</option><option value="none">\u63D0\u4F9B\u58F0\u660E\u4E3A\u7A7A</option></select></label></div>',
  '<p class="di-muted">\u8FD0\u884C\u72B6\u6001\u548C\u53C2\u6570\u6CBF\u6765\u6E90\u8D44\u6599\u5C55\u793A\uFF1B\u672C\u9875\u4E0D\u6267\u884C\u63A5\u53E3\u8BF7\u6C42\u3002</p>',
  '<table aria-label="\u63A5\u53E3\u6E05\u5355"><thead><tr><th>\u63D0\u4F9B\u8005</th><th class="di-extra">\u80FD\u505A\u4EC0\u4E48</th><th>\u5DF2\u58F0\u660E\u63A5\u53E3</th><th>\u67E5\u770B</th></tr></thead><tbody id="di-rows-95"></tbody></table><p id="di-count-95" class="di-muted"></p></div>',
  '<div id="di-provider-95" hidden><button type="button" id="di-provider-back-95">\u2190 \u6240\u6709\u63D0\u4F9B\u8005</button><h2 id="di-provider-name-95"></h2><p id="di-provider-summary-95"></p><h3>\u63D0\u4F9B\u7684\u63A5\u53E3</h3><div id="di-provider-interfaces-95"></div><h3>\u4F7F\u7528\u522B\u4EBA\u7684\u80FD\u529B</h3><p id="di-provider-consumes-95" class="di-id"></p><p class="di-muted">\u4F9D\u8D56\u5355\u72EC\u5217\u51FA\uFF0C\u4E0D\u8BA1\u5165\u63D0\u4F9B\u63A5\u53E3\u6570\u91CF\u3002</p></div>',
  '<div id="di-detail-95" hidden><button type="button" id="di-back-95" class="cursor-interaction">\u2190 \u8FD4\u56DE\u63D0\u4F9B\u8005</button><h2 id="di-name-95"></h2><p id="di-summary-95" class="da-copy da-muted"></p><div id="di-facts-95"></div>',
  '<div class="di-tabs" role="tablist" aria-label="\u63A5\u53E3\u8D44\u6599"><button type="button" id="di-tab-human-95" data-di-tab="human" aria-controls="di-panel-95" role="tab" aria-selected="true">\u600E\u6837\u8C03\u7528</button><button type="button" id="di-tab-source-95" data-di-tab="source" aria-controls="di-panel-95" role="tab" aria-selected="false">\u6765\u6E90\u4E0E\u6D88\u8D39\u8005</button><button type="button" id="di-tab-ai-95" data-di-tab="ai" aria-controls="di-panel-95" role="tab" aria-selected="false">AI\u8BFB\u53D6</button></div>',
  '<div id="di-panel-95" role="tabpanel" aria-labelledby="di-tab-human-95"></div><div class="di-origin"><button type="button" id="di-governance-95">\u67E5\u770B\u6CBB\u7406\u4E0E\u63A5\u7EBF\u6458\u8981</button><span class="di-muted">\u3000\u53EA\u663E\u793A\u6765\u6E90\u6295\u5F71\uFF0C\u4E0D\u5728\u8FD9\u91CC\u4FEE\u6539\u63A5\u7EBF</span><div id="di-governance-summary-95" hidden></div></div></div>',
  '<p id="di-message-95" role="status" class="di-muted"></p></section>',
  '<section class="da-machine" id="da-machine-95" aria-label="\u540C\u6E90AI\u7ED3\u6784\u5316\u8D44\u6599" hidden></section>',
  '<section class="da-rules" id="da-rules-95" aria-label="\u5F00\u53D1\u89C4\u8303\u7D22\u5F15" hidden></section>',
  '<article class="da-detail" id="da-detail-95" aria-label="\u8D44\u4EA7\u8BE6\u60C5" hidden><button class="da-back" type="button" id="da-back-95">\u2190 \u8FD4\u56DE\u770B\u6548\u679C</button>',
  '<div class="da-eyebrow" id="da-kind-95"></div><h2 id="da-title-95"></h2><p class="da-detaildesc" id="da-description-95"></p>',
  '<div class="da-actions"><button type="button" class="da-primary" id="da-ai-95">\u4EA4\u7ED9AI\u5F15\u7528</button><button type="button" id="da-preview-95">\u770BAI\u6570\u636E</button></div>',
  '<div class="da-detail-layout"><section class="da-stage" aria-label="\u6765\u6E90\u4E0E\u7EC4\u6210"><div id="da-stage-95"></div><h3 id="da-assembly-title-95">\u7EC4\u5408\u5EFA\u8BAE</h3><div class="da-assembly" id="da-assembly-95"></div><p class="da-foot" id="da-assembly-note-95">\u7EC4\u5408\u5EFA\u8BAE\u4E0D\u4EE3\u8868\u6765\u6E90\u58F0\u660E\u6216\u5B9E\u9645\u8FD0\u884C\u63A5\u7EBF\u3002</p></section>',
  '<aside class="da-asset-note"><h3>\u5F53\u524D\u9009\u4E2D\u7684\u8D44\u4EA7</h3><strong id="da-asset-name-95"></strong><div class="da-tabs" role="tablist" aria-label="\u8D44\u4EA7\u8BE6\u60C5\u5185\u5BB9"><button type="button" id="da-tab-use-95" role="tab" data-tab="use" aria-controls="da-panel-95" aria-selected="true">\u600E\u4E48\u7528</button><button type="button" id="da-tab-source-95" role="tab" data-tab="source" aria-controls="da-panel-95" aria-selected="false">\u6765\u6E90\u4E0E\u5F71\u54CD</button></div><div id="da-panel-95" role="tabpanel" aria-labelledby="da-tab-use-95"></div><div class="da-status" id="da-status-95"></div><p class="da-foot">\u4EBA\u548CAI\u8BFB\u53D6\u540C\u4E00\u6761\u6765\u6E90\u8D44\u6599\u3002</p></aside></div></article>',
  '</div><p class="da-foot" id="da-summary-95" aria-live="polite"></p></div></main>',
  '<div class="da-modal-shade" id="da-modal-shade-95" hidden><section class="da-modal" role="dialog" aria-modal="true" aria-labelledby="da-modal-title-95"><div class="da-modalheader"><h2 id="da-modal-title-95">\u6765\u6E90\u8D44\u6599</h2><button type="button" id="da-close-95" aria-label="\u5173\u95ED\u5F39\u7A97">\u5173\u95ED</button></div><div id="da-modal-body-95"></div><div class="da-modalfooter"><button type="button" class="da-primary" id="da-copy-95">\u590D\u5236\u5185\u5BB9</button><span class="da-muted" id="da-copy-result-95" aria-live="polite"></span></div></section></div>',
  "</div>"
].join("");
var esc = escapeHtml;
var by = (root, name, suffix) => root.querySelector("#" + name + "-95-" + suffix);
var displayName = (record) => APPROVED_GALLERY[record.id]?.[0] || record.name;
var displayEffect = (record) => APPROVED_GALLERY[record.id]?.[1] || record.summary;
var displayTitle = (record) => APPROVED_GALLERY[record.id]?.[2] || displayName(record);
var matchesGalleryQuery = (record, query) => {
  if (searchRecords([record], query).total) return true;
  const normalized = String(query || "").trim().replace(/^(我要|我想|想要|想)/, "").toLocaleLowerCase();
  if (!normalized) return true;
  const terms = normalized.split(/\s+/u).filter(Boolean);
  const aliases = (APPROVED_GALLERY[record.id] || []).join("\n").toLocaleLowerCase();
  return terms.every((term) => aliases.includes(term));
};
var listHtml = (values) => Array.isArray(values) && values.length ? values.map((value) => "<li>" + esc(value) + "</li>").join("") : '<li class="da-muted">\u6765\u6E90\u8D44\u6599\u672A\u63D0\u4F9B</li>';
function consumerListHtml(values, record) {
  if (!Array.isArray(values) || !values.length) return '<li class="da-muted">\u6765\u6E90\u8D44\u6599\u672A\u63D0\u4F9B\u6D88\u8D39\u8005\u6E05\u5355</li>';
  return values.map((consumer, index) => {
    if (typeof consumer === "string") return "<li>" + esc(consumer) + "</li>";
    if (!consumer || typeof consumer !== "object" || Array.isArray(consumer)) return "<li>" + esc(JSON.stringify(consumer)) + "</li>";
    const file = typeof consumer.file === "string" ? consumer.file : "";
    const parts = [file, consumer.symbol, consumer.note].filter((value) => typeof value === "string" && value.length);
    const label = parts.join(" \xB7 ") || JSON.stringify(consumer);
    return "<li>" + (file ? '<button type="button" class="di-link" style="display:block;width:100%;max-width:100%;white-space:normal;overflow-wrap:anywhere;text-align:left" data-open-consumer="' + index + '" data-record-id="' + esc(record.id) + '">' + esc(label) + "</button>" : esc(label)) + "</li>";
  }).join("");
}
var jsonText = (value) => JSON.stringify(value, null, 2);
var displayedRuntime = (record) => record.verification.runtime;
var sourcePath = (record) => record.source.reference;
var categoryLabels = (records) => {
  const present = new Set(records.map((record) => record.category).filter((category) => category !== "\u63A5\u53E3"));
  return [...CATEGORY_ORDER.filter((category) => present.has(category)), ...[...present].filter((category) => !CATEGORY_ORDER.includes(category)).sort()];
};
var interfaceSource = (record) => record.details.governanceReference || record.publicEntry || record.source.reference;
function publicDemoType(record) {
  const source = record.source.reference;
  const entry = record.publicEntry;
  if (source.endsWith("/pagination.mjs") || entry.includes("@dsh/ui-dom/pagination")) return "pagination";
  if (source.endsWith("/notice.mjs") || entry.includes("@dsh/ui-dom/notice")) return "notice";
  if (source.endsWith("/file-preview.mjs") || entry === "@dsh/ui-dom/file-preview") return "file-preview";
  if (source.endsWith("/file-input-runner.js") || entry === "@dsh/ui-dom/file-input-runner") return "file-input-runner";
  if (source.endsWith("/react.tsx") || entry === "@dsh/ui-dom/react") return "react";
  return "";
}
function thumbnailHtml(record, origin) {
  const status = "";
  const rows = ["\u9879\u76EE\u7532", "\u9879\u76EE\u4E59", "\u9879\u76EE\u4E19"].map((label) => '<span class="da-thumb-line"><span>' + label + "</span><span>\u67E5\u770B \xB7 \u793A\u610F</span></span>").join("");
  switch (record.id) {
    case "ui:pagination":
      return '<span class="da-thumb-bar"><b>\u6570\u636E\u6E05\u5355 \xB7 \u793A\u610F</b><span>\u7B5B\u9009 \xB7 \u793A\u610F</span></span><span class="da-thumb-lines">' + rows + '</span><span class="da-thumb-bar"><span>\u5171 9 \u6761 \xB7 \u793A\u610F</span><span>\u2039\u30001\u30002\u30003\u3000\u203A</span></span>' + status;
    case "ui:notice":
      return '<span class="da-thumb-note">\u2713\u3000\u6210\u529F\u72B6\u6001 \xB7 \u793A\u610F</span><span class="da-thumb-note da-failure">!\u3000\u5931\u8D25\u72B6\u6001 \xB7 \u793A\u610F</span>' + status;
    case "ui:governance-container":
      return '<span class="da-thumb-bar"><b>\u63D2\u4EF6\u4E13\u4E1A\u540E\u53F0 \xB7 \u793A\u610F</b><span>\u6CBB\u7406\u6982\u89C8</span></span><span class="da-thumb-bar"><span>\u65B9\u6CD5</span><span>\u914D\u7F6E</span><span>\u6D4B\u8BD5</span></span><span class="da-thumb-lines"><span class="da-thumb-line">\u63D2\u4EF6\u81EA\u6709\u5185\u5BB9 \xB7 \u793A\u610F</span><span class="da-thumb-line">\u516C\u5F00\u88C5\u914D\u5F85\u6838\u5BF9</span></span>' + status;
    case "service:plugin-settings":
      return '<span class="da-thumb-lines"><span class="da-thumb-line">\u914D\u7F6E \xB7 \u793A\u610F</span></span><span class="da-flow"><span>\u4FDD\u5B58 \xB7 \u793A\u610F</span><b>\u2192</b><span>\u8BFB\u56DE \xB7 \u793A\u610F</span><b>\u2192</b><span>\u5B9E\u9645\u4F7F\u7528 \xB7 \u793A\u610F</span></span>' + status;
    case "service:files-access":
      return '<span class="da-flow"><span>\u83B7\u6743\u6587\u4EF6 \xB7 \u793A\u610F</span><b>\u2192</b><span>\u6743\u9650\u6838\u5BF9</span></span><span class="da-thumb-note">\u5DF2\u83B7\u6743 \u2192 \u5141\u8BB8\u8BFB\u53D6 \xB7 \u793A\u610F</span><span class="da-thumb-note da-failure">\u672A\u83B7\u6743 \u2192 \u62D2\u7EDD\u8BFB\u53D6 \xB7 \u793A\u610F</span>' + status;
    case "sdk:office-reader":
      return '<span class="da-thumb-lines"><span class="da-thumb-line"><b>\u8868\u683C \xB7 \u793A\u610F</b><span>Sheet 1 / 2</span></span><span class="da-thumb-line">\u9879\u76EE\u7532\u3000\uFF5C\u3000\u793A\u4F8B\u503C</span><span class="da-thumb-line">\u9879\u76EE\u4E59\u3000\uFF5C\u3000\u793A\u4F8B\u503C</span></span><span class="da-flow"><b>\u2193</b><span>\u7ED3\u6784\u4E0E\u6709\u9650\u6570\u636E \xB7 \u793A\u610F</span></span>' + status;
    case "standard:plugin-development":
      return '<span class="da-thumb-lines"><span class="da-thumb-line">\u2460\u3000\u5148\u67E5\u73B0\u6210\u80FD\u529B</span><span class="da-thumb-line">\u2461\u3000\u6309\u516C\u5F00\u63A5\u53E3\u63A5\u5165</span><span class="da-thumb-line">\u2462\u3000\u6309\u6807\u51C6\u9A8C\u8BC1\u4EA4\u4ED8</span></span>' + status;
    case "test:business-regression":
      return '<span class="da-flow"><span>\u56FA\u5B9A\u6750\u6599 \xB7 \u793A\u610F</span><b>\u2192</b><span>\u4E1A\u52A1\u6D41\u7A0B \xB7 \u793A\u610F</span></span><span class="da-thumb-lines"><span class="da-thumb-line">\u9884\u671F\u7ED3\u679C \u2194 \u672C\u6B21\u7ED3\u679C \xB7 \u793A\u610F</span><span class="da-thumb-line">\u8BB0\u5F55\u5931\u8D25\u3001\u7248\u672C\u4E0E\u8BC1\u636E</span></span>' + status;
    default:
      return '<span class="da-thumb-bar"><b>' + esc(displayName(record)) + "</b><span>" + esc(record.category) + '</span></span><span class="da-thumb-lines"><span class="da-thumb-line">' + esc(displayEffect(record)) + '</span><span class="da-thumb-line">' + esc(origin) + "</span></span>" + status;
  }
}
function mountDevelopmentAssets(element, { loadSnapshot, onOpenSource, preview = false, hosted = false, initialInterface } = {}) {
  if (!element || typeof element.replaceChildren !== "function") throw new TypeError("mount_element_required");
  mountedInstances.get(element)?.destroy();
  const instance = String(++mountSequence);
  const suffix = "95-" + instance;
  const rootId = "dev-assets-" + suffix;
  const lifecycle = new AbortController();
  const reader = createSnapshotReader(loadSnapshot);
  const state = {
    snapshot: null,
    status: "loading",
    message: "",
    mode: "interfaces",
    view: "home",
    category: "\u5168\u90E8",
    query: "",
    galleryPage: 1,
    interfaceQuery: "",
    declaration: "all",
    interfacePage: "list",
    providerId: "",
    interfaceId: "",
    interfaceTab: "human",
    selectedId: "",
    assetTab: "use",
    aiId: "",
    demoPage: 1,
    demoEmpty: false,
    demoNotice: "success",
    modalText: "",
    modalTitle: "",
    modalCopy: true,
    modalReturnFocus: null,
    modalGeneration: 0,
    requestGeneration: 0,
    destroyed: false
  };
  const cleanups = /* @__PURE__ */ new Set();
  let root;
  let handle;
  element.replaceChildren();
  element.insertAdjacentHTML("afterbegin", BASE_HTML);
  root = element.firstElementChild;
  for (const node of [root, ...root.querySelectorAll("[id]")]) node.id = node.id === "dev-assets-95" ? rootId : node.id + "-" + instance;
  root.querySelector("style").textContent = scopePrototypeCss(prototypeCss, instance);
  by(root, "da-summary", instance).textContent = "";
  const snapshotLabel = root.querySelector("[data-preview-label]");
  snapshotLabel.textContent = preview ? "\u672C\u5730\u4EE3\u7801\u9884\u89C8 \xB7 \u8FD0\u884C\u672A\u6838\u9A8C" : hosted ? "\u6700\u8FD1\u4E00\u6B21\u6765\u6E90\u5FEB\u7167 \xB7 \u8FD0\u884C\u672A\u6838\u9A8C" : "\u8FD0\u884C\u72B6\u6001\u4EE5\u6765\u6E90\u8D44\u6599\u4E3A\u51C6";
  if (hosted) snapshotLabel.insertAdjacentHTML(
    "beforeend",
    ' <button type="button" class="da-link" data-refresh-snapshot>\u5237\u65B0\u6765\u6E90</button>'
  );
  const cleanupEffects = () => {
    for (const cleanup of cleanups) cleanup();
    cleanups.clear();
  };
  const records = () => state.snapshot?.records || [];
  const rules = () => state.snapshot?.rules || [];
  const galleryOrder = Object.keys(APPROVED_GALLERY);
  const genericRecords = () => records().filter((record) => record.category !== "\u63A5\u53E3").sort((a, b) => {
    const rank = (record) => galleryOrder.includes(record.id) ? galleryOrder.indexOf(record.id) : galleryOrder.length;
    return rank(a) - rank(b);
  });
  const findRecord = (id) => records().find((record) => record.id === id) || null;
  const allInterfaceRecords = () => records().filter((record) => record.category === "\u63A5\u53E3");
  const matchingGeneric = (query = state.query, category = state.category) => genericRecords().filter((record) => category === "\u5168\u90E8" || record.category === category).filter((record) => matchesGalleryQuery(record, query));
  const filteredGeneric = (query = state.query) => matchingGeneric(query);
  const activeInterfaceRecords = () => filterInterfaces(records(), {
    query: state.interfaceQuery,
    declaration: state.declaration
  });
  const currentProvider = () => groupInterfaceProviders(activeInterfaceRecords()).find((group) => group.providerId === state.providerId) || null;
  const activeInterface = () => allInterfaceRecords().find((record) => record.id === state.interfaceId) || null;
  function setModal(title, body, text = "", copy = true) {
    const modal = by(root, "da-modal-shade", instance);
    if (modal.hidden) state.modalReturnFocus = document.activeElement;
    state.modalGeneration += 1;
    state.modalTitle = title;
    state.modalText = text;
    state.modalCopy = copy;
    by(root, "da-modal-title", instance).textContent = title;
    by(root, "da-modal-body", instance).innerHTML = body;
    by(root, "da-copy-result", instance).textContent = "";
    by(root, "da-copy", instance).hidden = !copy;
    modal.hidden = false;
    by(root, "da-close", instance).focus();
  }
  function closeModal({ restoreFocus = true } = {}) {
    const modal = by(root, "da-modal-shade", instance);
    state.modalGeneration += 1;
    modal.hidden = true;
    const target = state.modalReturnFocus;
    state.modalReturnFocus = null;
    if (restoreFocus && target?.isConnected) target.focus();
  }
  function clearModal() {
    const modal = by(root, "da-modal-shade", instance);
    const wasOpen = !modal.hidden;
    modal.hidden = true;
    by(root, "da-modal-body", instance).replaceChildren();
    by(root, "da-modal-title", instance).textContent = "\u6765\u6E90\u8D44\u6599";
    by(root, "da-copy-result", instance).textContent = "";
    by(root, "da-copy", instance).hidden = true;
    state.modalTitle = "";
    state.modalText = "";
    state.modalCopy = false;
    state.modalReturnFocus = null;
    state.modalGeneration += 1;
    return wasOpen;
  }
  function showReference(reference, kind, item, extraContext = {}) {
    const target = String(reference || item?.source?.reference || item?.publicEntry || "");
    const requestGeneration = state.requestGeneration;
    const snapshotRevision = state.snapshot?.revision;
    const modalGeneration = ++state.modalGeneration;
    const current = () => !state.destroyed && requestGeneration === state.requestGeneration && snapshotRevision === state.snapshot?.revision && modalGeneration === state.modalGeneration;
    const title = kind === "governance" ? "\u6CBB\u7406\u4E0E\u63A5\u7EBF\u6765\u6E90" : kind === "test" ? "\u6D4B\u8BD5\u6750\u6599\u6765\u6E90" : kind === "consumer" ? "\u6D88\u8D39\u8005\u6765\u6E90" : "\u539F\u6765\u6E90";
    const fallback = (message) => '<p class="da-copy">' + esc(message || "\u5BBF\u4E3B\u6CA1\u6709\u63D0\u4F9B\u4E0E\u6B64\u5F15\u7528\u5339\u914D\u7684\u6765\u6E90\u5168\u6587\uFF1B\u672C\u9875\u53EA\u663E\u793A\u539F\u59CB\u5F15\u7528\uFF0C\u4E0D\u8BF7\u6C42\u5176\u4ED6\u8DEF\u5F84\u3002") + '</p><div class="da-demo"><strong>' + esc(item?.name || item?.id || "\u6765\u6E90\u7D22\u5F15") + '</strong><p class="da-path">' + esc(target) + "</p></div>";
    const showFallback = (message) => {
      if (current()) setModal(title, fallback(message), target, false);
    };
    const showHostedText = (value) => {
      if (!current() || value == null) return;
      if (value === false) {
        showFallback();
        return;
      }
      if (typeof value !== "object" || typeof value.title !== "string" || !value.title || typeof value.text !== "string" || value.reference !== target) {
        showFallback("\u5BBF\u4E3B\u8FD4\u56DE\u7684\u6765\u6E90\u5168\u6587\u683C\u5F0F\u65E0\u6548\u3002");
        return;
      }
      const source = value.source && typeof value.source === "object" ? value.source : null;
      const revision = typeof source?.revision === "string" ? source.revision : "";
      const sha256 = typeof source?.sha256 === "string" ? source.sha256 : "";
      const sourceMeta = revision || sha256 ? '<p class="da-muted">' + esc(revision ? "\u6765\u6E90\u4FEE\u8BA2 " + revision : "") + (revision && sha256 ? " \xB7 " : "") + esc(sha256 ? "SHA-256 " + sha256 : "") + "</p>" : "";
      const body = '<p class="da-path">' + esc(target) + "</p>" + sourceMeta + '<textarea id="da-source-' + suffix + '" aria-label="' + esc(value.title) + '" readonly>' + esc(value.text) + "</textarea>";
      setModal(value.title, body, value.text, true);
    };
    if (typeof onOpenSource === "function" && target) {
      try {
        const result = onOpenSource(target, { kind, recordId: item?.id || "", revision: item?.source?.revision || "", ...extraContext });
        if (result === false) showFallback();
        else if (result && typeof result.then === "function") result.then(showHostedText, (error) => {
          if (error?.name === "AbortError") return;
          showFallback("\u8BFB\u53D6\u6765\u6E90\u5168\u6587\u5931\u8D25\uFF1A" + (error instanceof Error ? error.message : String(error)));
        });
        else if (result && typeof result === "object") showHostedText(result);
      } catch (error) {
        showFallback("\u8BFB\u53D6\u6765\u6E90\u5168\u6587\u5931\u8D25\uFF1A" + (error instanceof Error ? error.message : String(error)));
      }
      return;
    }
    showFallback();
  }
  function openCopyModal(title, value) {
    const content = String(value);
    const body = '<p class="da-sub" style="margin-bottom:12px">\u590D\u5236\u5185\u5BB9\u53EA\u5305\u542B\u5F53\u524D\u540C\u6E90\u8D44\u6599\uFF1B\u72B6\u6001\u548C\u6765\u6E90\u6309\u539F\u503C\u4FDD\u7559\u3002</p><textarea id="da-prompt-' + suffix + '" aria-label="' + esc(title) + '">' + esc(content) + "</textarea>";
    setModal(title, body, content, true);
  }
  function renderCategories() {
    const categories = categoryLabels(genericRecords());
    const values = ["\u5168\u90E8", ...categories];
    by(root, "da-categories", instance).innerHTML = values.map((category) => '<button type="button" data-kind="' + esc(category) + '" aria-pressed="' + String(state.category === category) + '">' + esc(category) + "</button>").join("");
  }
  function renderGallery() {
    const matches = matchingGeneric();
    const total = matches.length;
    const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
    state.galleryPage = Math.min(state.galleryPage, pageCount);
    const page = state.galleryPage;
    const items = matches.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
    by(root, "da-count", instance).textContent = total + " \u9879";
    const rows = by(root, "da-rows", instance);
    if (items.length) {
      rows.innerHTML = items.map((record) => {
        const origin = sourcePath(record).split("/").at(-1) || sourcePath(record);
        return '<button type="button" class="da-row" data-asset="' + esc(record.id) + '" aria-label="\u67E5\u770B ' + esc(displayTitle(record)) + '"><span class="da-thumb" aria-hidden="true">' + thumbnailHtml(record, origin) + '</span><span class="da-tile-text"><strong>' + esc(displayTitle(record)) + '</strong><span class="da-purpose">' + esc(displayName(record)) + " \xB7 " + esc(record.category) + '</span><span class="da-origin">' + esc(record.category === "\u5F00\u53D1\u89C4\u8303" || record.category === "\u6D4B\u8BD5\u6750\u6599" ? "\u6765\u6E90\u7D22\u5F15\u793A\u610F" : "\u793A\u610F\u6548\u679C \xB7 \u8FD0\u884C\u672A\u6838\u9A8C") + "</span></span></button>";
      }).join("");
    } else {
      const message = state.snapshot ? "\u6CA1\u6709\u627E\u5230\u5339\u914D\u8D44\u6599\u3002\u6362\u4E2A\u540D\u79F0\u6216\u7528\u9014\u8BD5\u8BD5\u3002" : state.message || "\u6B63\u5728\u8BFB\u53D6\u6765\u6E90\u8D44\u6599\u2026";
      rows.innerHTML = '<div class="da-empty">' + esc(message) + "</div>";
    }
    const pager = by(root, "da-gallery-page", instance);
    pager.replaceChildren();
    if (total > PAGE_SIZE) pager.append(createPagination({
      total,
      page,
      pageSize: PAGE_SIZE,
      onPage: async (nextPage) => {
        state.galleryPage = nextPage;
        renderGallery();
      }
    }));
  }
  function renderPurposes() {
    const recordsById = new Map(genericRecords().map((record) => [record.id, record]));
    const matches = PURPOSES.filter((purpose) => (state.category === "\u5168\u90E8" || purpose.ids.some((id) => recordsById.has(id) && recordsById.get(id).category === state.category)) && (!state.query || purpose.title.toLocaleLowerCase().includes(state.query.toLocaleLowerCase()) || purpose.need.toLocaleLowerCase().includes(state.query.toLocaleLowerCase()) || purpose.ids.some((id) => recordsById.has(id) && matchesGalleryQuery(recordsById.get(id), state.query))));
    const host = by(root, "da-purpose", instance);
    host.innerHTML = matches.length ? matches.map((purpose) => '<article class="da-purpose-card"><h2>' + esc(purpose.title) + '</h2><p class="da-copy da-muted">' + esc(purpose.need) + '</p><div class="da-purpose-assets">' + purpose.ids.map((id, index) => {
      const record = recordsById.get(id);
      if (record) return '<button type="button" data-asset="' + esc(record.id) + '">' + esc(displayName(record)) + "</button>";
      return '<span class="da-muted" title="\u539F\u8D44\u4EA7\u5F15\u7528\u672A\u51FA\u73B0\u5728\u5F53\u524D\u8D44\u6599\u4E2D">\u672A\u6536\u5F55\uFF1A' + esc(id) + "</span>";
    }).join('<span class="da-muted">\uFF0B</span>') + '</div><span class="da-foot">\u53EA\u5F15\u7528\u539F\u8D44\u4EA7\uFF1B\u5B9E\u9645\u63A5\u7EBF\u4E0E\u9A8C\u8BC1\u6CBF\u539F\u6765\u6E90\u3002</span></article>').join("") : '<p class="da-empty">\u6CA1\u6709\u5339\u914D\u7528\u9014\uFF0C\u8BD5\u8BD5\u5176\u4ED6\u5173\u952E\u8BCD\u3002</p>';
  }
  function providerStateText(record) {
    return record.details.declaration === "declared" ? "\u6E90\u7801\u5DF2\u58F0\u660E" : record.details.declaration === "missing" ? "\u7F3A\u5C11\u58F0\u660E" : "\u63D0\u4F9B\u58F0\u660E\u4E3A\u7A7A";
  }
  function renderInterfaceList() {
    const groups = groupInterfaceProviders(activeInterfaceRecords());
    const rows = by(root, "di-rows", instance);
    rows.innerHTML = groups.length ? groups.map((group) => {
      const summary = group.providerId === "platform-sdk" ? "\u5E73\u53F0\u58F0\u660E\u7684\u516C\u5171\u670D\u52A1\u4E0ESDK\u80FD\u529B\uFF1B\u9009\u62E9\u63D0\u4F9B\u8005\u67E5\u770B\u7CBE\u786E\u63A5\u53E3\u3001\u6765\u6E90\u548C\u4F7F\u7528\u65B9\u3002" : [...new Set(group.records.map((record) => record.summary).filter(Boolean))].join("\uFF1B");
      const status = group.records.map(providerStateText).filter((value, index, all) => all.indexOf(value) === index).join("\u3001");
      return '<tr><td><button type="button" class="di-link" data-provider="' + esc(group.providerId) + '">' + esc(group.provider) + '</button><div class="di-muted">' + esc(status) + ' \xB7 \u8FD0\u884C\u72B6\u6001\u4EE5\u8D44\u6599\u539F\u503C\u663E\u793A</div></td><td class="di-extra">' + esc(summary || "\u6765\u6E90\u8D44\u6599\u672A\u63D0\u4F9B\u6458\u8981") + "</td><td>" + group.declaredCount + ' \u4E2A</td><td><button type="button" data-provider="' + esc(group.providerId) + '">\u67E5\u770B</button></td></tr>';
    }).join("") : '<tr><td colspan="4" class="da-empty">' + esc(state.snapshot ? "\u6CA1\u6709\u5339\u914D\u7684\u63D0\u4F9B\u8005" : state.message || "\u6B63\u5728\u8BFB\u53D6\u6765\u6E90\u8D44\u6599\u2026") + "</td></tr>";
    by(root, "di-count", instance).textContent = "\u5171 " + groups.length + " \u4E2A\u63D0\u4F9B\u8005 \xB7 \u5148\u7B5B\u9009\u63A5\u53E3\uFF0C\u518D\u6309\u63D0\u4F9B\u8005\u5F52\u7EC4\uFF1B\u6570\u91CF\u53EA\u8BA1\u6E90\u7801\u5DF2\u58F0\u660E\u63A5\u53E3\u3002";
  }
  function renderProvider() {
    const group = currentProvider();
    if (!group) {
      state.interfacePage = "list";
      state.providerId = "";
      return;
    }
    by(root, "di-provider-name", instance).textContent = group.provider;
    by(root, "di-provider-summary", instance).textContent = group.records.length + " \u6761\u5339\u914D\u63A5\u53E3\u8BB0\u5F55 \xB7 " + group.declaredCount + " \u4E2A\u6E90\u7801\u5DF2\u58F0\u660E\u63A5\u53E3";
    by(root, "di-provider-interfaces", instance).innerHTML = group.records.map((record) => '<div class="di-provider-item"><button type="button" class="di-link" data-interface="' + esc(record.id) + '">' + esc(record.name) + '</button><p class="di-id di-muted">\u516C\u5F00\u63A5\u53E3\uFF1A' + esc(typeof record.details.interface === "string" && record.details.interface ? record.details.interface : "\u6765\u6E90\u672A\u63D0\u4F9B\u516C\u5F00\u63A5\u53E3\u6807\u8BC6") + '</p><p class="di-id di-muted">\u76EE\u5F55\u6807\u8BC6\uFF1A' + esc(record.id) + "</p><p>" + esc(record.summary) + '</p><p class="di-muted">' + esc(providerStateText(record)) + " \xB7 \u8FD0\u884C\u72B6\u6001\uFF1A" + esc(displayedRuntime(record)) + "</p></div>").join("");
    by(root, "di-provider-consumes", instance).textContent = group.dependencies.length ? group.dependencies.join(" \xB7 ") : "\u6765\u6E90\u8D44\u6599\u672A\u5217\u51FA\u6D88\u8D39\u4F9D\u8D56";
  }
  function renderInterfaceDetail() {
    const record = activeInterface();
    if (!record) {
      state.interfacePage = currentProvider() ? "provider" : "list";
      return;
    }
    by(root, "di-name", instance).textContent = record.name;
    by(root, "di-summary", instance).textContent = record.summary;
    const contractVersion = record.details.contractVersion || record.details.version || "";
    const facts = [
      ["\u516C\u5F00\u63A5\u53E3", typeof record.details.interface === "string" && record.details.interface ? record.details.interface : "\u6765\u6E90\u672A\u63D0\u4F9B\u516C\u5F00\u63A5\u53E3\u6807\u8BC6"],
      ["\u76EE\u5F55\u6807\u8BC6", record.id],
      [contractVersion ? "\u5951\u7EA6\u7248\u672C" : "\u6765\u6E90\u4FEE\u8BA2", contractVersion || record.source.revision],
      ["\u63D0\u4F9B\u8005", record.details.provider],
      ["\u63D0\u4F9B\u8005\u6807\u8BC6", record.details.providerId],
      ["\u58F0\u660E\u72B6\u6001", providerStateText(record)],
      ["\u8FD0\u884C\u72B6\u6001", displayedRuntime(record)]
    ];
    by(root, "di-facts", instance).innerHTML = '<dl class="di-info">' + facts.map(([label, value]) => "<dt>" + esc(label) + "</dt><dd>" + esc(value) + "</dd>").join("") + "</dl>";
    root.querySelectorAll("[data-di-tab]").forEach((button) => button.setAttribute("aria-selected", String(button.dataset.diTab === state.interfaceTab)));
    const panel = by(root, "di-panel", instance);
    panel.setAttribute("aria-labelledby", "di-tab-" + state.interfaceTab + "-95-" + instance);
    if (state.interfaceTab === "source") {
      const consumers = Array.isArray(record.details.consumers) ? record.details.consumers : [];
      panel.innerHTML = '<h3>\u552F\u4E00\u7EF4\u62A4\u6765\u6E90</h3><p class="di-id">' + esc(record.source.reference) + '</p><p class="di-muted">\u6765\u6E90\u4FEE\u8BA2 ' + esc(record.source.revision) + " \xB7 SHA-256 " + esc(record.source.sha256) + '</p><div class="da-related"><button type="button" data-open-reference="source" data-record-id="' + esc(record.id) + '">\u67E5\u770B\u539F\u6765\u6E90</button><button type="button" data-copy-record="' + esc(record.id) + '">\u590D\u5236\u540C\u6E90\u8D44\u6599</button></div><h3>\u8C01\u5728\u4F7F\u7528</h3><ul class="da-consumers" style="margin:0;padding-left:18px">' + consumerListHtml(consumers, record) + '</ul><h3>\u6D88\u8D39\u4F9D\u8D56</h3><ul class="da-consumers" style="margin:0;padding-left:18px">' + listHtml(record.details.consumes) + '</ul><p class="di-muted">\u6D88\u8D39\u58F0\u660E\u4E0D\u7B49\u4E8E\u5B9E\u9645\u63A5\u901A\uFF1B\u4F9D\u8D56\u5355\u72EC\u5217\u51FA\uFF0C\u4E0D\u8BA1\u5165\u63D0\u4F9B\u63A5\u53E3\u6570\u3002</p>';
    } else if (state.interfaceTab === "ai") {
      panel.innerHTML = '<h3>\u540C\u6E90\u7ED3\u6784\u5316\u8D44\u6599</h3><p class="di-muted">\u5217\u8868\u3001\u8BE6\u60C5\u548CAI\u8BFB\u53D6\u4F7F\u7528\u540C\u4E00\u8BB0\u5F55\uFF1B\u6765\u6E90\u3001\u4FEE\u8BA2\u548C\u8FD0\u884C\u72B6\u6001\u5747\u4FDD\u7559\u539F\u503C\u3002</p><pre>' + esc(jsonText(buildAiView(record))) + '</pre><div class="da-related"><button type="button" data-copy-record="' + esc(record.id) + '">\u590D\u5236\u8FD9\u4EFD\u8D44\u6599</button></div>';
    } else {
      const fields = [["\u8F93\u5165", record.details.input], ["\u8F93\u51FA", record.details.output], ["\u6743\u9650", record.details.permissions], ["\u516C\u5F00\u8C03\u7528\u793A\u4F8B", record.details.example], ["\u5931\u8D25\u4E0E\u9650\u5236", record.details.failure]].filter(([, value]) => typeof value === "string");
      panel.innerHTML = fields.map(([label, value]) => "<h3>" + esc(label) + "</h3><p>" + esc(value) + "</p>").join("") + (fields.length ? "" : "<p>\u6765\u6E90\u6CA1\u6709\u63D0\u4F9B\u8C03\u7528\u5B57\u6BB5\uFF1B\u8BF7\u6309\u552F\u4E00\u7EF4\u62A4\u6765\u6E90\u6838\u5BF9\u3002</p>") + '<p class="di-muted">\u6B64\u9875\u53EA\u5C55\u793A\u5DF2\u63D0\u4F9B\u7684\u63A5\u53E3\u8D44\u6599\uFF0C\u4E0D\u6267\u884C\u8BF7\u6C42\uFF0C\u4E5F\u4E0D\u8865\u9020URL\u6216\u53C2\u6570\u3002</p>';
    }
    const reference = interfaceSource(record);
    const governance = by(root, "di-governance-summary", instance);
    governance.innerHTML = "<h3>\u6CBB\u7406\u4E0E\u63A5\u7EBF\u6765\u6E90</h3><p>" + esc(record.details.governanceSummary || "\u6CBB\u7406\u5B9E\u4F8B\u5316\u7ED3\u679C\u672A\u5305\u542B\u5728\u5F53\u524D\u8D44\u6599\u4E2D\u3002") + '</p><p class="di-id">' + esc(reference) + '</p><p class="di-muted">\u53EA\u663E\u793A\u6765\u6E90\u5F15\u7528\uFF0C\u4E0D\u5728\u672C\u9875\u91CD\u65B0\u7EF4\u62A4\u6216\u6A21\u62DF\u63A5\u7EBF\u3002</p>';
  }
  function renderInterfaces() {
    const list = by(root, "di-list", instance);
    const provider = by(root, "di-provider", instance);
    const detail = by(root, "di-detail", instance);
    list.hidden = state.interfacePage !== "list";
    provider.hidden = state.interfacePage !== "provider";
    detail.hidden = state.interfacePage !== "detail";
    by(root, "di-message", instance).textContent = state.snapshot ? interfaceTargetResult && !interfaceTargetResult.ok ? "\u76EE\u6807\u63A5\u53E3\u672A\u6253\u5F00\uFF1A" + interfaceTargetResult.code : "" : state.message || "\u6B63\u5728\u8BFB\u53D6\u6765\u6E90\u8D44\u6599\u2026";
    by(root, "di-search", instance).value = state.interfaceQuery;
    by(root, "di-filter", instance).value = state.declaration;
    renderInterfaceList();
    if (state.interfacePage === "provider") renderProvider();
    if (state.interfacePage === "detail") renderInterfaceDetail();
  }
  function renderMachine() {
    const host = by(root, "da-machine", instance);
    const all = records();
    const selected = findRecord(state.aiId) || all.find((record) => record.id === "ui:pagination") || all[0] || null;
    if (selected && state.aiId !== selected.id) state.aiId = selected.id;
    if (!selected) {
      host.innerHTML = '<div class="da-empty">' + esc(state.snapshot ? "\u5F53\u524D\u8D44\u6599\u6CA1\u6709\u53EF\u8BFB\u53D6\u8D44\u4EA7\u3002" : state.message || "\u6B63\u5728\u8BFB\u53D6\u6765\u6E90\u8D44\u6599\u2026") + "</div>";
      return;
    }
    const categories = [...new Set(all.map((record) => record.category))].sort((a, b) => {
      const order = [...CATEGORY_ORDER, "\u63A5\u53E3"];
      const rank = (value) => order.includes(value) ? order.indexOf(value) : order.length;
      return rank(a) - rank(b) || a.localeCompare(b, "zh-CN");
    });
    const pairCounts = /* @__PURE__ */ new Map();
    for (const record of all.filter((item) => item.category === "\u63A5\u53E3")) {
      const key = [record.details.interface || record.name, record.details.provider || ""].join("\\n");
      pairCounts.set(key, (pairCounts.get(key) || 0) + 1);
    }
    const options = categories.map((category) => '<optgroup label="' + esc(category) + '">' + all.filter((record) => record.category === category).map((record) => {
      if (record.category !== "\u63A5\u53E3") {
        return '<option value="' + esc(record.id) + '" ' + (record.id === selected.id ? "selected" : "") + ">" + esc(displayName(record)) + "</option>";
      }
      const interfaceName = record.details.interface || record.name;
      const provider = record.details.provider || "\u63D0\u4F9B\u8005\u672A\u63D0\u4F9B";
      const key = [interfaceName, record.details.provider || ""].join("\\n");
      const duplicateSuffix = pairCounts.get(key) > 1 ? " \xB7 " + record.id : "";
      const label = [interfaceName, provider].filter(Boolean).join(" \xB7 ") + duplicateSuffix;
      return '<option value="' + esc(record.id) + '" ' + (record.id === selected.id ? "selected" : "") + ">" + esc(label) + "</option>";
    }).join("") + "</optgroup>").join("");
    host.innerHTML = '<h2>\u4EBA\u548CAI\u8BFB\u53D6\u540C\u4E00\u4EFD\u8D44\u4EA7</h2><p class="da-copy da-muted">\u8FD9\u91CC\u53EA\u5C55\u793A\u8F93\u5165\u5FEB\u7167\u4E2D\u7684\u7ED3\u6784\u5316\u8D44\u6599\uFF0C\u4E0D\u53E6\u5916\u767B\u8BB0\u4E00\u5957\u3002</p><label for="da-machine-select-' + suffix + '">\u9009\u62E9\u8D44\u4EA7</label><select id="da-machine-select-' + suffix + '" aria-label="\u9009\u62E9AI\u8BFB\u53D6\u7684\u8D44\u4EA7">' + options + '</select><button type="button" data-copy-record="' + esc(selected.id) + '">\u590D\u5236\u8FD9\u4EFD\u8D44\u6599</button><pre>' + esc(jsonText(buildAiView(selected))) + "</pre>";
  }
  function renderRules() {
    const host = by(root, "da-rules", instance);
    const sourceNote = hosted ? "\u5BBF\u4E3B\u53EF\u63D0\u4F9B\u5F53\u524D\u89C4\u8303\u539F\u6587\uFF1B\u6253\u5F00\u65F6\u4F1A\u91CD\u65B0\u8BFB\u53D6\u539F\u6587\u3002" : "\u8FD9\u91CC\u53EA\u5C55\u793A\u6765\u6E90\u5F15\u7528\u4E0E\u6307\u7EB9\uFF0C\u6CA1\u6709\u8BFB\u53D6\u539F\u6587\u5168\u6587\u3002";
    const flowNote = hosted ? "\u5BBF\u4E3B\u5148\u901A\u8FC7\u5F53\u524D\u53EF\u4FE1\u5BA2\u6237\u7AEF\u8BFB\u53D6\u89C4\u8303\u5168\u6587\uFF1BAI\u67E5\u627E\u8D44\u4EA7\u524D\u987B\u5148\u8BFB\u53D6\u5B8C\u6574\u89C4\u8303\uFF0C\u5BBF\u4E3B\u6838\u9A8C\u771F\u5B9E\u5BA2\u6237\u7AEF\u3002" : "\u8FD9\u662F\u6D41\u7A0B\u5BFC\u89C8\uFF1B\u9875\u9762\u6CA1\u6709\u6267\u884C\u5BA2\u6237\u7AEF\u63A5\u5165\u3001\u6388\u6743\u6216\u81EA\u52A8\u8BFB\u53D6\u3002";
    const indexIntro = hosted ? "\u8FD9\u91CC\u5C55\u793A\u5F53\u524D\u89C4\u8303\u7D22\u5F15\uFF0C\u53EF\u67E5\u770B\u5F53\u524D\u89C4\u8303\u539F\u6587\uFF1BAI\u987B\u5148\u8BFB\u53D6\u5B8C\u6574\u89C4\u8303\u540E\u518D\u67E5\u5F00\u53D1\u8D44\u4EA7\u3002" : "\u8FD9\u91CC\u5C55\u793A\u89C4\u8303\u7D22\u5F15\u548C\u51FA\u5904\uFF0C\u4E0D\u66FF\u4EE3\u539F\u6587\uFF0C\u4E5F\u4E0D\u58F0\u79F0\u5DF2\u7ECF\u8BFB\u53D6\u5168\u6587\u3002";
    const accessStatus = hosted ? "\u5BBF\u4E3B\u63A5\u53E3\u5DF2\u63A5\u901A \xB7 \u8DE8\u5B9E\u4F8B\u6388\u6743\u672A\u6838\u9A8C" : "\u6D41\u7A0B\u8BF4\u660E\u5DF2\u786E\u8BA4 \xB7 \u516C\u5F00\u9274\u6743\u901A\u9053\u5F85\u63A5\u901A";
    const accessNote = hosted ? "\u5BBF\u4E3B\u4F9D\u636E\u5F53\u524D\u771F\u5B9E\u5BA2\u6237\u7AEF\u8EAB\u4EFD\u6838\u9A8C\u8BBF\u95EE\uFF1B\u672C\u9875\u4E0D\u5305\u542B\u51ED\u636E\uFF0C\u4E5F\u4E0D\u65B0\u589E\u5BA1\u6279\u3002\u8DE8\u5B9E\u4F8B\u6388\u6743\u5C1A\u672A\u6838\u9A8C\u3002\u4EFB\u52A1\u5199\u5165\u3001\u6CBB\u7406\u4FEE\u6539\u3001\u6587\u4EF6\u6743\u9650\u548C\u53D1\u5E03\u4ECD\u6CBF\u539F\u5165\u53E3\u3002" : "\u4EFB\u52A1\u5199\u5165\u3001\u6CBB\u7406\u4FEE\u6539\u3001\u6587\u4EF6\u6743\u9650\u548C\u53D1\u5E03\u4ECD\u6CBF\u539F\u5165\u53E3\u3002\u5F53\u524D\u5C55\u793A\u4E0D\u80FD\u8BC1\u660E\u5BBF\u4E3B\u8EAB\u4EFD\u6216\u6743\u9650\u5DF2\u7ECF\u63A5\u901A\u3002";
    const index = state.snapshot ? '<div class="da-rule-list">' + (rules().length ? rules().map((rule) => '<details class="da-rule-item"><summary>' + esc(rule.name) + "<span>" + esc(rule.description) + '</span></summary><p class="da-copy">' + esc(rule.description) + '</p><p class="da-path">' + esc(rule.source.reference) + '</p><p class="da-muted">\u6765\u6E90\u4FEE\u8BA2 ' + esc(rule.source.revision) + " \xB7 SHA-256 " + esc(rule.source.sha256) + '</p><p class="da-muted">' + esc(sourceNote) + '</p><button type="button" class="da-link" data-open-rule="' + esc(rule.id) + '">\u67E5\u770B\u539F\u6587\u6765\u6E90</button></details>').join("") : '<p class="da-empty">\u5F53\u524D\u6765\u6E90\u6CA1\u6709\u63D0\u4F9B\u89C4\u8303\u7D22\u5F15\u3002</p>') + "</div>" : '<p class="da-empty">' + esc(state.message || "\u6B63\u5728\u8BFB\u53D6\u6765\u6E90\u8D44\u6599\u2026") + "</p>";
    host.innerHTML = '<article class="da-rule-block"><h2>AI\u63A5\u5165\u540E\uFF0C\u5148\u8BFB\u89C4\u8303</h2><p class="da-copy da-muted">\u5148\u8BFB\u53D6\u5F53\u524D\u9002\u7528\u539F\u6587\uFF0C\u518D\u67E5\u5F00\u53D1\u8D44\u4EA7\uFF1B\u66F4\u65B0\u65F6\u91CD\u8BFB\uFF0C\u4E0D\u590D\u5236\u53E6\u4E00\u5957\u89C4\u5219\u3002</p><div class="da-flow" style="margin-top:16px"><span>\u590D\u7528\u5DF2\u6279\u51C6\u5BA2\u6237\u7AEF</span><b>\u2192</b><span>\u540E\u53F0\u767B\u8BB0\u5BF9\u8BDD</span><b>\u2192</b><span>\u8BFB\u53D6\u6700\u65B0\u89C4\u8303</span><b>\u2192</b><span>\u67E5\u627E\u548C\u5F15\u7528\u8D44\u4EA7</span></div><div class="da-related"><button type="button" class="da-primary" data-copy-guidance>\u590D\u5236AI\u63A5\u5165\u7EA6\u5B9A</button></div><p class="da-foot">' + esc(flowNote) + '</p></article><article class="da-rule-block"><h2>\u89C4\u8303\u53EA\u5728\u539F\u5904\u7EF4\u62A4</h2><p class="da-copy da-muted">' + esc(indexIntro) + "</p>" + index + '</article><article class="da-rule-block"><h2>\u5BA2\u6237\u7AEF\u6388\u6743\u6CBF\u7528\u4EFB\u52A1\u7BA1\u7406</h2><p class="da-copy">\u5DF2\u786E\u8BA4\u7684\u7528\u6237\u548C\u5BA2\u6237\u7AEF\u6CBF\u4EFB\u52A1\u7BA1\u7406\u539F\u5165\u53E3\uFF1B\u4E0D\u5728\u672C\u9875\u53E6\u5EFA\u5BA1\u6279\u3001\u51ED\u636E\u6216\u6388\u6743\u6E05\u5355\u3002</p><div class="da-status"><span>' + esc(accessStatus) + '</span></div><p class="da-foot">' + esc(accessNote) + "</p></article>";
  }
  function renderGalleryDetail(record) {
    const stage = by(root, "da-stage", instance);
    const demoType = publicDemoType(record);
    if (demoType === "pagination") {
      stage.innerHTML = '<p class="da-copy">\u76F4\u63A5\u70B9\u9875\u7801\uFF0C\u770B\u770B\u6E05\u5355\u600E\u6837\u7FFB\u9875\u3002</p><div class="da-demo-controls"><button type="button" data-demo-empty="false" aria-pressed="' + String(!state.demoEmpty) + '">\u6709\u5185\u5BB9</button><button type="button" data-demo-empty="true" aria-pressed="' + String(state.demoEmpty) + '">\u7A7A\u6E05\u5355</button></div><div class="da-demo"><div class="da-eyebrow">\u5206\u9875\u63A7\u4EF6 \xB7 \u793A\u4F8B\u6570\u636E \xB7 \u65E0\u4E1A\u52A1\u67E5\u8BE2</div><div id="da-demo-rows-' + suffix + '"></div><div id="da-demo-page-' + suffix + '"></div></div><details class="da-code-toggle"><summary>\u9700\u8981\u5F15\u7528\u4EE3\u7801\u65F6\u518D\u5C55\u5F00</summary><pre>' + esc(PAGINATION_EXAMPLE) + "</pre></details>";
      const renderPage = (page) => {
        state.demoPage = page;
        const rowHost = by(root, "da-demo-rows", instance);
        const pagerHost = by(root, "da-demo-page", instance);
        rowHost.innerHTML = state.demoEmpty ? '<div class="da-empty">\u6682\u65E0\u8BB0\u5F55</div>' : Array.from({ length: 3 }, (_, offset) => '<div class="da-demo-row">\u6F14\u793A\u8BB0\u5F55 ' + ((page - 1) * 3 + offset + 1) + " \xB7 \u975E\u4E1A\u52A1\u6570\u636E</div>").join("");
        pagerHost.replaceChildren();
        if (!state.demoEmpty) {
          pagerHost.append(createPagination({
            total: 9,
            page,
            pageSize: 3,
            onPage: async (nextPage) => renderPage(nextPage)
          }));
        }
      };
      renderPage(state.demoPage);
    } else if (demoType === "notice") {
      stage.innerHTML = '<p class="da-copy">\u5207\u6362\u7ED3\u679C\uFF0C\u76F4\u63A5\u770B\u6210\u529F\u548C\u5931\u8D25\u7684\u6837\u5B50\u3002</p><div class="da-demo-controls"><button type="button" data-demo-notice="success" aria-pressed="' + String(state.demoNotice === "success") + '">\u6210\u529F</button><button type="button" data-demo-notice="failure" aria-pressed="' + String(state.demoNotice === "failure") + '">\u5931\u8D25</button></div><div class="da-demo"><div class="da-eyebrow">\u4E34\u65F6\u63D0\u793A\u63A7\u4EF6 \xB7 \u672A\u6267\u884C\u4FDD\u5B58</div><div id="da-notice-target-' + suffix + '"></div></div>';
      const target = by(root, "da-notice-target", instance);
      const notice = createTransientNotice(target, {
        className: "da-notice",
        errorClassName: "da-notice",
        closeClassName: "da-notice-close",
        successMs: 4e3,
        errorMs: 6e3
      });
      const failed = state.demoNotice !== "success";
      notice.show(failed ? "\u793A\u4F8B\u5931\u8D25\u63D0\u793A\uFF1B\u6CA1\u6709\u6267\u884C\u4FDD\u5B58\u3002" : "\u793A\u4F8B\u6210\u529F\u63D0\u793A\uFF1B\u6CA1\u6709\u4FDD\u5B58\u914D\u7F6E\u3002", failed);
      target.dataset.result = failed ? "failure" : "success";
      cleanups.add(() => notice.destroy());
    } else if (["file-preview", "file-input-runner", "react"].includes(demoType)) {
      cleanups.add(mountPublicDemo(demoType, stage));
    } else {
      stage.innerHTML = '<div class="da-demo"><div class="da-eyebrow">\u6765\u6E90\u8D44\u6599</div><p class="da-copy">\u5F53\u524D\u8BB0\u5F55\u672A\u63D0\u4F9B\u53EF\u516C\u5F00\u8FD0\u884C\u7684\u6F14\u793A\uFF1B\u9875\u9762\u4E0D\u6784\u9020\u6CBB\u7406\u6216\u4E1A\u52A1\u793A\u4F8B\u3002</p><p class="da-path">' + esc(record.source.reference) + '</p><p class="da-foot">\u6458\u8981\u3001\u5165\u53E3\u548C\u72B6\u6001\u5747\u6765\u81EA\u5F53\u524D\u5FEB\u7167\u3002</p></div>';
    }
    const sourceComponents = Array.isArray(record.details.components) ? record.details.components.filter((value) => typeof value === "string") : [];
    const recommendations = APPROVED_COMPOSITIONS[record.id] || [];
    const compositionIds = sourceComponents.length ? sourceComponents : recommendations;
    const components = compositionIds.map((id) => findRecord(id)).filter(Boolean);
    by(root, "da-assembly-title", instance).textContent = sourceComponents.length ? "\u6765\u6E90\u5217\u51FA\u7684\u7EC4\u6210" : "\u7EC4\u5408\u5EFA\u8BAE";
    by(root, "da-assembly-note", instance).textContent = sourceComponents.length ? "\u6765\u6E90\u5217\u9879\uFF1B\u5B9E\u9645\u8FD0\u884C\u63A5\u7EBF\u4ECD\u672A\u6838\u9A8C\u3002" : recommendations.length ? "\u539F\u6279\u51C6\u7EC4\u5408\u5EFA\u8BAE\uFF1B\u4E0D\u4EE3\u8868\u6765\u6E90\u58F0\u660E\u6216\u5B9E\u9645\u8FD0\u884C\u63A5\u7EBF\u3002" : "\u5F53\u524D\u8D44\u6599\u672A\u63D0\u4F9B\u6765\u6E90\u7EC4\u6210\u6216\u539F\u6279\u51C6\u7EC4\u5408\u5EFA\u8BAE\u3002";
    by(root, "da-assembly", instance).innerHTML = components.length ? components.map((component) => '<button type="button" data-asset="' + esc(component.id) + '">' + esc(displayName(component)) + "</button>").join("") : '<span class="da-muted">\u5F53\u524D\u6CA1\u6709\u53EF\u5C55\u793A\u7684\u7EC4\u6210\u9879\u3002</span>';
  }
  function renderAssetPanel(record) {
    const panel = by(root, "da-panel", instance);
    root.querySelectorAll("[data-tab]").forEach((button) => button.setAttribute("aria-selected", String(button.dataset.tab === state.assetTab)));
    panel.setAttribute("aria-labelledby", "da-tab-" + state.assetTab + "-95-" + instance);
    if (state.assetTab === "source") {
      const consumers = Array.isArray(record.details.consumers) ? record.details.consumers : [];
      const impact = Array.isArray(record.details.impact) ? record.details.impact : [];
      panel.innerHTML = '<dl class="da-pairs"><dt>\u6807\u8BC6</dt><dd>' + esc(record.id) + "</dd><dt>\u4FEE\u8BA2</dt><dd>" + esc(record.source.revision) + '</dd><dt>SHA-256</dt><dd class="da-path">' + esc(record.source.sha256) + '</dd><dt>\u6765\u6E90</dt><dd class="da-path">' + esc(record.source.reference) + '</dd><dt>\u5F71\u54CD\u8C01</dt><dd><ul class="da-consumers" style="margin:0;padding-left:18px">' + consumerListHtml(consumers, record) + '</ul></dd></dl><div class="da-related"><button type="button" class="da-link" data-open-reference="source" data-record-id="' + esc(record.id) + '">\u67E5\u770B\u539F\u6765\u6E90</button>' + (record.category === "\u6D4B\u8BD5\u6750\u6599" ? '<button type="button" class="da-link" data-open-reference="test" data-record-id="' + esc(record.id) + '">\u67E5\u770B\u6D4B\u8BD5\u6750\u6599\u5165\u53E3</button>' : "") + '<button type="button" class="da-link" data-open-reference="governance" data-record-id="' + esc(record.id) + '">\u67E5\u770B\u6CBB\u7406\u4E0E\u63A5\u7EBF\u6765\u6E90</button></div><h3>\u6765\u6E90\u8BE6\u60C5</h3><pre>' + esc(jsonText(record.details)) + '</pre><h3>\u6765\u6E90\u8BF4\u660E</h3><p class="da-copy">' + (impact.length ? impact.map(esc).join("\u3001") : "\u4EE5\u539F\u6765\u6E90\u53CA\u516C\u5F00\u5165\u53E3\u4E3A\u51C6\u3002") + "</p>";
    } else {
      const approved = APPROVED_USAGE[record.id];
      const steps = approved?.steps || (Array.isArray(record.details.steps) ? record.details.steps : []);
      const usage = steps.length ? '<ul class="da-steps">' + steps.map((step, index) => "<li><b>" + (index + 1) + "</b><span>" + esc(step) + "</span></li>").join("") + "</ul>" : '<p class="da-copy">' + esc(record.summary || "\u6765\u6E90\u6CA1\u6709\u63D0\u4F9B\u8FDB\u4E00\u6B65\u7684\u4F7F\u7528\u6B65\u9AA4\u3002") + "</p>";
      const entry = approved?.entry || record.publicEntry || "\u6765\u6E90\u672A\u63D0\u4F9B\u516C\u5F00\u5165\u53E3";
      const sourceLimits = [];
      if (record.details.scope) sourceLimits.push("\u6765\u6E90\u58F0\u660E\u7684\u4F5C\u7528\u57DF\uFF1A" + record.details.scope);
      if (record.details.config_owner) sourceLimits.push("\u6765\u6E90\u58F0\u660E\u7684\u914D\u7F6E\u5F52\u5C5E\uFF1A" + record.details.config_owner);
      if (!publicDemoType(record)) sourceLimits.push("\u6CA1\u6709\u516C\u5F00\u8FD0\u884C\u6F14\u793A\uFF1B\u8FD0\u884C\u72B6\u6001\u4E3A " + displayedRuntime(record));
      const limit = approved?.limit || (typeof record.details.limit === "string" ? record.details.limit : sourceLimits.length ? sourceLimits.join("\uFF1B") + "\u3002\u6765\u6E90\u672A\u63D0\u4F9B\u8FDB\u4E00\u6B65\u6743\u9650\u6216\u53C2\u6570\u7EA6\u5B9A\uFF0C\u8BF7\u6309\u516C\u5F00\u5165\u53E3\u6838\u5BF9\u3002" : "\u6765\u6E90\u672A\u63D0\u4F9B\u8FDB\u4E00\u6B65\u4F7F\u7528\u8FB9\u754C\uFF1B\u8BF7\u5148\u6838\u5BF9\u516C\u5F00\u5165\u53E3\uFF0C\u4E0D\u636E\u6B64\u8BA4\u5B9A\u5DF2\u53EF\u8FD0\u884C\u3002");
      panel.innerHTML = usage + '<h3>\u516C\u5F00\u5165\u53E3</h3><p class="da-path">' + esc(entry) + '</p><h3>\u4F7F\u7528\u8FB9\u754C</h3><p class="da-copy">' + esc(limit) + "</p>";
    }
  }
  function renderDetail() {
    const record = findRecord(state.selectedId);
    if (!record || record.category === "\u63A5\u53E3") {
      by(root, "da-detail", instance).hidden = true;
      state.view = "home";
      return;
    }
    by(root, "da-detail", instance).hidden = state.view !== "detail";
    by(root, "da-back", instance).textContent = "\u2190 \u8FD4\u56DE" + (state.mode === "purpose" ? "\u6309\u7528\u9014\u627E" : "\u770B\u6548\u679C");
    by(root, "da-kind", instance).textContent = (publicDemoType(record) ? "\u516C\u5F00\u63A7\u4EF6\u793A\u4F8B \xB7 \u6837\u4F8B\u6570\u636E \xB7 " : "\u6765\u6E90\u4E0E\u7EC4\u5408\u793A\u610F \xB7 ") + record.category;
    by(root, "da-title", instance).textContent = displayTitle(record);
    by(root, "da-description", instance).textContent = displayEffect(record);
    by(root, "da-asset-name", instance).textContent = displayName(record);
    by(root, "da-status", instance).innerHTML = ["\u6765\u6E90\u4FEE\u8BA2 " + record.source.revision, "\u8FD0\u884C\u72B6\u6001 \xB7 " + displayedRuntime(record), ...record.purposeTags].map((value) => "<span>" + esc(value) + "</span>").join("");
    by(root, "da-ai", instance).dataset.recordId = record.id;
    by(root, "da-preview", instance).dataset.recordId = record.id;
    cleanupEffects();
    renderGalleryDetail(record);
    renderAssetPanel(record);
  }
  function render() {
    if (state.destroyed) return;
    if (state.view !== "detail") cleanupEffects();
    root.dataset.view = state.view;
    root.dataset.mode = state.mode;
    root.querySelectorAll("[data-mode]").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.mode === state.mode)));
    const search = by(root, "da-search", instance);
    if (search.value !== state.query) search.value = state.query;
    by(root, "da-search", instance).disabled = !state.snapshot;
    renderCategories();
    const categories = by(root, "da-categories", instance);
    categories.querySelectorAll("[data-kind]").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.kind === state.category)));
    by(root, "da-gallery", instance).hidden = state.mode !== "gallery" || state.view === "detail";
    by(root, "da-purpose", instance).hidden = state.mode !== "purpose" || state.view === "detail";
    by(root, "da-interfaces", instance).hidden = state.mode !== "interfaces";
    by(root, "da-machine", instance).hidden = state.mode !== "machine";
    by(root, "da-rules", instance).hidden = state.mode !== "rules";
    by(root, "da-detail", instance).hidden = state.view !== "detail";
    const refreshButton = root.querySelector("[data-refresh-snapshot]");
    if (refreshButton) refreshButton.disabled = state.status === "loading";
    const explanation = state.snapshot ? (hosted ? "\u6700\u8FD1\u4E00\u6B21\u6765\u6E90\u5FEB\u7167\u4FEE\u8BA2 " : "\u8D44\u6599\u4FEE\u8BA2 ") + state.snapshot.revision + " \xB7 \u8FD0\u884C\u72B6\u6001\u4FDD\u7559\u6765\u6E90\u539F\u503C\u3002" : state.message || "\u6B63\u5728\u8BFB\u53D6\u6765\u6E90\u8D44\u6599\u2026";
    by(root, "da-summary", instance).textContent = explanation;
    renderGallery();
    renderPurposes();
    renderInterfaces();
    renderMachine();
    renderRules();
    if (state.view === "detail") renderDetail();
  }
  function selectedRecordFromButton(button) {
    return findRecord(button.dataset.recordId || button.dataset.asset || button.dataset.interface || "");
  }
  function openSourceAction(button) {
    const item = selectedRecordFromButton(button) || rules().find((rule) => rule.id === button.dataset.ruleId) || null;
    const kind = button.dataset.openReference || "source";
    const reference = kind === "governance" ? item?.details?.governanceReference || item?.source?.reference : kind === "test" ? item?.details?.testReference || item?.publicEntry || item?.source?.reference : item?.source?.reference;
    showReference(reference, kind, item);
  }
  function copyRecord(id) {
    const record = findRecord(id);
    if (!record) return;
    const text = jsonText(buildAiView(record));
    openCopyModal("\u540C\u6E90\u7ED3\u6784\u5316\u8D44\u6599", text);
  }
  function onClick(event) {
    const button = event.target.closest("button");
    if (!button || !root.contains(button)) return;
    if (button.hasAttribute("data-refresh-snapshot")) {
      void reload();
      return;
    }
    if (button.dataset.mode) {
      state.mode = MODES.includes(button.dataset.mode) ? button.dataset.mode : "interfaces";
      state.view = "home";
      state.interfacePage = "list";
      state.providerId = "";
      state.interfaceId = "";
      render();
      button.focus();
      return;
    }
    if (button.dataset.kind) {
      state.category = button.dataset.kind;
      state.galleryPage = 1;
      render();
      by(root, "da-categories", instance).querySelector('[data-kind="' + CSS.escape(state.category) + '"]')?.focus();
      return;
    }
    if (button.dataset.asset) {
      const record = findRecord(button.dataset.asset);
      if (!record) return;
      if (record.category === "\u63A5\u53E3") {
        state.mode = "interfaces";
        state.interfacePage = "detail";
        state.interfaceId = record.id;
        state.providerId = record.details.providerId;
        state.interfaceTab = "human";
      } else {
        state.selectedId = record.id;
        state.view = "detail";
        state.assetTab = "use";
      }
      render();
      return;
    }
    if (button.dataset.provider) {
      state.providerId = button.dataset.provider;
      state.interfacePage = "provider";
      render();
      return;
    }
    if (button.dataset.interface) {
      const record = findRecord(button.dataset.interface);
      if (!record) return;
      state.interfaceId = record.id;
      state.providerId = record.details.providerId;
      state.interfacePage = "detail";
      state.interfaceTab = "human";
      render();
      return;
    }
    if (button.dataset.diTab) {
      state.interfaceTab = button.dataset.diTab;
      renderInterfaces();
      return;
    }
    if (button.dataset.tab) {
      state.assetTab = button.dataset.tab;
      renderAssetPanel(findRecord(state.selectedId));
      return;
    }
    if (button.dataset.openReference) {
      void openSourceAction(button);
      return;
    }
    if (button.dataset.openConsumer !== void 0) {
      const record = findRecord(button.dataset.recordId);
      const index = Number(button.dataset.openConsumer);
      const consumer = record?.details?.consumers?.[index];
      if (record && Number.isSafeInteger(index) && typeof consumer?.file === "string") {
        showReference(consumer.file, "consumer", record, {
          symbol: typeof consumer.symbol === "string" ? consumer.symbol : "",
          note: typeof consumer.note === "string" ? consumer.note : ""
        });
      }
      return;
    }
    if (button.id === "di-governance-95-" + instance) {
      const view = by(root, "di-governance-summary", instance);
      view.hidden = !view.hidden;
      return;
    }
    if (button.id === "di-provider-back-95-" + instance) {
      state.interfacePage = "list";
      state.providerId = "";
      renderInterfaces();
      return;
    }
    if (button.id === "di-back-95-" + instance) {
      state.interfacePage = currentProvider() ? "provider" : "list";
      state.interfaceId = "";
      renderInterfaces();
      return;
    }
    if (button.id === "da-back-95-" + instance) {
      state.view = "home";
      render();
      return;
    }
    if (button.id === "da-ai-95-" + instance) {
      const record = findRecord(button.dataset.recordId);
      if (record) openCopyModal("\u4EA4\u7ED9AI\u5F15\u7528", "\u8BF7\u4F9D\u636E\u540C\u4E00\u6765\u6E90\u8D44\u6599\u56DE\u7B54\uFF0C\u4E0D\u8865\u9020\u672A\u77E5\u5B57\u6BB5\uFF1B\u8FD0\u884C\u72B6\u6001\u6CBF\u539F\u503C\u4FDD\u7559\u3002\n\n" + jsonText(buildAiView(record)));
      return;
    }
    if (button.id === "da-preview-95-" + instance) {
      copyRecord(button.dataset.recordId);
      return;
    }
    if (button.dataset.copyRecord) {
      copyRecord(button.dataset.copyRecord);
      return;
    }
    if (button.dataset.openRule) {
      const rule = rules().find((item) => item.id === button.dataset.openRule);
      if (rule) showReference(rule.source.reference, "source", rule);
      return;
    }
    if (button.dataset.copyGuidance !== void 0) {
      const guidance = hosted ? "\u590D\u7528\u5DF2\u6279\u51C6\u5BA2\u6237\u7AEF \u2192 \u5BBF\u4E3B\u4F9D\u636E\u771F\u5B9E\u5BA2\u6237\u7AEF\u8EAB\u4EFD\u6821\u9A8C\u8BBF\u95EE \u2192 \u5148\u8BFB\u53D6\u516D\u4EFD\u6700\u65B0\u89C4\u8303\u5168\u6587 \u2192 \u67E5\u627E\u548C\u5F15\u7528\u8D44\u4EA7\u3002\n\n\u5BBF\u4E3B\u63A5\u53E3\u5DF2\u63A5\u901A\uFF1B\u8DE8\u5B9E\u4F8B\u6388\u6743\u672A\u6838\u9A8C\u3002\u8FD9\u4EFD\u8BF4\u660E\u4E0D\u5305\u542B\u51ED\u636E\uFF0C\u4E5F\u4E0D\u65B0\u589E\u5BA1\u6279\u3002\u4EFB\u52A1\u5199\u5165\u3001\u6CBB\u7406\u4FEE\u6539\u3001\u6587\u4EF6\u6743\u9650\u548C\u53D1\u5E03\u4ECD\u6CBF\u539F\u5165\u53E3\u3002" : "\u590D\u7528\u5DF2\u6279\u51C6\u5BA2\u6237\u7AEF \u2192 \u540E\u53F0\u767B\u8BB0\u5BF9\u8BDD \u2192 \u8BFB\u53D6\u6700\u65B0\u89C4\u8303 \u2192 \u67E5\u627E\u548C\u5F15\u7528\u8D44\u4EA7\u3002\n\n\u4EFB\u52A1\u5199\u5165\u3001\u6CBB\u7406\u4FEE\u6539\u3001\u6587\u4EF6\u6743\u9650\u548C\u53D1\u5E03\u4ECD\u6CBF\u539F\u5165\u53E3\u3002\u516C\u5F00\u9274\u6743\u901A\u9053\u5F85\u63A5\u901A\uFF1B\u8FD9\u4EFD\u8BF4\u660E\u4E0D\u5305\u542B\u51ED\u636E\uFF0C\u4E5F\u4E0D\u4EE3\u8868\u5BBF\u4E3B\u8EAB\u4EFD\u6216\u6743\u9650\u5DF2\u7ECF\u63A5\u901A\u3002";
      openCopyModal("AI\u63A5\u5165\u7EA6\u5B9A", guidance);
      return;
    }
    if (button.dataset.demoEmpty) {
      state.demoEmpty = button.dataset.demoEmpty === "true";
      state.demoPage = 1;
      renderDetail();
      return;
    }
    if (button.dataset.demoNotice) {
      state.demoNotice = button.dataset.demoNotice;
      renderDetail();
      return;
    }
    if (button.id === "da-close-95-" + instance) {
      closeModal();
      return;
    }
    if (button.id === "da-copy-95-" + instance) {
      const text = by(root, "da-modal-body", instance).querySelector("textarea")?.value || state.modalText;
      void copyText(text);
    }
  }
  async function copyText(text) {
    const modalGeneration = state.modalGeneration;
    const stillCurrent = () => !state.destroyed && modalGeneration === state.modalGeneration && !by(root, "da-modal-shade", instance).hidden;
    try {
      if (!globalThis.navigator?.clipboard?.writeText) throw new Error("clipboard_unavailable");
      await globalThis.navigator.clipboard.writeText(text);
      if (stillCurrent()) by(root, "da-copy-result", instance).textContent = "\u5DF2\u590D\u5236\u3002";
    } catch {
      if (!stillCurrent()) return;
      const textarea = by(root, "da-modal-body", instance).querySelector("textarea");
      if (textarea) {
        textarea.focus();
        textarea.select();
      }
      by(root, "da-copy-result", instance).textContent = "\u5DF2\u9009\u4E2D\uFF0C\u8BF7\u6309 \u2318C / Ctrl+C \u590D\u5236\u3002";
    }
  }
  function onInput(event) {
    if (event.target.id === "da-search-95-" + instance) {
      state.query = event.target.value;
      state.galleryPage = 1;
      if (state.view === "detail") state.view = "home";
      render();
    } else if (event.target.id === "di-search-95-" + instance) {
      state.interfaceQuery = event.target.value;
      state.interfacePage = "list";
      state.providerId = "";
      state.interfaceId = "";
      renderInterfaces();
    }
  }
  function onChange(event) {
    if (event.target.id === "di-filter-95-" + instance) {
      state.declaration = event.target.value;
      state.interfacePage = "list";
      state.providerId = "";
      state.interfaceId = "";
      renderInterfaces();
    } else if (event.target.id === "da-machine-select-95-" + instance) {
      state.aiId = event.target.value;
      renderMachine();
    }
  }
  function onKeydown(event) {
    const modal = by(root, "da-modal-shade", instance);
    if (modal.hidden) return;
    if (event.key === "Escape") {
      closeModal();
      return;
    }
    if (event.key === "Tab") {
      const controls = [...modal.querySelectorAll("button:not([hidden]),textarea")];
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    }
  }
  root.addEventListener("click", onClick, { signal: lifecycle.signal });
  root.addEventListener("input", onInput, { signal: lifecycle.signal });
  root.addEventListener("change", onChange, { signal: lifecycle.signal });
  root.addEventListener("keydown", onKeydown, { signal: lifecycle.signal });
  root.addEventListener("click", (event) => {
    if (event.target === by(root, "da-modal-shade", instance)) closeModal();
  }, { signal: lifecycle.signal });
  const interfaceTarget = initialInterface && typeof initialInterface === "object" && [Object.prototype, null].includes(Object.getPrototypeOf(initialInterface)) ? { id: initialInterface.id, revision: initialInterface.revision } : initialInterface;
  let interfaceTargetResult = resolveInterfaceTarget(null, interfaceTarget);
  function applyInterfaceTarget() {
    interfaceTargetResult = resolveInterfaceTarget(state.snapshot, interfaceTarget);
    if (interfaceTarget === void 0) return;
    state.mode = "interfaces";
    state.view = "home";
    state.interfaceId = "";
    state.providerId = "";
    state.interfacePage = "list";
    if (interfaceTargetResult.ok) {
      state.interfaceId = interfaceTargetResult.id;
      state.providerId = interfaceTargetResult.providerId;
      state.interfacePage = "detail";
      state.interfaceTab = "human";
    }
  }
  async function reload() {
    if (state.destroyed) return false;
    const requestGeneration = ++state.requestGeneration;
    const modalWasOpen = clearModal();
    const previous = state.snapshot;
    state.snapshot = null;
    interfaceTargetResult = resolveInterfaceTarget(null, interfaceTarget);
    state.status = "loading";
    state.message = "\u6B63\u5728\u8BFB\u53D6\u6765\u6E90\u8D44\u6599\u2026";
    state.selectedId = "";
    state.aiId = "";
    state.interfaceId = "";
    state.providerId = "";
    state.interfacePage = "list";
    cleanupEffects();
    render();
    if (modalWasOpen) root.querySelector('[data-mode="interfaces"]')?.focus();
    const result = await reader.reload();
    if (state.destroyed || requestGeneration !== state.requestGeneration || result.status === "stale") return false;
    if (result.status === "ready") {
      state.snapshot = result.snapshot;
      state.status = "ready";
      state.message = "";
      state.selectedId = genericRecords()[0]?.id || "";
      state.aiId = records().find((record) => record.id === "ui:pagination")?.id || records()[0]?.id || "";
      if (snapshotsDiffer(previous, state.snapshot)) state.galleryPage = 1;
      applyInterfaceTarget();
      render();
      return true;
    }
    state.snapshot = null;
    state.status = "unavailable";
    state.message = result.message;
    applyInterfaceTarget();
    render();
    return false;
  }
  function destroy() {
    if (state.destroyed) return;
    state.destroyed = true;
    interfaceTargetResult = resolveInterfaceTarget(null, interfaceTarget);
    lifecycle.abort();
    reader.destroy();
    cleanupEffects();
    element.replaceChildren();
    if (mountedInstances.get(element) === handle) mountedInstances.delete(element);
  }
  if (hosted) {
    const ownerDocument = element.ownerDocument;
    ownerDocument?.addEventListener("visibilitychange", () => {
      if (ownerDocument.visibilityState === "visible" && !state.destroyed) void reload();
    }, { signal: lifecycle.signal });
  }
  const ready = reload();
  handle = Object.freeze({
    ready,
    reload,
    destroy,
    getInterfaceTargetResult: () => interfaceTargetResult
  });
  mountedInstances.set(element, handle);
  return handle;
}

// plugins/development_assets/ui/hosted.mjs
function abortError() {
  return new DOMException("\u8C03\u7528\u5DF2\u53D6\u6D88\u6216\u9875\u9762\u5DF2\u79BB\u5F00", "AbortError");
}
function ensureActive(signal) {
  if (signal?.aborted) throw abortError();
}
function publicError(response) {
  const detail = response?.error;
  if (typeof detail === "string" && detail) return detail;
  if (detail && typeof detail === "object") {
    const message = typeof detail.message === "string" && detail.message ? detail.message : "";
    const code = typeof detail.code === "string" && detail.code ? ` (${detail.code})` : "";
    return `${message}${code}` || "\u5BBF\u4E3B\u62D2\u7EDD\u4E86\u5F00\u53D1\u8D44\u4EA7\u8BF7\u6C42";
  }
  return typeof response?.message === "string" && response.message ? response.message : "\u5BBF\u4E3B\u6CA1\u6709\u8FD4\u56DE\u53EF\u7528\u7684\u5F00\u53D1\u8D44\u4EA7\u8D44\u6599";
}
async function invokeDevelopmentAssets(client, payload, { signal } = {}) {
  if (!client || typeof client.invoke !== "function") throw new Error("\u5BBF\u4E3B\u672A\u63D0\u4F9B\u516C\u5F00 invoke \u5BA2\u6237\u7AEF");
  ensureActive(signal);
  const response = await client.invoke(payload, { readOnly: true, signal });
  ensureActive(signal);
  if (!response || response.ok !== true) throw new Error(publicError(response));
  return response.result;
}
function createHostedSnapshotLoader(client) {
  return async ({ signal } = {}) => {
    await invokeDevelopmentAssets(client, { action: "rules_read" }, { signal });
    ensureActive(signal);
    return invokeDevelopmentAssets(client, { action: "snapshot" }, { signal });
  };
}
function createHostedRuleOpener(client, { signal, isActive = () => true } = {}) {
  return async (reference) => {
    if (typeof reference !== "string" || !reference) return false;
    try {
      const result = await invokeDevelopmentAssets(client, { action: "rules_read" }, { signal });
      ensureActive(signal);
      if (!isActive()) return null;
      const rule = result?.rules?.find((item) => item?.source?.reference === reference);
      if (!rule || typeof rule.text !== "string") return false;
      return { title: rule.name, text: rule.text, reference, source: rule.source };
    } catch (error) {
      if (signal?.aborted || error?.name === "AbortError" || !isActive()) return null;
      return {
        title: "\u89C4\u8303\u5168\u6587\u8BFB\u53D6\u5931\u8D25",
        text: error instanceof Error ? error.message : String(error),
        reference,
        source: null
      };
    }
  };
}
function mountDevelopmentAssetsAdmin(element, { client, ...options } = {}) {
  if (!element || typeof element.replaceChildren !== "function") throw new TypeError("mount_element_required");
  if (!client || typeof client.invoke !== "function") throw new TypeError("hosted_client_required");
  const lifecycle = new AbortController();
  const loader = createHostedSnapshotLoader(client);
  let mounted;
  let closed = false;
  let hostError = null;
  const currentSignal = (signal) => signal ? AbortSignal.any([lifecycle.signal, signal]) : lifecycle.signal;
  const loadSnapshot = async ({ signal } = {}) => {
    const combined = currentSignal(signal);
    try {
      const snapshot = await loader({ signal: combined });
      if (closed || combined.aborted) throw abortError();
      hostError = null;
      element.querySelector("[data-hosted-error]")?.remove();
      return snapshot;
    } catch (error) {
      if (closed || combined.aborted) throw abortError();
      hostError = error instanceof Error ? error : new Error(String(error));
      throw hostError;
    }
  };
  const showHostError = () => {
    if (closed || !hostError) return;
    element.querySelector("[data-hosted-error]")?.remove();
    const panel = element.ownerDocument.createElement("section");
    panel.dataset.hostedError = "true";
    panel.className = "da-demo";
    panel.setAttribute("role", "alert");
    const heading = element.ownerDocument.createElement("strong");
    heading.textContent = "\u5F00\u53D1\u8D44\u4EA7\u6765\u6E90\u8BFB\u53D6\u5931\u8D25";
    const message = element.ownerDocument.createElement("p");
    message.textContent = hostError.message || "\u5BBF\u4E3B\u6CA1\u6709\u8FD4\u56DE\u53EF\u7528\u8D44\u6599\u3002";
    const retry = element.ownerDocument.createElement("button");
    retry.type = "button";
    retry.textContent = "\u91CD\u8BD5";
    retry.addEventListener("click", async () => {
      retry.disabled = true;
      hostError = null;
      const ok = await mounted?.reload();
      if (!ok && hostError) showHostError();
      if (retry.isConnected) retry.disabled = false;
    });
    panel.append(heading, message, retry);
    element.firstElementChild?.prepend(panel);
  };
  const onOpenSource = createHostedRuleOpener(client, {
    signal: lifecycle.signal,
    isActive: () => !closed
  });
  mounted = mountDevelopmentAssets(element, {
    ...options,
    loadSnapshot,
    onOpenSource,
    hosted: true,
    preview: false
  });
  void mounted.ready.then((ok) => {
    if (!ok && hostError) showHostError();
  });
  const destroy = mounted.destroy;
  return Object.freeze({
    ready: mounted.ready,
    getInterfaceTargetResult: mounted.getInterfaceTargetResult,
    reload: async () => {
      hostError = null;
      const ok = await mounted.reload();
      if (!ok && hostError) showHostError();
      return ok;
    },
    destroy() {
      if (closed) return;
      closed = true;
      lifecycle.abort();
      element.querySelector("[data-hosted-error]")?.remove();
      destroy.call(mounted);
    }
  });
}
export {
  createHostedRuleOpener,
  createHostedSnapshotLoader,
  invokeDevelopmentAssets,
  mountDevelopmentAssetsAdmin
};
