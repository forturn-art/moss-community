/** Application feedback plugin UI. */
const UI_VERSION = '0.8.11';

const mounted = new WeakMap();

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, onClick, className = 'ov-btn') {
  const node = el('button', className, label);
  node.type = 'button';
  node.addEventListener('click', onClick);
  return node;
}

const styles = `
.dsh-overlay{font:13px/1.45 system-ui,sans-serif;color:#142033;padding:4px 2px 8px}
.dsh-overlay .ov-btn{appearance:none;border:1px solid #b7c4d6;background:#f7f9fc;border-radius:8px;padding:6px 10px;cursor:pointer;margin:0;font:inherit}
.dsh-overlay .ov-btn.primary{background:#0b6bcb;border-color:#0b6bcb;color:#fff}
.dsh-overlay .ov-btn:disabled{opacity:.5;cursor:not-allowed}
.dsh-overlay .ov-btn.primary:disabled{background:#9bb8d9;border-color:#9bb8d9;color:#fff;opacity:1}
.dsh-overlay h3{margin:8px 0 4px;font-size:13px}
.dsh-overlay .fb-field{display:block;width:100%;box-sizing:border-box;margin:6px 0 10px;border:1px solid #c9d3e0;border-radius:8px;padding:8px;font:13px/1.45 system-ui,sans-serif;resize:vertical}
.dsh-overlay .fb-field:focus{outline:3px solid rgba(11,107,203,.18);border-color:#0b6bcb}
.dsh-overlay .fb-row{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0}
.dsh-overlay .fb-actions{display:flex;justify-content:flex-end;gap:8px;margin:16px 0 0}
.dsh-overlay .fb-label{display:block;color:#65738a;font-size:12px;margin:10px 0 0}
.dsh-overlay .fb-issue{border:1px solid #e2e8f0;border-radius:10px;padding:12px;margin:10px 0;background:#fff}
.dsh-overlay .fb-issue-head{display:flex;justify-content:space-between;align-items:center;gap:12px}
.dsh-overlay .fb-issue>summary{cursor:pointer;list-style:none}.dsh-overlay .fb-issue>summary::-webkit-details-marker{display:none}.dsh-overlay .fb-issue:not([open]){padding:8px 10px;margin:6px 0}.dsh-overlay .fb-issue-preview{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;flex:1;color:var(--ink-2,#65738a);font-size:12px}.dsh-overlay .fb-issue-expected{margin-top:10px;color:var(--ink-2,#65738a)}.dsh-overlay .fb-issue-expected>summary{cursor:pointer;font-size:12px}.dsh-overlay .fb-comment-actions{display:flex;justify-content:flex-end;gap:8px;margin-top:10px}
.dsh-overlay .fb-delete{border:0;background:transparent;padding:3px 0;color:#68758a;font-size:12px}
.dsh-overlay .fb-issue-source{max-height:48px;overflow:auto;white-space:pre-wrap;color:#8892a2;font-size:12px;line-height:1.5;margin-top:5px}
.dsh-overlay .fb-issue .fb-field{margin:4px 0 0;min-height:56px}
.dsh-overlay .fb-extra{margin:12px 0 0;color:#68758a;font-size:12px}
.dsh-overlay .fb-extra>summary{cursor:pointer;width:max-content}
.dsh-overlay .fb-section{border:1px solid #d7dee8;border-radius:9px;padding:8px;margin:8px 0}
.dsh-overlay .fb-summary{margin:6px 0 10px}
.dsh-overlay .fb-table-wrap{max-width:100%;overflow:auto;margin:8px 0}
.dsh-overlay .fb-table{width:100%;min-width:620px;border-collapse:collapse;font-size:12px}
.dsh-overlay .fb-table th,.dsh-overlay .fb-table td{padding:7px 8px;border-bottom:1px solid #e2e8f0;text-align:left;vertical-align:top}
.dsh-overlay .fb-table th{background:#f6f8fb;font-weight:600;white-space:nowrap}
.dsh-overlay .fb-table .fb-table-description{min-width:220px;white-space:normal;overflow-wrap:anywhere}
.dsh-overlay .fb-table-id{border:0;background:none;padding:0;color:#0b6bcb;text-decoration:underline;cursor:pointer;font:inherit}
.dsh-overlay .fb-item{display:block;width:100%;text-align:left;margin:4px 0;padding:7px 8px;border:1px solid #d7dee8;border-radius:7px;background:#fff;cursor:pointer}
.dsh-overlay .fb-item[aria-current="true"]{border-color:#0b6bcb;background:#f4f8fd}
.dsh-overlay .fb-inline{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.dsh-overlay .fb-inline select{border:1px solid #c9d3e0;border-radius:7px;padding:5px}
.dsh-overlay .fb-details{margin:8px 0;font-size:12px;color:#5b6b7c}
.dsh-overlay .fb-details summary{cursor:pointer}
.dsh-overlay .fb-details pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:180px;overflow:auto;background:#f6f8fb;border-radius:7px;padding:8px}
.dsh-overlay .fb-quote{white-space:pre-wrap;overflow-wrap:anywhere;background:#f6f8fb;border-radius:7px;padding:8px;margin:5px 0;color:#334155}
.dsh-overlay .fb-message{border-top:1px solid #e2e8f0;padding-top:6px;margin-top:6px}
.dsh-overlay .fb-pre{white-space:pre-wrap;overflow-wrap:anywhere;font:11px/1.4 ui-monospace,menlo,monospace;max-height:180px;overflow:auto;background:#f6f8fb;border-radius:7px;padding:8px}
.dsh-overlay .fb-note{color:#5b6b7c;font-size:12px;line-height:1.5;margin:6px 0}
.dsh-overlay .fb-error{color:#b42318;font-size:12px;white-space:pre-wrap;margin:6px 0}
.dsh-overlay .fb-success{color:#0b6b3a;font-size:12px;white-space:pre-wrap;margin:6px 0}
.dsh-overlay.fb-admin{box-sizing:border-box;width:100%;padding:24px;background:var(--bg,#f6f7f9);color:var(--ink,#202b3d);font:13px/1.5 system-ui,sans-serif}
.dsh-overlay.fb-admin .fb-admin-title{margin:0 0 24px;color:var(--ink,#202b3d);font-size:22px;line-height:1.4;font-weight:600}
.dsh-overlay.fb-admin .fb-admin-nav{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 16px}
.dsh-overlay.fb-admin .fb-admin-toolbar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:0 0 12px}
.dsh-overlay.fb-admin .fb-admin-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.dsh-overlay.fb-admin .fb-admin-filter{display:flex;align-items:center;gap:8px;color:var(--ink-2,#68758a);font-size:12px;font-weight:600}
.dsh-overlay.fb-admin .fb-admin-filter select{min-height:36px;padding:7px 10px;border:1px solid var(--border,#e6eaf0);border-radius:8px;background:var(--card,#fff);color:var(--ink,#202b3d);font:13px system-ui,sans-serif}
.dsh-overlay .fb-origin{display:flex;flex-direction:column;gap:2px;min-width:0;line-height:1.4}
.dsh-overlay .fb-origin-detail{color:var(--ink-3,#8892a2);font-size:12px;font-weight:400;white-space:normal}
.dsh-overlay.fb-admin .ov-btn{min-height:36px;padding:8px 12px;border-color:var(--border,#e6eaf0);background:var(--card,#fff);color:var(--ink,#202b3d);font:500 13px/1.3 system-ui,sans-serif}
.dsh-overlay.fb-admin .ov-btn.primary{border-color:var(--accent,#4176e6);background:var(--accent,#4176e6);color:#fff}
.dsh-overlay.fb-admin .ov-btn:focus-visible,.dsh-overlay.fb-admin .fb-table-id:focus-visible,.dsh-overlay.fb-admin .fb-field:focus-visible{outline:3px solid var(--accent-soft,#edf3fe);outline-offset:2px}
.dsh-overlay.fb-admin .fb-admin-content{box-sizing:border-box;padding:20px;border:1px solid var(--border,#e6eaf0);border-radius:12px;background:var(--card,#fff)}
.dsh-overlay.fb-admin .fb-table-wrap{max-width:100%;margin:0;overflow:auto}
.dsh-overlay.fb-admin .fb-table{width:100%;min-width:740px;table-layout:fixed;border-collapse:collapse;background:var(--card,#fff);color:var(--ink,#202b3d);font-size:13px}
.dsh-overlay.fb-admin .fb-table th,.dsh-overlay.fb-admin .fb-table td{padding:12px 10px;border-bottom:1px solid var(--border,#e6eaf0);text-align:left;vertical-align:middle}
.dsh-overlay.fb-admin .fb-table th{background:var(--bg,#f6f7f9);color:var(--ink-2,#68758a);font-size:12px;font-weight:600}
.dsh-overlay.fb-admin .fb-table th:nth-child(1),.dsh-overlay.fb-admin .fb-table td:nth-child(1){width:126px}
.dsh-overlay.fb-admin .fb-table th:nth-child(2),.dsh-overlay.fb-admin .fb-table td:nth-child(2){width:100px}
.dsh-overlay.fb-admin .fb-table th:nth-child(4),.dsh-overlay.fb-admin .fb-table td:nth-child(4){width:172px;white-space:nowrap}
.dsh-overlay.fb-admin .fb-table th:nth-child(5),.dsh-overlay.fb-admin .fb-table td:nth-child(5){width:100px;white-space:nowrap}
.dsh-overlay.fb-admin .fb-table td{color:var(--ink-2,#68758a)}
.dsh-overlay.fb-admin .fb-table td.fb-table-description{min-width:220px;color:var(--ink,#202b3d);white-space:normal;overflow-wrap:anywhere}
.dsh-overlay.fb-admin .fb-table-id{border:0;border-radius:5px;padding:3px 5px;background:transparent;color:var(--accent,#4176e6);font:600 12px/1.35 ui-monospace,monospace;text-decoration:none;white-space:nowrap;cursor:pointer}
.dsh-overlay.fb-admin .fb-table-id:hover,.dsh-overlay.fb-admin .fb-table-id[aria-current="true"]{background:var(--accent-soft,#edf3fe);text-decoration:underline}
.dsh-overlay.fb-admin .fb-admin-status-badge{display:inline-flex;align-items:center;max-width:100%;padding:4px 8px;border:1px solid var(--border,#e6eaf0);border-radius:999px;background:var(--bg,#f6f7f9);color:var(--ink-2,#68758a);font-size:12px;font-weight:600;line-height:1.25;white-space:nowrap}
.dsh-overlay.fb-admin .fb-admin-status{font-size:12px;line-height:1.5;margin:0 0 12px}
.dsh-overlay.fb-admin .fb-admin-status[hidden]{display:none}
.dsh-overlay.fb-admin .fb-admin-detail{margin-top:24px;padding-top:20px;border-top:1px solid var(--border,#e6eaf0)}
.dsh-overlay.fb-admin .fb-admin-detail[hidden]{display:none}
.dsh-overlay.fb-admin .fb-admin-detail-body{display:block;margin:0;color:var(--ink,#202b3d);font-size:13px}
.dsh-overlay.fb-admin .fb-admin-detail-body>summary{padding:2px 0 14px;margin:0 0 16px;border-bottom:1px solid var(--border,#e6eaf0);color:var(--ink,#202b3d);font-size:16px;font-weight:600;cursor:pointer}
.dsh-overlay.fb-admin .fb-admin-detail-body .fb-section{margin:14px 0;padding:0;border:0;border-radius:0}
.dsh-overlay.fb-admin .fb-admin-detail-body .fb-section>strong{display:block;margin:0 0 6px;color:var(--ink-2,#68758a);font-size:12px;font-weight:600}
.dsh-overlay.fb-admin .fb-admin-detail-body .fb-quote{margin:0;padding:0;background:transparent;color:var(--ink,#202b3d)}
.dsh-overlay.fb-admin .fb-admin-detail-body .fb-message{border-top:1px solid var(--border,#e6eaf0)}
.dsh-overlay.fb-admin .fb-admin-detail-body .fb-details{margin:14px 0;color:var(--ink-2,#68758a)}
.dsh-overlay.fb-admin .fb-admin-detail-body .fb-details pre{background:var(--bg,#f6f7f9)}
.dsh-overlay.fb-admin .fb-admin-control{display:flex;align-items:center;gap:8px;color:var(--ink-2,#68758a);font-size:12px;font-weight:600}
.dsh-overlay.fb-admin .fb-admin-control select{min-height:36px;padding:7px 10px;border:1px solid var(--border,#e6eaf0);border-radius:8px;background:var(--card,#fff);color:var(--ink,#202b3d);font:13px system-ui,sans-serif}
.dsh-overlay.fb-admin .fb-admin-note-label{display:block;margin:16px 0 6px;color:var(--ink-2,#68758a);font-size:12px;font-weight:600}
.dsh-overlay.fb-admin .fb-field{border-color:var(--border,#e6eaf0);background:var(--card,#fff);color:var(--ink,#202b3d)}
.dsh-overlay.fb-admin .fb-admin-control-row{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-top:12px}
.dsh-overlay.fb-admin .fb-admin-fold{margin:16px 0;border:1px solid var(--border,#e6eaf0);border-radius:10px;background:var(--card,#fff)}
.dsh-overlay.fb-admin .fb-admin-fold>summary{padding:12px 14px;color:var(--ink,#202b3d);font-weight:600;cursor:pointer}
.dsh-overlay.fb-admin .fb-admin-fold-body{padding:0 14px 14px}
.dsh-overlay.fb-admin .fb-admin-access-item{padding:10px;border:1px solid var(--border,#e6eaf0);border-radius:8px;background:var(--bg,#f6f7f9)}
.dsh-overlay.fb-admin .fb-table{min-width:960px}
.dsh-overlay.fb-admin .fb-table th,.dsh-overlay.fb-admin .fb-table td{padding:12px}
.dsh-overlay.fb-admin .fb-table th:nth-child(1),.dsh-overlay.fb-admin .fb-table td:nth-child(1){width:110px}
.dsh-overlay.fb-admin .fb-table th:nth-child(2),.dsh-overlay.fb-admin .fb-table td:nth-child(2){width:144px}
.dsh-overlay.fb-admin .fb-table th:nth-child(4),.dsh-overlay.fb-admin .fb-table td:nth-child(4){width:124px;white-space:normal}
.dsh-overlay.fb-admin .fb-table th:nth-child(5),.dsh-overlay.fb-admin .fb-table td:nth-child(5){width:152px;white-space:nowrap}
.dsh-overlay.fb-admin .fb-table th:nth-child(6),.dsh-overlay.fb-admin .fb-table td:nth-child(6){width:84px;white-space:nowrap}
.dsh-overlay.fb-admin .fb-description-text{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;line-height:1.6}
.dsh-overlay.fb-admin .fb-table .fb-origin-detail{overflow:hidden;white-space:nowrap;text-overflow:ellipsis;max-width:144px}
.dsh-overlay .fb-pagination{display:flex;align-items:center;justify-content:flex-end;gap:8px;flex-wrap:wrap;padding-top:16px}
.dsh-overlay .fb-pagination .fb-note{margin-right:auto}
.dsh-overlay.fb-admin .fb-admin-actions>select{height:36px;border:1px solid var(--border,#e6eaf0);border-radius:8px;background:var(--card,#fff);color:var(--ink,#202b3d);padding:0 10px}
.dsh-overlay.fb-admin .fb-admin-dialog{position:fixed;inset:0;margin:auto;box-sizing:border-box;width:min(1040px,calc(100vw - 32px));max-height:calc(100dvh - 48px);padding:0;border:1px solid var(--border,#e6eaf0);border-radius:14px;background:var(--card,#fff);color:var(--ink,#202b3d);overflow:hidden}
.dsh-overlay.fb-admin .fb-admin-dialog[hidden]{display:none}
.dsh-overlay.fb-admin .fb-admin-dialog::backdrop{background:rgba(15,23,42,.34)}
.dsh-overlay.fb-admin .fb-dialog-header{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:16px 22px;border-bottom:1px solid var(--border,#e6eaf0)}
.dsh-overlay.fb-admin .fb-dialog-header h3{font-size:16px;margin:0}
.dsh-overlay.fb-admin .fb-dialog-scroll{padding:0 22px 22px;max-height:calc(100dvh - 140px);overflow:auto;overscroll-behavior:contain}
.dsh-overlay.fb-admin .fb-admin-dialog .fb-admin-detail{margin:0;padding:18px 0 0;border:0}
@media(max-width:600px){.dsh-overlay.fb-admin .fb-admin-dialog{width:calc(100vw - 16px);max-height:calc(100dvh - 16px)}.dsh-overlay.fb-admin .fb-dialog-header{padding:12px 16px}.dsh-overlay.fb-admin .fb-dialog-scroll{padding:0 16px 16px;max-height:calc(100dvh - 100px)}}

@media(max-width:960px){.dsh-overlay.fb-admin{padding:24px}.dsh-overlay.fb-admin .fb-admin-title{margin-left:32px}}
@media(max-width:600px){.dsh-overlay.fb-admin{padding:16px}.dsh-overlay.fb-admin .fb-admin-content{padding:14px}.dsh-overlay.fb-admin .fb-admin-title{margin-left:32px;margin-bottom:24px}}
`;

function accessFor(identity = {}, workbench = false) {
  const permissions = new Set(identity.permissions || []);
  // Native hosted pages receive host permission names; legacy mounts use internal names.
  // Keep this display gate aligned with HostedDiagnostics.principal; the API enforces scope.
  return { manage: permissions.has('diagnostics.manage')
    || permissions.has('diagnostics:manage') || permissions.has('platform:admin')
    || (workbench && permissions.has('task:manage')) };
}

function feedbackSubmitter(value) {
  const author = value?.submitter;
  return author?.name || author?.account_id || value?.legacy?.submitter || '未记录提交用户';
}

function feedbackStatusLabel(status) {
  if (status === 'open') return '待处理';
  if (status === 'resolved') return '已解决';
  return '状态待核验';
}

function shortFeedbackId(feedbackId) {
  const full = String(feedbackId || '');
  if (full.length <= 12) return full;
  const suffix = full.replace(/[^a-z0-9]/gi, '').slice(-8).toLowerCase();
  return suffix ? `fb_${suffix}` : full;
}

function feedbackOriginParts(origin) {
  const row = origin && typeof origin === 'object' ? origin : {};
  const category = ['website', 'conversation', 'frontend_mark', 'unknown'].includes(row.category) ? row.category : 'unknown';
  const location = ['website', 'conversation', 'unknown'].includes(row.location_kind) ? row.location_kind : 'unknown';
  const verification = ['verified', 'partial', 'reported', 'unrecorded'].includes(row.verification) ? row.verification : 'unrecorded';
  const categoryLabels = {
    website: '网站问题', conversation: '对话问题', frontend_mark: '前台标记', unknown: '入口未记录',
  };
  const locationLabels = { website: '网站位置', conversation: '对话位置', unknown: '位置未记录' };
  const verificationLabels = {
    verified: '服务端已核验', partial: '部分核验', reported: '用户报告，未核验', unrecorded: '核验状态未记录',
  };
  const detail = [locationLabels[location], verificationLabels[verification]];
  if (row.derived === true) detail.push('按已存现场归类');
  return { category: categoryLabels[category], detail: detail.join(' · ') };
}

function feedbackOriginNode(origin) {
  const parts = feedbackOriginParts(origin);
  const node = el('div', 'fb-origin');
  node.append(el('span', 'fb-origin-category', parts.category), el('span', 'fb-origin-detail', parts.detail));
  return node;
}

function feedbackClientBindingKey(clientId, accountId) {
  return JSON.stringify([String(clientId || ''), String(accountId || '')]);
}

function formatFeedbackTime(value) {
  const raw = String(value || '');
  if (!raw) return '未返回';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return raw;
  const pad = (part) => String(part).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

async function call(client, method, payload) {
  if (typeof client?.[method] !== 'function') throw new Error('接口客户端未接入');
  const result = await client[method](payload);
  if (!result || typeof result.ok !== 'boolean') throw new Error('接口返回格式不兼容');
  if (!result.ok) throw new Error(result.error?.message || result.error?.code || '请求失败');
  return result;
}

function formatAnchors(anchors) {
  if (!anchors?.length) return '（无锚点）';
  return anchors.map((a, i) => `${i + 1}. [${a.anchorType}] ${a.label}${a.cssPath ? ' @ ' + a.cssPath : ''}`).join('\n');
}

/** Application feedback is submitted through the existing host overlay. */

function extractConclusion(text) {
  const raw = String(text || '');
  const m = raw.match(/(?:^|\n)\s*结论[:：]\s*([^\n]+)/);
  if (m) return m[1].trim();
  const line = raw.split('\n').map((s) => s.trim()).find(Boolean);
  return line || '';
}

function appendBubble(chatLog, role, text) {
  const b = el('div', `ov-bubble ${role === 'user' ? 'user' : 'assistant'}`, text || '');
  chatLog.append(b);
  chatLog.scrollTop = chatLog.scrollHeight;
}

function renderOpinion(opinion, claim, assistant, mode) {
  opinion.textContent = '';
  const conclusion = (claim && claim.summary) || extractConclusion(assistant) || '（本轮未给出结论句）';
  const verified = !!(claim && claim.verified);
  const tag = el('div', `ov-tag ${verified ? 'ok' : 'bad'}`, verified ? '已证实' : '未证实');
  const body = el('div', '', `结论：${conclusion}`);
  opinion.append(tag, body);
  // secondary lines from assistant
  const extra = String(assistant || '').split('\\n').map((s) => s.trim()).filter((s) => s && !s.startsWith('结论：') && !s.startsWith('结论:'));
  if (extra.length) {
    const p = el('div', '', '');
    p.style.marginTop = '6px';
    p.style.color = '#334155';
    p.style.fontSize = '13px';
    p.textContent = extra.slice(0, 8).join('\n');
    opinion.append(p);
  }
  if (claim) {
    const det = document.createElement('details');
    det.className = 'ov-details';
    const sum = document.createElement('summary');
    sum.textContent = '技术细节';
    const pre = document.createElement('pre');
    pre.textContent = JSON.stringify(claim, null, 2);
    det.append(sum, pre);
    opinion.append(det);
  }
  if (mode && mode !== 'model') {
    const warn = el('div', 'ov-tag bad', `未进入真讨论（mode=${mode}）`);
    opinion.prepend(warn);
  }
}

function newIdempotencyKey() {
  try { if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID(); } catch { /* use local fallback */ }
  return `fb-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

function shellFeedbackDraft(context) {
  const row = context?.draft;
  if (!row || typeof row !== 'object' || row.intent !== 'submit') return null;
  const description = typeof row.description === 'string' ? row.description.trim().slice(0, 4000) : '';
  const expected = typeof row.expected === 'string' ? row.expected.trim().slice(0, 2000) : '';
  const requestId = typeof row.request_id === 'string' ? row.request_id.trim() : '';
  if (!description || !/^[A-Za-z0-9._:-]{1,128}$/.test(requestId)) return null;
  return { description, ...(expected ? { expected } : {}), request_id: requestId, intent: 'submit' };
}

function feedbackContextSnapshot(context, pick) {
  const current = typeof context?.getCurrent === 'function' ? context.getCurrent() : context || {};
  return {
    ...(Number.isFinite(current.mark_revision) ? {mark_revision:current.mark_revision} : {}),
    anchors: (current.anchors || pick?.getAnchors?.() || []).map((anchor) => ({ ...anchor, selection: anchor.selection ? { ...anchor.selection } : undefined, source: anchor.source ? { ...anchor.source } : undefined })),
    ...(current.view ? { view: current.view } : {}),
    ...(current.route ? { route: current.route } : {}),
    ...(current.source && typeof current.source === 'object' ? { source: { ...current.source } } : {}),
    ...(current.location && typeof current.location === 'object' ? { location: { ...current.location } } : {}),
    ...(current.selection && typeof current.selection === 'object' ? { selection: { ...current.selection } } : {}),
    ...(current.anchor && typeof current.anchor === 'object' ? { anchor: { ...current.anchor } } : {}),
  };
}

function feedbackContextPayload(context, pick) {
  const current = typeof context?.getCurrent === 'function' ? context.getCurrent() : context || {};
  const anchor = current.anchor || null;
  const rawSource = anchor?.source
    ? { conversation_id: current.source?.conversation_id, ...anchor.source }
    : current.source || {};
  const source = Object.fromEntries(['conversation_id', 'message_id', 'run_id']
    .map((key) => [key, typeof rawSource[key] === 'string' ? rawSource[key].trim().slice(0, 256) : ''])
    .filter(([, value]) => value));
  const rawLocation = current.location || {};
  const location = Object.fromEntries([
    ['route', rawLocation.route || current.route || current.view],
    ['title', rawLocation.title],
  ].map(([key, value]) => [key, typeof value === 'string' ? value.trim().slice(0, key === 'route' ? 512 : 256) : '']).filter(([, value]) => value));
  const rawSelection = current.selection || anchor?.selection || pick?.getSelection?.();
  const selection = normalizeSelection(rawSelection);
  const anchors = current.anchors || pick?.getAnchors?.() || [];
  const selections = anchors.map((mark) => {
    const selection = normalizeSelection(mark.selection);
    if (!selection) return null;
    const source = Object.fromEntries(['conversation_id', 'message_id', 'run_id']
      .filter((key) => typeof mark.source?.[key] === 'string' && mark.source[key].trim())
      .map((key) => [key, mark.source[key].trim().slice(0, 160)]));
    const route = typeof mark.view === 'string' ? mark.view.slice(0, 512) : null;
    return { selection, ...(Object.keys(source).length ? { source } : {}), ...(route ? { location: { route } } : {}) };
  }).filter(Boolean);
  return {
    ...(Object.keys(source).length ? { source } : {}),
    ...(Object.keys(location).length ? { location } : {}),
    ...(selection && Object.keys(selection).length ? { selection } : {}),
    ...(selections.length ? { selections } : {}),
  };
}

function normalizeSelection(rawSelection) {
  let selection;
  if (rawSelection && typeof rawSelection === 'object') {
    selection = {};
    for (const [key, maxLength] of [
      ['comment', 2000], ['expected', 2000], ['text', 1000], ['label', 120], ['selector', 512], ['tag_name', 32], ['selection_mode', 32],
    ]) {
      const value = rawSelection[key];
      if (typeof value !== 'string' || !value.trim()) continue;
      selection[key] = value.slice(0, maxLength);
      if (key === 'text' && value.length > maxLength) selection.truncated = true;
    }
    const region = rawSelection.region;
    const regionKeys = ['x','y','width','height','viewport_width','viewport_height','scroll_x','scroll_y'];
    if (region && regionKeys.every(key => Number.isFinite(region[key]) && region[key]>=0 && region[key]<=1000000)
      && region.width>=1 && region.height>=1 && region.viewport_width<=16384 && region.viewport_height<=16384
      && region.x+region.width<=region.viewport_width && region.y+region.height<=region.viewport_height) {
      selection.region=Object.fromEntries(regionKeys.map(key=>[key,Math.round(region[key])]));
    }
    for (const key of ['row', 'column']) {
      const value = rawSelection[key];
      if (Number.isInteger(value) && value >= 0 && value <= 100000) selection[key] = value;
    }
    const start = rawSelection.start;
    const end = rawSelection.end;
    if (Number.isInteger(start) && Number.isInteger(end) && start >= 0 && end >= start && end <= 100000) {
      selection.start = start;
      selection.end = end;
    } else if ([start, end, rawSelection.row, rawSelection.column]
      .some((value) => Number.isInteger(value) && (value < 0 || value > 100000))) {
      selection.position_limited = true;
    }
    for (const key of ['truncated', 'position_limited']) {
      if (typeof rawSelection[key] === 'boolean') selection[key] = Boolean(selection[key] || rawSelection[key]);
    }
    if (!Object.keys(selection).length) selection = undefined;
  }
  return selection;
}

function feedbackSceneSignature(context, pick) {
  const current = typeof context?.getCurrent === 'function' ? context.getCurrent() : context || {};
  const payload = feedbackContextPayload(context, pick);
  return JSON.stringify({
    ...(typeof current.view === 'string' && current.view.trim() ? { view: current.view.trim().slice(0, 512) } : {}),
    ...payload,
  });
}


// Only user-authored fields and reported pointers enter browser draft storage.
function storedDraftContext(context, pick) {
  const payload = feedbackContextPayload(context, pick);
  return {
    ...(payload.source ? { source: payload.source } : {}),
    ...(payload.location ? { location: payload.location } : {}),
    ...(payload.selection ? { selection: payload.selection } : {}),
    anchors: (payload.selections || []).slice(0, 20).map((mark) => ({
      selection: mark.selection, ...(mark.source ? { source: mark.source } : {}),
      ...(mark.location?.route ? { view: mark.location.route } : {}),
    })),
  };
}
let draftOrder = 0;
function feedbackEntry() {
  try {
    const location = window.top.location;
    if (location.origin !== window.location.origin || location.pathname !== '/workspace/diagnostics') return null;
    const match = /^\?feedback=(fb_[a-f0-9]{24})(?:&task=(TASK-[0-9]{6,12}))?$/.exec(location.search);
    return match ? { feedback: match[1], task: match[2] } : null;
  } catch { return null; }
}

function workspaceLink(route, label) {
  const link = el('a', 'ov-btn', label);
  link.href = route;
  link.target = '_top';
  return link;
}

function testingReference() {
  try {
    const location = window.top.location;
    if (location.origin !== window.location.origin || location.pathname !== '/workspace/diagnostics') return null;
    const match = /^\?from_test=([a-f0-9]{32})$/.exec(location.search);
    return match ? '/workspace/fde-testing?run=' + match[1] : null;
  } catch { return null; }
}

function mainReplyReference() {
  try {
    const top = window.top.location;
    if (top.origin !== window.location.origin || top.pathname !== '/workspace/diagnostics' || top.search) return null;
    const id = '(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})';
    const match = new RegExp('^#reply=(' + id + ')[.](' + id + ')$').exec(top.hash);
    return match ? { conversation_id: match[1], message_id: match[2] } : null;
  } catch { return null; }
}

function parseMainFeedbackMessage(event, opener, hostname, reply) {
  if (!opener || event.source !== opener) return null;
  const mainOrigins = [
    'http://127.0.0.1:8000', 'http://localhost:8000',
    'http://127.0.0.1:5173', 'http://localhost:5173', 'https://' + hostname,
  ];
  if (!mainOrigins.includes(event.origin)) return null;
  const data = event.data;
  if (data?.type !== 'dsh:feedback-draft:v1' || data.conversation_id !== reply.conversation_id
      || data.message_id !== reply.message_id || typeof data.text !== 'string' || !data.text.trim()) return null;
  if (data.kind === 'downvote' && data.text.length <= 4000) return { description: data.text };
  if (data.kind === 'selection' && data.text.length <= 1000) return {
    selection: { text: data.text, selection_mode: 'text', mode: 'text', label: '主站回复选区', truncated: data.truncated === true },
  };
  return null;
}

function waitForMainFeedbackDraft(reply, accept) {
  const topWindow = window.top;
  const opener = topWindow.opener;
  if (!opener || opener.closed) return null;
  const close = () => {
    clearTimeout(timer);
    topWindow.removeEventListener('message', onMessage);
    if (topWindow.opener === opener) topWindow.opener = null;
  };
  const onMessage = (event) => {
    const draft = parseMainFeedbackMessage(event, opener, topWindow.location.hostname, reply);
    if (!draft) return;
    close();
    accept(draft);
  };
  const timer = setTimeout(() => { close(); accept(null); }, 2000);
  topWindow.addEventListener('message', onMessage);
  // No identifiers or user data go to the opener in this readiness signal.
  opener.postMessage({ type: 'dsh:feedback-ready:v1' }, '*');
  return close;
}

function testingLink(route, label) {
  if (typeof route !== 'string' || !/^\/workspace\/fde-testing\?run=[a-f0-9]{32}$/.test(route)) return null;
  return workspaceLink(route, label);
}

function browserDraftJournal(identity, testingRoute) {
  const scope = [identity.tenant_id, identity.account_id];
  if (testingRoute) scope.push(testingRoute);
  const prefix = `dsh:diagnostics:draft:v1:${JSON.stringify(scope)}:`;
  const created = new Map();
  let storage, error = null;
  try { storage = globalThis.localStorage; if (!storage) throw new Error('unavailable'); }
  catch { error = '当前浏览器未提供可用的本机存储'; }
  const keyFor = (key) => prefix + key;
  const validKey = (key) => typeof key === 'string' && /^[A-Za-z0-9._:-]{1,128}$/.test(key);
  function list() {
    const rows = [];
    if (!storage) return rows;
    try {
      for (let index = 0; index < storage.length; index += 1) {
        const key = storage.key(index);
        if (!key?.startsWith(prefix)) continue;
        try {
          const raw = storage.getItem(key);
          if (!raw || raw.length > 300000) throw new Error('invalid draft size');
          const row = JSON.parse(raw);
          if (row.schema !== 1 || !validKey(row.key) || keyFor(row.key) !== key
            || typeof row.description !== 'string' || row.description.length > 4000
            || typeof row.expected !== 'string' || row.expected.length > 2000
            || !Number.isFinite(row.created_at)) throw new Error('invalid draft');
          const context = storedDraftContext(row.context);
          let retry = null;
          if (row.retry) {
            const value = row.retry;
            if (value.idempotency_key !== row.key || typeof value.prepared_id !== 'string'
              || !value.prepared_id || value.prepared_id.length > 160
              || typeof value.digest !== 'string' || !value.digest || value.digest.length > 256
              || typeof value.description !== 'string' || value.description.length > 4000
              || typeof value.expected !== 'string' || value.expected.length > 2000) throw new Error('invalid retry');
            retry = Object.fromEntries(['prepared_id', 'digest', 'idempotency_key', 'description', 'expected'].map((field) => [field, value[field]]));
          }
          created.set(row.key, row.created_at);
          rows.push({ key: row.key, description: row.description, expected: row.expected,
            context, retry, reportedOnly: row.reportedOnly === true,
            autoSubmit: row.autoSubmit === true, created_at: row.created_at });
        } catch { error = '有草稿无法读取，原本机副本仍保留'; }
      }
    } catch { error = '本机草稿读取失败'; }
    return rows.sort((a, b) => a.created_at - b.created_at || a.key.localeCompare(b.key));
  }
  function write(row) {
    if (!storage) throw new Error(error || '本机存储不可用');
    if (!validKey(row.key)) throw new Error('草稿编号无效');
    const createdAt = created.get(row.key) ?? (draftOrder = Math.max(Date.now(), draftOrder + 1));
    const text = JSON.stringify({ schema: 1, ...row, context: storedDraftContext(row.context), created_at: createdAt });
    if (text.length > 300000) throw new Error('草稿超过本机保存容量');
    storage.setItem(keyFor(row.key), text);
    created.set(row.key, createdAt);
  }
  function remove(key) {
    if (!storage) throw new Error(error || '本机存储不可用');
    storage.removeItem(keyFor(key));
    created.delete(key);
  }
  return { list, write, remove, get error() { return error; } };
}

function mountOverlayPanel(element, options = {}) {
  if (!element || element.nodeType !== 1) throw new TypeError('需要可挂载 DOM 元素');
  mounted.get(element)?.destroy();
  let destroyed = false;
  let preserveDrafts = () => {};
  let prepareSequence = 0;
  let contextVersion = 0;
  let submitSequence = 0;
  let managerSequence = 0;
  let feedbackClientSequence = 0;
  let feedbackDetailSequence = 0;
  let feedbackClientContextVersion = -1;
  let feedbackClientDetailVersion = -1;
  let feedbackClients = [];
  let prepared = null;
  let retryEnvelope = null;
  let receipt = null;
  let snapshotSummaryBase = '';
  let managerCursor = null;
  let managerPage = 0;
  let managerPageCursors = [null];
  let managerPageSize = 20;
  let selectedFeedback = null;
  let unsubContext = null;
  let unsubPickNotice = null;
  let pendingPrepareTimer = null;
  let continueButton = null;
  let cancelMainDraft = null;
  const testingRoute = options.testingRoute;
  const mainReply = options.mainReply;
  let currentContext = mainReply ? { source: mainReply, location: { title: '主站回复' } }
    : testingRoute ? { location: { route: testingRoute, title: '原测试运行' } } : options.context || {};
  let stableContextSnapshot = feedbackContextSnapshot(currentContext, options.pick);
  let initialDraft = shellFeedbackDraft(currentContext);
  let submissionContext = initialDraft ? feedbackContextSnapshot(currentContext, options.pick) : null;
  let autoSubmitIntent = Boolean(initialDraft);
  let submitInFlight = false;
  let preparedSceneSignature = null;
  let retrySceneSignature = null;
  let receiptSceneSignature = null;
  let activeSceneSignature = feedbackSceneSignature(currentContext, options.pick);
  let latestSceneSignature = activeSceneSignature;
  let handledDraftRequestId = initialDraft?.request_id || null;
  const pendingDrafts = [];
  const receivedDraftIds = new Set(initialDraft ? [initialDraft.request_id] : []);
  let reportedOnly = Boolean(testingRoute || mainReply);

  const identity = { ...(options.identity || {}), permissions: [...(options.identity?.permissions || [])] };
  const access = accessFor(identity, options.workbench);
  const managerOnly = options.view === 'admin' && access.manage;
  const client = options.client;
  const pick = options.pick;
  const root = el('section', managerOnly ? 'dsh-overlay fb-admin' : 'dsh-overlay');
  root.setAttribute('data-diagnostics-overlay', '1');
  const style = el('style'); style.textContent = styles;
  const heading = el('h3', managerOnly ? 'fb-admin-title' : '', managerOnly ? 'Bug 台' : '记录问题');
  heading.hidden = !managerOnly || (options.headingProvided ?? (options.embedded === true && typeof options.onBack === 'function'));
  const nav = el('div', managerOnly ? 'fb-row fb-admin-nav' : 'fb-row');
  const status = el('div', 'fb-note', '正在读取反馈入口状态…'); status.hidden = true;
  const formView = el('div', 'fb-view'); formView.hidden = managerOnly;
  const managerView = el('div', managerOnly ? 'fb-view fb-admin-view' : 'fb-view'); managerView.hidden = !managerOnly;
  root.append(style, heading);
  if (!managerOnly) root.append(nav);
  root.append(status, formView, managerView);
  element.append(root);

  const result = {
    destroy() {
      if (destroyed) return;
      preserveDrafts();
      destroyed = true;
      cancelMainDraft?.();
      prepareSequence += 1;
      submitSequence += 1;
      feedbackClientSequence += 1;
      feedbackDetailSequence += 1;
      if (pendingPrepareTimer) clearTimeout(pendingPrepareTimer);
      try { unsubContext?.(); unsubPickNotice?.(); } catch { /* ignore */ }
      root.remove();
      if (mounted.get(element) === result) mounted.delete(element);
    },
  };
  mounted.set(element, result);

  const setStatus = (message, kind = 'note') => {
    status.className = kind === 'error' ? 'fb-error' : kind === 'success' ? 'fb-success' : 'fb-note';
    status.textContent = message || '';
    status.hidden = kind !== 'error' && !String(message || '').startsWith('反馈已保存：');
  };
  if (!identity.tenant_id || !identity.account_id) {
    setStatus('宿主未提供当前登录身份，无法准备反馈。', 'error');
    return result;
  }
  if (typeof client?.invoke !== 'function') {
    setStatus('插件接口客户端未接入，反馈未提交。', 'error');
    return result;
  }

  const description = el('textarea', 'fb-field');
  description.rows = 3;
  description.maxLength = 4000;
  description.placeholder = '描述遇到的问题（最多4000字）';
  if (initialDraft) description.value = initialDraft.description;
  const expected = el('textarea', 'fb-field');
  expected.rows = 2;
  expected.maxLength = 2000;
  expected.placeholder = '期望结果（可选，最多2000字）';
  if (initialDraft?.expected) expected.value = initialDraft.expected;
  const sourceLine = el('div', 'fb-note', '尚未选择会话或页面位置。');
  const coverageLine = el('div', 'fb-note', '现场准备后会显示实际取得的材料与缺项。');
  const snapshotBox = el('div', 'fb-summary');
  const selectionPreview = el('div', 'fb-quote', '尚未选择具体内容。');
  const snapshotSummary = el('div', 'fb-note', '正在准备当前来源与现场内容；尚未提交。');
  const snapshotDetails = document.createElement('details'); snapshotDetails.className = 'fb-details';
  const snapshotDetailsSummary = el('summary', '', '查看附带内容');
  const snapshotDetailsBody = el('div', 'fb-snapshot-details');
  snapshotDetails.append(snapshotDetailsSummary, snapshotDetailsBody);
  snapshotBox.append(selectionPreview, snapshotSummary, snapshotDetails);
  const submitButton = button('提交反馈', () => submitFeedback().catch((error) => failedSubmit(error)), 'ov-btn primary');
  const retryPrepareButton = button('重新准备现场', () => prepareFeedback(), 'ov-btn');
  const editNewButton = button('按当前内容重新编号', () => startNewAttempt(), 'ov-btn');
  editNewButton.hidden = true;
  const reportOnlyButton = button('仅记录问题说明', () => {
    if (retryEnvelope || submitInFlight || receipt) return;
    reportedOnly = !reportedOnly;
    reportOnlyButton.textContent = reportedOnly ? '恢复采集现场' : '仅记录问题说明';
    preserveDrafts();
    return prepareFeedback();
  }, 'ov-btn');
  function copyableDraft(body,result,context,contextPick) {
    const marks=feedbackContextPayload(context,contextPick).selections || [];
    return [body ? `问题描述：${body}\n期望结果：${result}` : result ? `期望结果：${result}` : '',
      ...marks.map((mark,i)=>`问题${i+1}：${mark.selection.comment || ''}\n期望结果：${mark.selection.expected || ''}`)].filter(Boolean).join('\n\n');
  }
  const queueNotice = el('div', 'fb-note'); queueNotice.hidden = true;
  const copyDraft = button('复制未保存内容', async () => {
    const text = [!receipt ? copyableDraft(description.value,expected.value,submissionContext || currentContext,submissionContext ? null : pick) : '',
      ...pendingDrafts.map(item=>copyableDraft(item.draft.description,item.draft.expected || '',item.context,null))].filter(Boolean).join('\n\n');
    try {
      if (typeof navigator === 'undefined' || !navigator.clipboard?.writeText) throw new Error('当前页面不支持复制，请选中正文手动复制');
      await navigator.clipboard.writeText(text);
      setStatus('已复制未保存内容。');
    } catch (error) { setStatus(error.message || '复制失败，请选中正文手动复制', 'error'); }
  }, 'ov-btn');
  const formActions = el('div', 'fb-actions'); formActions.append(submitButton);
  const extra = document.createElement('details'); extra.className='fb-extra';
  extra.append(el('summary','','更多'));
  const extraActions=el('div','fb-row');extraActions.append(copyDraft,retryPrepareButton,reportOnlyButton,editNewButton);
  extra.append(snapshotBox,extraActions);
  const annotationList = el('div','fb-annotation-list');
  let annotationShape='';
  let activeAnnotationIndex = 0;
  const annotationFields=[];
  const draftNotice = el('div', 'fb-note'); draftNotice.hidden=true;
  const manualFields=el('div','fb-manual-fields');
  description.setAttribute('aria-label','问题描述');expected.setAttribute('aria-label','期望结果');
  manualFields.append(el('label','fb-label','问题描述'),description,el('label','fb-label','期望结果'),expected);
  if (testingRoute) {
    const source = el('div', 'fb-row');
    source.append(el('span', 'fb-note', '来自测试台。只关联运行编号，请填写希望共享的问题说明。'), testingLink(testingRoute, '返回原测试'));
    formView.append(source);
    reportOnlyButton.hidden = true;
  }
  const mainDraftNote = mainReply ? el('p', 'fb-note') : null;
  if (mainReply) {
    formView.append(el('p', 'fb-note', '来自主站回复。不读取原对话，只保留你选择共享的内容和来源编号。'));
    mainDraftNote.hidden = true;
    formView.append(mainDraftNote);
    reportOnlyButton.hidden = true;
  }
  formView.append(queueNotice,draftNotice,manualFields,annotationList,extra,formActions);

  let idempotencyKey = initialDraft?.request_id || newIdempotencyKey();
  const draftJournal = managerOnly ? null : browserDraftJournal(identity, testingRoute || (mainReply && `reply:${mainReply.conversation_id}:${mainReply.message_id}`));
  function draftWarning(error) {
    draftNotice.hidden = false;
    draftNotice.className = 'fb-error';
    draftNotice.textContent = `自动保留失败：${error?.message || error}。当前内容仍在表单中，请先复制，刷新或关闭后可能无法恢复。`;
  }
  function preserveCurrentDrafts(replaceKey = null) {
    if (destroyed || managerOnly || !draftJournal) return;
    try {
      if (!receipt) {
        const context = storedDraftContext(submissionContext || currentContext, submissionContext ? null : pick);
        if (description.value || expected.value || context.selection || context.anchors.length) {
          draftJournal.write({ key: idempotencyKey, description: description.value, expected: expected.value,
            context, reportedOnly, autoSubmit: autoSubmitIntent, retry: retryEnvelope ? { ...retryEnvelope } : null });
          if (replaceKey && replaceKey !== idempotencyKey) draftJournal.remove(replaceKey);
        } else if (!retryEnvelope && !submitInFlight) draftJournal.remove(idempotencyKey);
      }
      for (const item of pendingDrafts) draftJournal.write({ key: item.draft.request_id,
        description: item.draft.description, expected: item.draft.expected || '',
        context: item.context, reportedOnly: item.reportedOnly === true,
        autoSubmit: item.autoSubmit !== false, retry: item.retry || null });
      if (!draftJournal.error) {
        draftNotice.hidden = true;
        draftNotice.className = 'fb-note';
        draftNotice.textContent = '草稿已自动保留在当前浏览器；刷新或关闭后可恢复，提交成功后清除对应草稿。';
      } else draftWarning(draftJournal.error);
    } catch (error) { draftWarning(error); }
  }
  function restoreLocalDrafts() {
    if (!draftJournal) return;
    const rows = draftJournal.list();
    if (draftJournal.error) draftWarning(draftJournal.error);
    if (!rows.length) return;
    const incoming = initialDraft ? { draft: initialDraft, context: feedbackContextSnapshot(currentContext, pick),
      sceneSignature: activeSceneSignature, autoSubmit: true } : null;
    const row = rows.shift();
    idempotencyKey = row.key;
    description.value = row.description; expected.value = row.expected;
    submissionContext = row.context; initialDraft = null; autoSubmitIntent = false;
    const livePayload=feedbackContextPayload(currentContext,pick), savedPayload=feedbackContextPayload(row.context,null);
    if (livePayload.location?.route===savedPayload.location?.route
      && (livePayload.source?.conversation_id || '')===(savedPayload.source?.conversation_id || '')) {
      pick?.restore?.(row.context.anchors,false);
      stableContextSnapshot=feedbackContextSnapshot(currentContext,pick);
    }

    reportedOnly = row.reportedOnly; reportOnlyButton.textContent = reportedOnly ? '恢复采集现场' : '仅记录问题说明';
    retryEnvelope = row.retry;
    activeSceneSignature = feedbackSceneSignature(submissionContext, null);
    retrySceneSignature = retryEnvelope ? activeSceneSignature : null;
    handledDraftRequestId = row.key; receivedDraftIds.add(row.key);
    for (const value of rows) {
      receivedDraftIds.add(value.key);
      pendingDrafts.push({ draft: { description: value.description, expected: value.expected,
        request_id: value.key, intent: 'submit' }, context: value.context,
        sceneSignature: feedbackSceneSignature(value.context, null), autoSubmit: value.autoSubmit,
        reportedOnly: value.reportedOnly, retry: value.retry });
    }
    if (incoming && !receivedDraftIds.has(incoming.draft.request_id)) {
      pendingDrafts.push(incoming); receivedDraftIds.add(incoming.draft.request_id);
    }
    queueNotice.textContent = `等待保存：${pendingDrafts.length}条意见；恢复的当前草稿尚未提交。`;
    queueNotice.hidden = !pendingDrafts.length;
    draftNotice.textContent = '已恢复本账号未保存草稿及原页面线索；当前草稿尚未提交。';
    if (retryEnvelope) {
      setFormLocked(true); retryPrepareButton.disabled = true;
      submitButton.textContent = '按原内容重试'; submitButton.disabled = false; editNewButton.hidden = false;
    }
  }
  preserveDrafts = preserveCurrentDrafts;
  function annotationDescription() {
    if (description.value.trim()) return description.value.trim();
    const marks=feedbackContextPayload(submissionContext || currentContext,submissionContext ? null : pick).selections || [];
    return marks.filter(mark=>mark.selection.comment?.trim()).map((mark,i)=>`问题${i+1}：${mark.selection.comment.trim()}`).join('\n').slice(0,4000);
  }
  function annotationExpected() {
    if (expected.value.trim()) return expected.value.trim();
    const marks=feedbackContextPayload(submissionContext || currentContext,submissionContext ? null : pick).selections || [];
    return marks.map((mark,i)=>mark.selection.expected?.trim() ? `问题${i+1}：${mark.selection.expected.trim()}` : '').filter(Boolean).join('\n').slice(0,2000);
  }
  function changeAnnotation(index, value, remove=false, field='comment') {
    if (receipt || retryEnvelope || submitInFlight) return;
    const context=feedbackContextSnapshot(submissionContext || currentContext,submissionContext ? null : pick);
    if (!context.anchors[index]) return;
    if (remove) { context.anchors.splice(index,1); activeAnnotationIndex=Math.min(index,context.anchors.length-1); }
    else context.anchors[index].selection={...context.anchors[index].selection,[field]:String(value).slice(0,2000)};
    context.anchor=context.anchors.at(-1) || null;
    context.selection=context.anchor?.selection;
    const live=feedbackContextPayload(currentContext,pick), original=feedbackContextPayload(context,null);
    const onSamePage=live.location?.route===original.location?.route
      && (live.source?.conversation_id || '')===(original.source?.conversation_id || '');
    if (onSamePage) {
      if (remove) pick?.remove?.(index,false); else pick?.update?.(index,context.anchors[index].selection.comment || '',false,context.anchors[index].selection.expected || '');
      const revision=pick?.getContext?.()?.mark_revision;
      if (Number.isFinite(revision)) context.mark_revision=revision;
    }
    if (submissionContext) submissionContext=context; else currentContext=context;
    stableContextSnapshot=context;
    contextVersion+=1;prepareSequence+=1;prepared=null;preparedSceneSignature=null;
    activeSceneSignature=feedbackSceneSignature(context,null);latestSceneSignature=activeSceneSignature;
    preserveDrafts();schedulePrepare();
    if (remove) renderCurrentSource(context,null);
  }
  function renderAnnotations(payload) {
    const marks=payload.selections || [];
    manualFields.hidden=Boolean(marks.length && !description.value && !expected.value);
    const shape=JSON.stringify(marks.map(mark=>[mark.selection.text,mark.selection.label,mark.selection.selection_mode,mark.selection.region]));
    const locked=Boolean(receipt || retryEnvelope || submitInFlight);
    if (shape===annotationShape) {
      annotationFields.forEach((fields,index)=>{
        for (const key of ['comment','expected']) {
          const input=fields[key],value=marks[index].selection[key] || '';
          if (input.value!==value && document.activeElement!==input) input.value=value;
          input.disabled=locked;
        }
        fields.remove.disabled=locked;
        fields.add.disabled=locked;
        fields.preview.textContent=marks[index].selection.comment || marks[index].selection.text || marks[index].selection.label || '已选位置';
      });
      return;
    }
    annotationShape=shape;annotationFields.length=0;
    annotationList.textContent='';
    marks.forEach((mark,index)=>{
      const card=el('details','fb-issue');card.open=index===activeAnnotationIndex;
      const title=el('summary','fb-issue-head');title.append(el('strong','',`问题 ${index+1}`));
      const preview=el('span','fb-issue-preview',mark.selection.comment || mark.selection.text || mark.selection.label || '已选位置');
      title.append(preview);
      const remove=button('删除',()=>changeAnnotation(index,'',true),'ov-btn fb-delete');
      remove.setAttribute('aria-label',`删除问题${index+1}`);
      remove.disabled=locked;
      const fields={remove,preview,card};annotationFields.push(fields);
      title.append(remove);card.append(title);
      const quote=el('div','fb-issue-source',mark.selection.text || mark.selection.label || '已选区域');
      card.append(quote);
      for (const [field,label,placeholder] of [['comment','修改意见','这里有什么问题，希望如何修改？'],['expected','期望结果','希望调整成什么样？（可选）']]) {
        const input=document.createElement('textarea');input.className='fb-field';input.rows=2;input.maxLength=2000;
        input.value=mark.selection[field] || '';input.setAttribute('aria-label',`问题${index+1}${field==='comment' ? '描述' : '期望结果'}`);
        input.placeholder=placeholder;input.disabled=remove.disabled;fields[field]=input;
        input.addEventListener('input',()=>changeAnnotation(index,input.value,false,field));
        if (field==='comment') card.append(input);
        else {
          const optional=el('details','fb-issue-expected');optional.open=Boolean(mark.selection.expected);
          optional.append(el('summary','','补充期望结果（可选）'),input);card.append(optional);
        }
      }
      const addComment=()=>{
        if (receipt || retryEnvelope || submitInFlight) return;
        if (!fields.comment.value.trim()) { fields.comment.focus?.(); return; }
        preserveDrafts();
        preview.textContent=fields.comment.value;
        card.open=false;activeAnnotationIndex=-1;
        // This saves a local annotation only. The existing submit action sends
        // the complete batch with its frozen source and idempotency key.
        pick?.start?.('region',false);
      };
      const add=button('添加评论',addComment,'ov-btn primary');add.disabled=locked;fields.add=add;
      fields.comment.addEventListener('keydown',event=>{
        if (event.isComposing || event.keyCode===229 || event.key!=='Enter' || event.shiftKey || event.altKey) return;
        event.preventDefault();event.stopPropagation();addComment();
      });
      const actions=el('div','fb-comment-actions');actions.append(add);card.append(actions);
      annotationList.append(card);
    });
  }
  function renderCurrentSource(context = currentContext, contextPick = pick) {
    const payload = feedbackContextPayload(context, contextPick);
    renderAnnotations(payload);
    const source = payload.source || {};
    const localSelection = context?.selection || context?.anchor?.selection || contextPick?.getSelection?.() || {};
    const previewText = localSelection.text || context?.anchor?.textSnippet || '';
    selectionPreview.textContent = previewText
      ? previewText.slice(0, 1000)
      : localSelection.selector || localSelection.tag_name ? '已标记页面位置；尚未取得可读片段。' : '尚未选择具体内容。';
    const parts = [];
    if (source.conversation_id) parts.push('已关联当前会话');
    if (source.message_id) parts.push('已关联这条回复');
    if (source.run_id && !source.message_id) parts.push('已关联运行现场');
    if (localSelection.truncated) parts.push('选中文字较长，按提示截取');
    if (localSelection.position_limited) parts.push('位置范围过长，已省略偏移');
    if (!localSelection.text && (localSelection.selector || localSelection.tag_name)) parts.push('已标记页面位置');
    sourceLine.textContent = parts.length
      ? `${parts.join(' · ')}。页面线索会由服务端核对。`
      : '尚未选择会话或页面位置；仍可描述问题并保存可取得的现场。';
    if (!prepared) snapshotSummary.textContent = parts.length
      ? `${parts.join(' · ')}；正在准备现场，尚未提交。`
      : '尚未选择具体位置；正在准备可取得的现场，尚未提交。';
  }
  function missingItemLabel(item) {
    const labels = {
      business_source: '原会话或运行来源', messages: '对话消息', conversation_messages: '对话消息',
      assistant_reply: '对应回复', run_summary: '运行摘要', materials: '附件清单',
      ocr_process: 'OCR识别过程', complete_execution_log: '完整运行日志',
      run_material_manifest: '运行附件关联',
    };
    if (String(item || '').startsWith('material:')) return '附件正文';
    return labels[item] || '其他现场材料';
  }
  function missingReasonLabel(reason) {
    const labels = {
      not_provided: '当前入口未提供', conversation_id_and_run_id_required: '缺少可核验的会话与运行编号',
      conversation_owner_unverified: '会话归属无法核验', not_available: '未取得', not_persisted: '回复尚未保存',
      ambiguous_persisted_reply: '无法唯一匹配对应回复', metadata_only: '只取得文件信息，未取得正文',
      capture_material_budget_exceeded: '材料超出读取范围', feedback_material_budget_exceeded: '材料超出反馈读取范围',
      source_unavailable: '材料当前不可读取', source_not_found: '未找到材料', source_not_ready: '材料尚未就绪',
      source_changed: '材料版本发生变化', source_too_large: '材料过大，未读取正文',
      invalid_entry: '附件关联信息无效', invalid_file_reference: '附件关联信息无效', material_count_limit: '附件数量超出读取范围',
    };
    return labels[reason] || '当前未取得';
  }
  function safeMaterialMetadata(material, index) {
    return {
      file_id: material?.file_id || null,
      material_id: typeof material?.material_id === 'string' ? material.material_id : null,
      name: typeof material?.name === 'string' && material.name.trim() ? material.name : `附件 ${index + 1}（名称未记录）`,
      access: ['readable', 'metadata_only', 'frozen'].includes(material?.access) ? material.access : 'unknown',
      version: Number.isInteger(material?.version) ? material.version : null,
      version_basis: typeof material?.version_basis === 'string' ? material.version_basis : null,
      source_sha256: typeof material?.source_sha256 === 'string' ? material.source_sha256 : null,
      size: Number.isInteger(material?.size) ? material.size : null,
    };
  }
  function safeSnapshotForDisplay(snapshot) {
    if (!snapshot || typeof snapshot !== 'object') return snapshot;
    return {
      ...snapshot,
      materials: Array.isArray(snapshot.materials) ? snapshot.materials.map(safeMaterialMetadata) : [],
    };
  }
  function appendMissingItems(container, items) {
    if (!items.length) {
      container.append(el('div', 'fb-note', '当前没有缺项记录。'));
      return;
    }
    for (const item of items) {
      const normalized = typeof item === 'string' ? { item: item.split('/')[0], reason: item.split('/')[1] } : item || {};
      const label = normalized.item === 'run_material_manifest' && normalized.reason === 'not_recorded'
        ? '运行未记录附件关联'
        : `${missingItemLabel(normalized.item)}：${missingReasonLabel(normalized.reason)}`;
      const line = el('div', 'fb-note', label);
      container.append(line);
    }
  }
  function formatBytes(value) {
    if (!Number.isFinite(value) || value < 0) return '大小未知';
    if (value < 1024) return `${value} B`;
    if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
    return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  }
  function sourceRelationLabel(source) {
    return source?.relation === 'assistant_reply_with_adjacent_user'
      ? '已关联这条回复及相邻提问。'
      : source?.relation === 'assistant_reply' ? '已关联这条回复。'
        : source?.relation === 'run_only' ? '已关联运行记录，未取得已保存的回复。'
          : source?.conversation_id ? '已关联当前会话。' : '尚未取得可核验的原会话。';
  }
  function readableSnapshotSections(snapshot, origin = null) {
    const safeSnapshot = safeSnapshotForDisplay(snapshot) || {};
    const source = safeSnapshot.source && typeof safeSnapshot.source === 'object' ? safeSnapshot.source : null;
    const reportedSource = safeSnapshot.reported_source && typeof safeSnapshot.reported_source === 'object'
      ? safeSnapshot.reported_source : null;
    const selection = safeSnapshot.selection && typeof safeSnapshot.selection === 'object' ? safeSnapshot.selection : null;
    const location = safeSnapshot.location && typeof safeSnapshot.location === 'object' ? safeSnapshot.location : null;
    const messages = Array.isArray(safeSnapshot.messages) ? safeSnapshot.messages : [];
    const materials = Array.isArray(safeSnapshot.materials) ? safeSnapshot.materials.map(safeMaterialMetadata) : [];
    const missing = Array.isArray(safeSnapshot.missing) ? safeSnapshot.missing : [];

    const sourceBox = el('div', 'fb-section');
    sourceBox.append(el('strong', '', '来源与核验状态'));
    if (origin || safeSnapshot.origin) sourceBox.append(el('div', 'fb-note', '来源分类'), feedbackOriginNode(origin || safeSnapshot.origin));
    sourceBox.append(el('div', 'fb-note', source
      ? `服务端核验来源：${sourceRelationLabel(source)}`
      : '服务端核验来源：未取得。'));
    sourceBox.append(el('div', 'fb-note', reportedSource
      ? '用户报告的来源线索：未核验，不作为服务端核验来源。'
      : '未收到单独的用户报告来源线索。'));
    const pageLocation = [location?.title, location?.route].filter((value) => typeof value === 'string' && value.trim()).join(' · ');
    sourceBox.append(el('div', 'fb-note', `页面位置：${pageLocation || '未取得'}`));
    const capturedAt = typeof safeSnapshot.captured_at === 'string' && safeSnapshot.captured_at.trim()
      ? safeSnapshot.captured_at.trim() : '';
    const capturedAtLine = el('div', 'fb-note', `现场采集时间：${capturedAt ? formatFeedbackTime(capturedAt) : '未记录'}`);
    if (capturedAt) capturedAtLine.setAttribute('title', capturedAt);
    sourceBox.append(capturedAtLine);

    const selectionBox = el('div', 'fb-section');
    selectionBox.append(el('strong', '', '页面选区'));
    if (selection?.label) selectionBox.append(el('div', 'fb-note', `位置标签：${selection.label}`));
    if (selection?.text) {
      selectionBox.append(el('div', 'fb-quote', selection.text));
      if (selection.provenance === 'user_reported') {
        selectionBox.append(el('div', 'fb-note', '页面选区由用户标记，尚未核验。'));
      }
      if (selection.truncated) selectionBox.append(el('div', 'fb-note', '文字较长，仅记录前1000字。'));
      if (selection.position_limited) selectionBox.append(el('div', 'fb-note', '文字位置范围过长，未记录偏移位置。'));
    } else {
      selectionBox.append(el('div', 'fb-note', selection ? '已标记页面位置；具体位置线索待核验。' : '未取得页面选区。'));
    }

    const marks = Array.isArray(safeSnapshot.selections) ? safeSnapshot.selections : [];
    if (marks.length) {
      selectionBox.append(el('strong', '', `全部标记 · ${marks.length}处`));
      for (const [index, mark] of marks.entries()) {
        const row = el('div', 'fb-message');
        row.append(el('div', 'fb-note', `标记${index + 1} · 用户提供线索，未经核验`),
          el('div', 'fb-quote', mark?.selection?.text || mark?.selection?.label || '已标记位置'));
        if (mark?.selection?.comment) row.append(el('div','fb-note','问题描述'),el('div','fb-quote',mark.selection.comment));
        if (mark?.selection?.expected) row.append(el('div','fb-note','期望结果'),el('div','fb-quote',mark.selection.expected));
        if (mark?.selection?.region) { const r=mark.selection.region; row.append(el('div','fb-note',`框选位置：${r.x}, ${r.y} · ${r.width}×${r.height}；原视口${r.viewport_width}×${r.viewport_height}。仅位置线索，未采集截图。`)); }
        const pointer = mark?.reported_source;
        if (pointer) row.append(el('div', 'fb-note', `来源线索：${[pointer.conversation_id, pointer.message_id, pointer.run_id].filter(Boolean).join(' / ')}`));
        selectionBox.append(row);
      }
    }
    const messagesBox = el('div', 'fb-section');
    messagesBox.append(el('strong', '', '已关联的原消息'));
    if (!messages.length) messagesBox.append(el('div', 'fb-note', '未取得可展示的原消息。'));
    for (const message of messages) {
      const role = message?.role === 'user' ? '用户提问' : '数智员工回复';
      const item = el('div', 'fb-message');
      item.append(el('strong', '', role), el('div', 'fb-quote', typeof message?.content === 'string' ? message.content : '未取得可读正文。'));
      messagesBox.append(item);
    }

    const materialBox = el('div', 'fb-section');
    materialBox.append(el('strong', '', '相关材料'));
    if (!materials.length) materialBox.append(el('div', 'fb-note', '未取得关联材料。'));
    for (const [index, material] of materials.entries()) {
      const stateLabel = material.access === 'readable' ? '正文已读取'
        : material.access === 'metadata_only' ? '仅有元数据，未取得正文'
          : material.access === 'frozen' ? '已冻结固定副本，可按块读取' : '访问状态未记录';
      const hashLabel = material.source_sha256 ? `SHA-256 ${material.source_sha256}` : 'SHA-256 未取得';
      const versionLabel = material.version ? `版本 ${material.version}` : '版本未取得';
      const name = material.name || `附件 ${index + 1}（名称未记录）`;
      const idLabel = material.material_id ? `冻结材料编号 ${material.material_id}`
        : material.file_id ? `文件编号 ${material.file_id}` : '材料编号未记录';
      materialBox.append(el('div', 'fb-note', `${name} · ${idLabel} · ${stateLabel} · ${versionLabel} · ${hashLabel} · ${formatBytes(material.size)}`));
      if (material.access === 'frozen') {
        materialBox.append(el('div', 'fb-note', `读取方式：feedback.material.read({feedback_id: "${selectedFeedback?.feedback_id || ''}", material_id: "${material.material_id || ''}", offset: 0, max_bytes: 1048576, expected_sha256: "${material.source_sha256 || ''}"})；单次最多1 MiB，按 next_offset 继续读取。`));
        if (material.version_basis) materialBox.append(el('div', 'fb-note', `版本依据：${material.version_basis}`));
      }
    }

    const runBox = el('div', 'fb-section');
    runBox.append(el('strong', '', '已保存的运行摘要'));
    const runSummary = safeSnapshot.run_summary;
    const runSummaryText = typeof runSummary === 'string' ? runSummary
      : runSummary && typeof runSummary === 'object' ? JSON.stringify(runSummary, null, 2) : '';
    runBox.append(runSummaryText
      ? el('pre', 'fb-pre', runSummaryText)
      : el('div', 'fb-note', '未取得已保存的运行摘要。'));

    const missingBox = el('div', 'fb-section');
    missingBox.append(el('strong', '', '现场缺项'));
    appendMissingItems(missingBox, missing);

    const identifiers = document.createElement('details');
    identifiers.className = 'fb-details';
    identifiers.append(el('summary', '', '查看来源编号与位置线索'));
    const identifierValues = el('div', 'fb-snapshot-identifiers');
    let hasIdentifiers = false;
    const addIdentifier = (label, value) => {
      if (typeof value !== 'string' || !value.trim()) return;
      identifierValues.append(el('div', 'fb-note', `${label}：${value.trim().slice(0, 200)}`));
      hasIdentifiers = true;
    };
    addIdentifier('服务端核验的会话编号', source?.conversation_id);
    addIdentifier('服务端核验的回复编号', source?.message_id);
    addIdentifier('服务端核验的运行编号', source?.run_id);
    addIdentifier('用户报告的会话编号（未核验）', reportedSource?.conversation_id);
    addIdentifier('用户报告的回复编号（未核验）', reportedSource?.message_id);
    addIdentifier('用户报告的运行编号（未核验）', reportedSource?.run_id);
    addIdentifier('页面选择器', selection?.selector);
    addIdentifier('页面元素', selection?.tag_name);
    if (Number.isInteger(selection?.start)) identifierValues.append(el('div', 'fb-note', `选区起点：${selection.start}`));
    if (Number.isInteger(selection?.end)) identifierValues.append(el('div', 'fb-note', `选区终点：${selection.end}`));
    if (identifierValues.children.length) identifiers.append(identifierValues);

    return { sourceBox, selectionBox, messagesBox, materialBox, runBox, missingBox, identifiers: hasIdentifiers ? identifiers : null };
  }
  function renderSnapshotSummary() {
    if (!snapshotSummaryBase) return;
    const state = receipt ? '现场内容已随反馈保存。' : '现场尚未提交。';
    snapshotSummary.textContent = `${snapshotSummaryBase}；${state}`;
  }
  function renderSnapshot(snapshot, coverage) {
    const missing = Array.isArray(snapshot?.missing) ? snapshot.missing : Array.isArray(coverage?.missing) ? coverage.missing : [];
    const state = coverage?.status || 'insufficient';
    const sufficient = state === 'sufficient';
    coverageLine.textContent = sufficient
      ? '未发现现场缺项；页面线索仍会由服务端核对。'
      : `现场信息尚不完整；当前列出 ${missing.length} 项未取得内容。已取得内容与缺项均会随反馈提交。`;
    const source = snapshot?.source || null;
    const selection = snapshot?.selection || null;
    const sections = readableSnapshotSections(snapshot);
    snapshotDetailsBody.textContent = '';
    const snapshotNodes = [
      sections.sourceBox, sections.selectionBox, sections.messagesBox,
      sections.materialBox, sections.missingBox, sourceLine, coverageLine,
    ];
    if (sections.identifiers) snapshotNodes.push(sections.identifiers);
    snapshotDetailsBody.append(...snapshotNodes);
    snapshotBox.textContent = '';
    const sourceOverview = sourceRelationLabel(source).replace(/[。；]+$/g, '');
    const completeness = sufficient
      ? '未发现现场缺项'
      : missing.length ? `现场信息尚不完整：${missing.length}项内容未取得` : '现场完整性待核验';
    snapshotSummaryBase = `${sourceOverview}；${completeness}`;
    renderSnapshotSummary();
    const localSelection = currentContext?.selection || currentContext?.anchor?.selection || pick?.getSelection?.() || {};
    const previewText = selection?.text || localSelection.text || currentContext?.anchor?.textSnippet || '';
    selectionPreview.textContent = previewText
      ? previewText.slice(0, 1000)
      : selection ? '已标记页面位置；尚未取得可读片段。' : '未选择具体内容。';
    snapshotBox.append(selectionPreview, snapshotSummary, snapshotDetails);
  }
  function setFormLocked(locked) {
    description.disabled = locked;
    expected.disabled = locked;
    submitButton.disabled = locked || !prepared || !annotationDescription();
    retryPrepareButton.disabled = locked;
    reportOnlyButton.disabled = locked;
    editNewButton.hidden = !locked;
  }
  function schedulePrepare() {
    if (retryEnvelope || destroyed) return;
    if (pendingPrepareTimer) clearTimeout(pendingPrepareTimer);
    pendingPrepareTimer = setTimeout(() => { pendingPrepareTimer = null; void prepareFeedback(); }, 80);
  }
  async function prepareFeedback() {
    if (destroyed || retryEnvelope) return;
    const sequence = ++prepareSequence;
    const version = contextVersion;
    const requestContext = submissionContext || currentContext;
    const requestPick = submissionContext ? null : pick;
    const requestSceneSignature = feedbackSceneSignature(requestContext, requestPick);
    activeSceneSignature = requestSceneSignature;
    prepared = null;
    preparedSceneSignature = null;
    submitButton.disabled = true;
    snapshotSummary.textContent = '正在准备会话上下文与现场材料…';
    coverageLine.textContent = '正在准备现场…';
    snapshotDetailsBody.textContent = '';
    snapshotDetails.open = false;
    snapshotBox.textContent = '';
    snapshotBox.append(selectionPreview, snapshotSummary, snapshotDetails);
    renderCurrentSource(requestContext, requestPick);
    setStatus(autoSubmitIntent
      ? '正在准备已提交的具体意见及其原会话现场…'
      : '正在准备现场；此操作不调用模型，也不代表已提交。');
    try {
      const payload = feedbackContextPayload(requestContext, requestPick);
      const response = await call(client, 'invoke', { operation: 'feedback.prepare', ...payload, ...(reportedOnly ? { capture_mode: 'reported_only' } : {}) });
      const value = response.result;
      if (destroyed || sequence !== prepareSequence || version !== contextVersion) return;
      if (!value || typeof value.prepared_id !== 'string' || typeof value.digest !== 'string' || !value.snapshot) {
        throw new Error('现场预览信息不完整，未能准备反馈。');
      }
      prepared = value;
      preparedSceneSignature = requestSceneSignature;
      renderSnapshot(value.snapshot, value.coverage);
      submitButton.disabled = !annotationDescription();
      if (autoSubmitIntent) {
        setStatus('现场已准备，正在自动保存具体意见…');
        await submitFeedback();
      } else setStatus('现场预览已准备；尚未提交。', 'success');
    } catch (error) {
      if (destroyed || sequence !== prepareSequence || version !== contextVersion) return;
      snapshotSummary.textContent = '未取得现场快照。可重新准备；当前没有提交任何反馈。';
      setStatus(autoSubmitIntent
        ? `意见已保留，现场准备失败，尚未保存：${error?.message || error}。重新准备后会自动提交。`
        : `现场准备失败：${error?.message || error}`, 'error');
    }
  }
  async function submitFeedback() {
    if (destroyed || submitInFlight) return;
    const desc = annotationDescription();
    const exp = annotationExpected();
    if (!desc) { setStatus('请先填写问题说明。', 'error'); return; }
    if (desc.length > 4000 || exp.length > 2000) { setStatus('问题说明最多4000字，期望结果最多2000字。', 'error'); return; }
    if (!prepared && !retryEnvelope) { setStatus('现场尚未准备完成，未提交。', 'error'); return; }
    const expires = Date.parse(prepared?.expires_at || '');
    if (!retryEnvelope && Number.isFinite(expires) && expires <= Date.now()) {
      await prepareFeedback();
      if (!destroyed) setStatus('现场准备已过期，已刷新预览；请展开核对后再次点击保存。', 'error');
      return;
    }
    if (!retryEnvelope) {
      retryEnvelope = {
        prepared_id: prepared.prepared_id,
        digest: prepared.digest,
        idempotency_key: idempotencyKey,
        description: desc,
        expected: exp,
      };
      retrySceneSignature = preparedSceneSignature || activeSceneSignature;
      setFormLocked(true);
      preserveDrafts();
    }
    const envelope = { ...retryEnvelope };
    const sequence = ++submitSequence;
    const version = contextVersion;
    submitInFlight = true;
    submitButton.disabled = true;
    submitButton.textContent = '保存中…';
    setStatus('正在保存反馈…');
    try {
      const response = await call(client, 'invoke', { operation: 'feedback.submit', ...envelope });
      if (destroyed || sequence !== submitSequence) return;
      const saved = response.result;
      if (!saved || typeof saved.feedback_id !== 'string' || !saved.feedback_id || !['open', 'resolved'].includes(saved.status)) {
        throw new Error('feedback.submit 返回缺少有效反馈编号或状态，不能确认已保存。');
      }
      receipt = saved;
      renderAnnotations(feedbackContextPayload(submissionContext || currentContext,submissionContext ? null : pick));
      try { draftJournal?.remove(envelope.idempotency_key); } catch (error) { draftWarning(error); }
      receiptSceneSignature = retrySceneSignature;
      retryEnvelope = null;
      retrySceneSignature = null;
      autoSubmitIntent = false;
      submissionContext = null;
      renderSnapshotSummary();
      setStatus(`反馈已保存：${saved.feedback_id} · ${feedbackStatusLabel(saved.status)}${saved.duplicate ? ' · 返回已有记录' : ''}${version !== contextVersion ? ' · 对应发起意见时的原页面' : ''}`, 'success');
      const receiptBox = el('div', 'fb-section');
      receiptBox.setAttribute('data-feedback-id', saved.feedback_id);
      receiptBox.textContent = `反馈编号：${saved.feedback_id}\n状态：${feedbackStatusLabel(saved.status)}\n保存时间：${saved.created_at || '未返回'}`;
      formView.append(receiptBox);
      if (!continueButton) {
        continueButton = button('再提一条', () => startNewAttempt(), 'ov-btn');
        formActions.append(continueButton);
      }
      setFormLocked(true);
      editNewButton.hidden = true;
      submitButton.disabled = true;
      submitButton.textContent = '已保存';
      if (pendingDrafts.length) {
        const next = pendingDrafts.shift();
        startDraftAttempt(next);
      }
    } catch (error) {
      if (destroyed || sequence !== submitSequence) return;
      setFormLocked(true);
      submitButton.disabled = false;
      submitButton.textContent = '按原内容重试';
      setStatus(`保存失败：${error?.message || error}。草稿与现场准备信息已保留；重试会按原内容再次保存。`, 'error');
      editNewButton.hidden = false;
    } finally {
      submitInFlight = false;
      if (!destroyed && sequence === submitSequence && version === contextVersion) {
        if (!receipt) submitButton.disabled = false;
      }
    }
  }
  function failedSubmit(error) {
    if (!destroyed) setStatus(`保存未完成：${error?.message || error}。草稿与现场准备信息已保留。`, 'error');
  }
  function startNewAttempt() {
    if (submitInFlight) return;
    const savedAttempt = Boolean(receipt);
    const originalSubmissionContext = savedAttempt ? null : submissionContext;
    if (savedAttempt) {
      const fresh=feedbackContextSnapshot(currentContext,pick);
      pick?.restore?.([],false);
      currentContext={...fresh,anchors:[],anchor:null,selection:undefined};
      stableContextSnapshot=currentContext;
      description.value='';expected.value='';
    }
    const replacedDraftKey = idempotencyKey;
    retryEnvelope = null;
    retrySceneSignature = null;
    receipt = null;
    receiptSceneSignature = null;
    prepared = null;
    preparedSceneSignature = null;
    initialDraft = null;
    autoSubmitIntent = false;
    submissionContext = originalSubmissionContext;
    activeSceneSignature = feedbackSceneSignature(submissionContext || currentContext, submissionContext ? null : pick);
    latestSceneSignature = activeSceneSignature;
    renderSnapshotSummary();
    idempotencyKey = newIdempotencyKey();
    continueButton?.remove();
    continueButton = null;
    formView.querySelectorAll?.('[data-feedback-id]')?.forEach((node) => node.remove());
    description.disabled = false;
    expected.disabled = false;
    retryPrepareButton.disabled = false;
    reportOnlyButton.disabled = false;
    submitButton.textContent = '提交反馈';
    submitButton.disabled = true;
    editNewButton.hidden = true;
    renderCurrentSource(submissionContext || currentContext,submissionContext ? null : pick);
    setStatus('已开始一条新反馈；保存后会获得新的反馈编号。');
    preserveCurrentDrafts(replacedDraftKey);
    schedulePrepare();
  }
  function clearSavedReceipt() {
    continueButton?.remove();
    continueButton = null;
    formView.querySelectorAll?.('[data-feedback-id]')?.forEach((node) => node.remove());
  }
  function clearSnapshotForNewAttempt(summary = '页面来源变化，正在重新准备现场…', coverage = '页面来源变化，正在更新现场。') {
    snapshotSummary.textContent = summary;
    coverageLine.textContent = coverage;
    snapshotDetailsBody.textContent = '';
    snapshotDetails.open = false;
    snapshotBox.textContent = '';
    snapshotBox.append(selectionPreview, snapshotSummary, snapshotDetails);
  }
  function startDraftAttempt(next) {
    if (destroyed) return;
    retryEnvelope = null;
    retrySceneSignature = null;
    receipt = null;
    receiptSceneSignature = null;
    prepared = null;
    preparedSceneSignature = null;
    clearSavedReceipt();
    initialDraft = next.draft;
    submissionContext = next.context;
    autoSubmitIntent = next.autoSubmit !== false;
    handledDraftRequestId = next.draft.request_id;
    receivedDraftIds.add(next.draft.request_id);
    queueNotice.textContent = `等待保存：${pendingDrafts.length}条意见`;
    queueNotice.hidden = !pendingDrafts.length;
    reportedOnly = next.reportedOnly === true;
    reportOnlyButton.disabled = false;
    reportOnlyButton.textContent = reportedOnly ? '恢复采集现场' : '仅记录问题说明';
    idempotencyKey = next.draft.request_id;
    activeSceneSignature = next.sceneSignature;
    description.value = next.draft.description;
    expected.value = next.draft.expected || '';
    description.disabled = false;
    expected.disabled = false;
    retryPrepareButton.disabled = false;
    reportOnlyButton.disabled = false;
    submitButton.textContent = '提交反馈';
    submitButton.disabled = true;
    editNewButton.hidden = true;
    renderCurrentSource(submissionContext, null);
    clearSnapshotForNewAttempt('新意见正在准备对应现场…', '正在更新现场。');
    setStatus('已收到新的具体意见，正在准备对应现场。');
    if (next.retry) {
      retryEnvelope = next.retry; retrySceneSignature = next.sceneSignature; setFormLocked(true);
      retryPrepareButton.disabled = true; submitButton.textContent = '按原内容重试'; submitButton.disabled = false; editNewButton.hidden = false;
    }
    preserveDrafts();
    if (!retryEnvelope) schedulePrepare();
  }
  function startSceneAttempt(sceneSignature, { clearDraft = false } = {}) {
    if (pendingPrepareTimer) clearTimeout(pendingPrepareTimer);
    prepared = null;
    preparedSceneSignature = null;
    retryEnvelope = null;
    retrySceneSignature = null;
    receipt = null;
    receiptSceneSignature = null;
    initialDraft = null;
    submissionContext = null;
    autoSubmitIntent = false;
    activeSceneSignature = sceneSignature;
    if (clearDraft) idempotencyKey = newIdempotencyKey();
    if (clearDraft) {
      description.value = '';
      expected.value = '';
    }
    description.disabled = false;
    expected.disabled = false;
    retryPrepareButton.disabled = false;
    reportOnlyButton.disabled = false;
    submitButton.textContent = '提交反馈';
    submitButton.disabled = true;
    editNewButton.hidden = true;
    clearSavedReceipt();
    renderCurrentSource();
    clearSnapshotForNewAttempt();
    setStatus('页面来源已变化，正在准备新的现场。');
    preserveDrafts();
    schedulePrepare();
  }
  description.addEventListener('input', () => {
    if (!retryEnvelope && prepared) submitButton.disabled = !annotationDescription();
    preserveDrafts();
  });
  expected.addEventListener('input', () => preserveDrafts());
  retryPrepareButton.addEventListener('click', () => { if (!retryEnvelope) void prepareFeedback(); });
  editNewButton.addEventListener('click', () => startNewAttempt());

  const showForm = button('填写反馈', () => {
    formView.hidden = false; managerView.hidden = true;
  }, 'ov-btn');
  if (access.manage && !managerOnly) nav.append(showForm);
  let listBox = el('div', 'fb-table-wrap');
  let detailBox = el('div', managerOnly ? 'fb-admin-detail' : 'fb-section');
  detailBox.hidden = managerOnly;
  const managerBack = button('返回填写反馈', () => { formView.hidden = false; managerView.hidden = true; }, 'ov-btn');
  managerBack.hidden = managerOnly;
  const managerRefresh = button('刷新列表', () => loadFeedbackList().catch((error) => setManagerStatus(error)), 'ov-btn');
  const managerStatus = el('div', managerOnly ? 'fb-admin-status' : 'fb-note', managerOnly ? '' : '仅具备管理权限时可读取处理列表；服务端会再次校验权限。');
  managerStatus.hidden = managerOnly;
  const managerToolbar = el('div', 'fb-admin-toolbar');
  const managerActions = el('div', 'fb-admin-actions');
  managerActions.append(managerRefresh);
  if (managerOnly && options.workbench) managerActions.append(workspaceLink('/workspace/diagnostics?new=1', '登记问题'));
  const managerOriginSelect = document.createElement('select');
  managerOriginSelect.setAttribute('aria-label', '按来源筛选');
  for (const [value, label] of [
    ['', '全部新反馈'], ['website', '网站问题'], ['conversation', '对话问题'],
    ['frontend_mark', '前台标记'], ['unknown', '入口未记录'],
  ]) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = label;
    managerOriginSelect.append(option);
  }
  if (identity.permissions.includes('platform:admin')) {
    const history = document.createElement('option'); history.value = 'legacy'; history.textContent = '历史台账'; managerOriginSelect.append(history);
  }
  const managerOriginFilter = el('label', 'fb-admin-filter', '来源筛选');
  managerOriginFilter.append(managerOriginSelect);
  managerToolbar.append(managerOriginFilter, managerActions);
  const pageSize = document.createElement('select'); pageSize.setAttribute('aria-label', '每页条数');
  for (const n of [5, 10, 20, 50]) { const option = el('option', '', `${n}条 / 页`); option.value = String(n); pageSize.append(option); }
  pageSize.value = String(managerPageSize);
  if (managerOnly) managerActions.prepend(pageSize);
  const pager = el('div', 'fb-pagination');
  const managerContent = el('div', managerOnly ? 'fb-admin-content' : 'fb-section');
  const detailDialog = managerOnly ? el('dialog', 'fb-admin-dialog') : null;
  const detailStatus = el('div', 'fb-admin-status'); detailStatus.hidden = true;
  function clearDetail() {
    feedbackDetailSequence += 1; selectedFeedback = null; detailBox.hidden = true;
    if (detailDialog) detailDialog.hidden = true;
  }
  function closeFeedbackDetails() {
    if (detailDialog?.open) detailDialog.close();
    clearDetail();
  }
  if (detailDialog) {
    detailDialog.hidden = true; detailDialog.setAttribute('aria-label', '反馈详情');
    const header = el('div', 'fb-dialog-header');
    const close = button('关闭详情', closeFeedbackDetails, 'ov-btn'); close.autofocus = true;
    header.append(el('h3', '', '反馈详情'), close);
    const scroll = el('div', 'fb-dialog-scroll'); scroll.append(detailStatus, detailBox);
    detailDialog.append(header, scroll); root.append(detailDialog);
    detailDialog.addEventListener('close', clearDetail);
    detailDialog.addEventListener('cancel', clearDetail);
    managerContent.append(listBox, pager);
  } else managerContent.append(listBox, pager, detailBox);
  pageSize.addEventListener('change', () => {
    managerPageSize = Number(pageSize.value); managerPage = 0; managerPageCursors = [null];
    closeFeedbackDetails(); loadFeedbackList().catch((error) => setManagerStatus(error));
  });
  if (managerOnly) managerView.append(managerToolbar, el('div', 'fb-note', '“已解决”由处理人手动标记，不代表系统自动验收。'), managerStatus, managerContent);
  else managerView.append(managerBack, managerRefresh, managerStatus, managerContent);
  const setManagerStatus = (message, kind = 'error') => {
    const text = message?.message || (message == null ? '' : String(message));
    if (detailDialog && !detailDialog.hidden) {
      detailStatus.className = kind === 'error' ? 'fb-error' : kind === 'success' ? 'fb-success' : 'fb-note';
      detailStatus.textContent = text; detailStatus.hidden = !text;
    }
    if (!managerOnly) {
      managerStatus.className = 'fb-error';
      managerStatus.textContent = text;
      return;
    }
    const statusKind = kind === 'success' ? 'fb-success' : kind === 'note' ? 'fb-note' : 'fb-error';
    managerStatus.className = `fb-admin-status ${statusKind}`;
    managerStatus.textContent = text;
    managerStatus.hidden = !text;
  };

  function normalizeFeedbackClientItems(items) {
    if (!Array.isArray(items) || items.length > 100) throw new Error('feedback.clients 返回结构不兼容。');
    const seenIds = new Set();
    return items.map((item) => {
      if (!item || typeof item !== 'object') throw new Error('feedback.clients 返回结构不兼容。');
      const id = typeof item.id === 'string' ? item.id.trim() : '';
      const accountId = typeof item.account_id === 'string' ? item.account_id.trim() : '';
      const user = typeof item.user === 'string' ? item.user.trim() : null;
      const tool = typeof item.tool === 'string' ? item.tool.trim() : null;
      const sourcePlugin = item.source_plugin;
      if (!id || !accountId || user === null || tool === null
          || !['fde-platform', 'fde-task-management', 'diagnostics'].includes(sourcePlugin)) {
        throw new Error('feedback.clients 返回结构不兼容。');
      }
      if (seenIds.has(id)) throw new Error('feedback.clients 返回重复的客户端编号，无法安全分配。');
      seenIds.add(id);
      return {
        id, account_id: accountId,
        user: user || accountId,
        tool: tool || '工具名称未返回',
        source_plugin: sourcePlugin,
      };
    });
  }

  async function refreshFeedbackClients(expectedContextVersion, expectedDetailVersion) {
    const sequence = ++feedbackClientSequence;
    feedbackClients = [];
    feedbackClientContextVersion = -1;
    feedbackClientDetailVersion = -1;
    let response;
    try {
      response = await call(client, 'invoke', { operation: 'feedback.clients' });
    } catch (error) {
      if (destroyed || sequence !== feedbackClientSequence
          || expectedContextVersion !== contextVersion || expectedDetailVersion !== feedbackDetailSequence) return null;
      throw error;
    }
    if (destroyed || sequence !== feedbackClientSequence
        || expectedContextVersion !== contextVersion || expectedDetailVersion !== feedbackDetailSequence) return null;
    const items = normalizeFeedbackClientItems(response.result?.items);
    feedbackClients = items;
    feedbackClientContextVersion = expectedContextVersion;
    feedbackClientDetailVersion = expectedDetailVersion;
    return items;
  }

  function renderPager(count = lastPageCount) {
    lastPageCount = count; pager.textContent = '';
    const previous = button('上一页', () => {
      closeFeedbackDetails(); return loadFeedbackList(managerPageCursors[managerPage - 1], managerPage - 1).catch(setManagerStatus);
    }); previous.disabled = managerPage === 0;
    const next = button('下一页', () => {
      closeFeedbackDetails(); return loadFeedbackList(managerCursor, managerPage + 1).catch(setManagerStatus);
    }); next.disabled = !managerCursor;
    pager.append(el('span', 'fb-note', `第${managerPage + 1}页 · 本页${count}条`), previous, next);
  }
  let lastPageCount = 0;
  async function loadFeedbackList(cursor = managerPageCursors[managerPage], page = managerPage) {
    const sequence = ++managerSequence;
    const version = contextVersion;
    if (managerOnly) setManagerStatus('正在读取反馈处理列表…', 'note');
    else {
      managerStatus.className = 'fb-note';
      managerStatus.textContent = '正在读取反馈处理列表…';
    }
    for (const node of pager.children) if (node.tagName === 'BUTTON') node.disabled = true;
    const originKind = access.manage ? managerOriginSelect.value : '';
    try {
    const response = await call(client, 'invoke', {
      operation: originKind === 'legacy' ? 'feedback.legacy.list' : 'feedback.list', limit: managerPageSize,
      ...(originKind && originKind !== 'legacy' ? { origin_kind: originKind } : {}), ...(cursor ? { cursor } : {}),
    });
    if (destroyed || sequence !== managerSequence || version !== contextVersion) return;
    const value = response.result;
    if (!value || !Array.isArray(value.items)) throw new Error('feedback.list 返回结构不兼容。');
    managerCursor = value.next_cursor || null;
    managerPage = page; managerPageCursors[page] = cursor || null;
    managerPageCursors.length = page + 1;
    if (managerCursor) managerPageCursors.push(managerCursor);
    listBox.textContent = '';
    if (!value.items.length) listBox.append(el('div', 'fb-note', access.manage ? '当前没有可处理的反馈。' : '你还没有提交反馈。'));
    else {
      const table = document.createElement('table'); table.className = 'fb-table';
      const head = document.createElement('thead');
      const headerRow = document.createElement('tr');
      for (const label of ['编号', '来源', '描述', '提交用户', '时间', '状态']) {
        const cell = document.createElement('th'); cell.textContent = label; headerRow.append(cell);
      }
      head.append(headerRow);
      const body = document.createElement('tbody');
      for (const item of value.items) {
        const row = document.createElement('tr');
        const idCell = document.createElement('td');
        const fullId = String(item.feedback_id || '');
        const openDetails = button(managerOnly ? shortFeedbackId(fullId) : item.feedback_id, () => loadFeedback(item.feedback_id).catch((error) => setManagerStatus(error)), 'fb-table-id');
        if (managerOnly) {
          openDetails.setAttribute('title', fullId);
          openDetails.setAttribute('aria-label', fullId);
        }
        openDetails.setAttribute('aria-current', selectedFeedback?.feedback_id === item.feedback_id ? 'true' : 'false');
        idCell.append(openDetails);
        const sourceCell = document.createElement('td');
        sourceCell.append(item.legacy ? el('span', 'fb-note', '历史台账') : feedbackOriginNode(item.origin));
        const descriptionCell = document.createElement('td');
        descriptionCell.className = 'fb-table-description';
        const preview = el('span', 'fb-description-text', item.description_preview || '未提供描述');
        preview.setAttribute('title', item.description_preview || '未提供描述'); descriptionCell.append(preview);
        const submitterCell = el('td', 'fb-submitter', feedbackSubmitter(item));
        submitterCell.setAttribute('title', item.submitter?.account_id || item.legacy?.submitter || '原记录未提供账号');
        const rawTime = item.created_at || item.updated_at || '';
        const timeCell = document.createElement('td');
        timeCell.textContent = managerOnly ? formatFeedbackTime(rawTime) : rawTime || '未返回';
        if (managerOnly && rawTime) timeCell.setAttribute('title', rawTime);
        const statusCell = document.createElement('td');
        if (managerOnly) {
          const badge = el('span', 'fb-admin-status-badge', feedbackStatusLabel(item.status));
          badge.setAttribute('data-status', item.status || 'unknown');
          statusCell.append(badge);
        } else statusCell.textContent = feedbackStatusLabel(item.status);
        row.append(idCell, sourceCell, descriptionCell, submitterCell, timeCell, statusCell);
        body.append(row);
      }
      table.append(head, body);
      listBox.append(table);
    }
    renderPager(value.items.length);
    if (managerOnly) setManagerStatus('');
    else {
      managerStatus.className = 'fb-note';
      managerStatus.textContent = access.manage ? '列表由服务端按当前权限提供。' : '仅显示本人提交的反馈。';
    }
    } finally { if (!destroyed && sequence === managerSequence) renderPager(); }
  }
  async function loadFeedback(feedbackId) {
    const sequence = managerSequence;
    const version = contextVersion;
    const detailVersion = ++feedbackDetailSequence;
    const legacy = access.manage && managerOriginSelect.value === 'legacy';
    if (detailDialog) {
      detailBox.textContent = ''; detailBox.hidden = false;
      detailStatus.textContent = '正在读取反馈详情…'; detailStatus.hidden = false;
      detailDialog.hidden = false; if (!detailDialog.open) detailDialog.showModal();
    }
    const response = await call(client, 'invoke', { operation: legacy ? 'feedback.legacy.get' : 'feedback.get', feedback_id: feedbackId });
    if (destroyed || sequence !== managerSequence || version !== contextVersion
        || detailVersion !== feedbackDetailSequence) return;
    const value = legacy ? response.result : response.result?.feedback;
    if (!value || value.feedback_id !== feedbackId) throw new Error('feedback.get 返回结构不兼容。');
    selectedFeedback = value;
    detailStatus.hidden = true;
    detailBox.hidden = false;
    detailBox.textContent = '';
    if (legacy) { renderLegacyFeedback(value, version, detailVersion); return; }
    const details = document.createElement('details'); details.className = managerOnly ? 'fb-details fb-admin-detail-body' : 'fb-details';
    details.open = true;
    const summary = el('summary', '', `反馈详情 · ${value.feedback_id}`);
    const descriptionBox = el('div', 'fb-section');
    descriptionBox.append(el('strong', '', '问题说明'), el('div', 'fb-quote', typeof value.description === 'string' && value.description.trim() ? value.description : '未提供问题说明。'));
    const expectedBox = el('div', 'fb-section');
    expectedBox.append(el('strong', '', '期望结果'), el('div', 'fb-quote', typeof value.expected === 'string' && value.expected.trim() ? value.expected : '未填写可选期望结果。'));
    const origin = value.origin || { category: 'unknown', location_kind: 'unknown', verification: 'unrecorded', derived: false };
    const sections = readableSnapshotSections(value.snapshot, origin);
    const detailNodes = [
      summary, el('div', 'fb-note', `提交用户：${feedbackSubmitter(value)}${value.submitter?.name ? ' · ' + value.submitter.account_id : ''}`), descriptionBox, expectedBox, sections.sourceBox, sections.selectionBox,
      sections.messagesBox, sections.materialBox, sections.runBox, sections.missingBox,
    ];
    const originalTest = testingLink(value.snapshot?.location?.route, '打开原测试');
    if (originalTest) detailNodes.splice(4, 0, originalTest);
    if (options.workbench && /^fb_[a-f0-9]{24}$/.test(feedbackId)) {
      const related = el('div', 'fb-row');
      related.append(workspaceLink('/workspace/fde-task-management?from_bug=' + feedbackId, '关联或查看已有任务'));
      if (options.feedbackEntry?.task && options.feedbackEntry.feedback === feedbackId)
        related.append(workspaceLink('/workspace/fde-task-management?task=' + options.feedbackEntry.task, '返回来源任务'));
      detailNodes.splice(4, 0, related);
    }
    if (sections.identifiers) detailNodes.push(sections.identifiers);
    const aiContextDetails = document.createElement('details');
    aiContextDetails.className = managerOnly ? 'fb-details fb-admin-ai-context' : 'fb-details';
    const aiContext = value.ai_context && typeof value.ai_context === 'object' ? value.ai_context : null;
    const aiContextText = typeof aiContext?.text === 'string' && aiContext.text.trim()
      ? aiContext.text : '服务器未提供AI现场说明。';
    aiContextDetails.append(el('summary', '', 'AI可读现场说明'), el('pre', 'fb-pre', aiContextText));
    const limitations = Array.isArray(aiContext?.limitations)
      ? aiContext.limitations.filter((item) => typeof item === 'string' && item.trim())
      : [];
    aiContextDetails.append(el('div', 'fb-note', limitations.length
      ? `说明中的限制：${limitations.join('；')}` : '服务器未提供单独的限制说明。'));
    detailNodes.push(aiContextDetails);
    const progress = Array.isArray(value.progress) ? value.progress : [];
    const progressDetails = document.createElement('details');
    progressDetails.className = 'fb-admin-fold';
    progressDetails.append(el('summary', '', `客户端处理记录 · ${progress.length}`));
    const progressBody = el('div', 'fb-admin-fold-body');
    if (!progress.length) progressBody.append(el('div', 'fb-note', '暂未记录客户端处理进展。'));
    for (const item of progress) {
      const row = el('div', 'fb-admin-access-item');
      const actor = item?.actor && typeof item.actor === 'object'
        ? [item.actor.name, item.actor.tool, item.actor.client_name, item.actor.account_id].filter((part) => typeof part === 'string' && part.trim()).join(' · ')
        : typeof item?.actor === 'string' ? item.actor : '客户端';
      const createdAt = item?.created_at ? formatFeedbackTime(item.created_at) : '时间未记录';
      row.append(el('strong', '', `${actor || '客户端'} · ${createdAt} · 版本 ${item?.revision ?? '未返回'}`));
      row.append(el('div', 'fb-quote', typeof item?.note === 'string' ? item.note : '未提供处理说明。'));
      if (typeof item?.outcome === 'string' && item.outcome.trim()) row.append(el('div', 'fb-note', `结果：${item.outcome}`));
      for (const [label, entries] of [['成果引用', item?.artifacts], ['验证记录', item?.tests]]) {
        if (!Array.isArray(entries) || !entries.length) continue;
        row.append(el('div', 'fb-note', `${label}：${entries.map((entry) => [entry?.label, entry?.reference].filter((part) => typeof part === 'string' && part.trim()).join(' · ')).filter(Boolean).join('；')}`));
      }
      progressBody.append(row);
    }
    progressDetails.append(progressBody);
    detailNodes.push(progressDetails);

    if (!access.manage) {
      details.append(...detailNodes, el('div', 'fb-note', `处理状态：${feedbackStatusLabel(value.status)}`), el('strong', '', '处理说明'), el('div', 'fb-quote', value.processing_note || '暂未处理'));
      detailBox.append(details);
      return;
    }
    const assignmentDetails = document.createElement('details');
    assignmentDetails.className = 'fb-admin-fold';
    assignmentDetails.append(el('summary', '', '分配与处理记录'));
    const assignmentBody = el('div', 'fb-admin-fold-body');
    const currentAssignee = value.assignee && typeof value.assignee === 'object' ? value.assignee : null;
    const currentAssignmentText = currentAssignee
      ? `当前分配账号：${currentAssignee.account_id || '未返回'} · 客户端：${currentAssignee.client_id || '未返回'}`
      : '当前未分配客户端。';
    assignmentBody.append(el('div', 'fb-note', currentAssignmentText));
    const assignmentSelect = document.createElement('select');
    assignmentSelect.className = 'fb-field';
    assignmentSelect.setAttribute('aria-label', '分配给同租户已批准客户端');
    const assignmentStatus = el('div', 'fb-note', '展开此区域后读取并刷新当前租户公开客户端目录。');
    const assignmentSave = button('保存分配', async () => {
      const isCurrentDetail = () => !destroyed && version === contextVersion
        && detailVersion === feedbackDetailSequence && selectedFeedback?.feedback_id === value.feedback_id;
      if (!isCurrentDetail()) {
        assignmentStatus.className = 'fb-error';
        assignmentStatus.textContent = '当前登录上下文或反馈详情已变化，请重新打开反馈后再分配。';
        return;
      }
      assignmentSave.disabled = true;
      const selectedKey = assignmentSelect.value;
      const target = feedbackClients.find((item) => feedbackClientBindingKey(item.id, item.account_id) === selectedKey);
      if (selectedKey && (!target || feedbackClientContextVersion !== version
          || feedbackClientDetailVersion !== detailVersion)) {
        assignmentStatus.className = 'fb-error';
        assignmentStatus.textContent = '所选客户端已不可用或目录尚未刷新；历史分配保持原样，请重新展开此区域后重试。';
        assignmentSave.disabled = false;
        return;
      }
      const updateSequence = ++managerSequence;
      const updateVersion = contextVersion;
      try {
        const result = await call(client, 'invoke', {
          operation: 'feedback.assign', feedback_id: value.feedback_id,
          expected_revision: value.revision,
          assignee_account_id: target?.account_id ?? null,
          assignee_client_id: target?.id ?? null,
        });
        if (destroyed || updateSequence !== managerSequence || updateVersion !== contextVersion
            || detailVersion !== feedbackDetailSequence || selectedFeedback?.feedback_id !== value.feedback_id) return;
        const updated = result.result?.feedback || result.result;
        if (!updated || updated.feedback_id !== value.feedback_id || !Number.isInteger(updated.revision)) {
          throw new Error('feedback.assign 返回结构不兼容。');
        }
        setManagerStatus('分配已保存：' + updated.feedback_id + ' · 版本 ' + updated.revision, 'success');
        await loadFeedbackList();
        if (destroyed || updateVersion !== contextVersion || detailVersion !== feedbackDetailSequence
            || selectedFeedback?.feedback_id !== value.feedback_id) return;
        await loadFeedback(value.feedback_id);
      } catch (error) {
        if (isCurrentDetail()) {
          assignmentStatus.className = 'fb-error';
          assignmentStatus.textContent = error?.message || String(error);
        }
      } finally {
        if (isCurrentDetail()) assignmentSave.disabled = false;
      }
    }, 'ov-btn primary');
    const currentBindingKey = currentAssignee?.client_id
      ? feedbackClientBindingKey(currentAssignee.client_id, currentAssignee.account_id)
      : '';
    const populateAssignmentClients = (items) => {
      assignmentSelect.textContent = '';
      const blank = document.createElement('option');
      blank.value = '';
      blank.textContent = '不分配（撤销）';
      assignmentSelect.append(blank);
      const currentAvailable = currentAssignee?.client_id && items.some((item) =>
        item.id === currentAssignee.client_id && item.account_id === currentAssignee.account_id);
      for (const item of items) {
        const option = document.createElement('option');
        option.value = feedbackClientBindingKey(item.id, item.account_id);
        option.textContent = item.user + ' · ' + item.tool + ' · 来源 ' + item.source_plugin
          + ' · 账号 ' + item.account_id + ' · 客户端 ' + item.id;
        assignmentSelect.append(option);
      }
      if (currentAssignee?.client_id && !currentAvailable) {
        const historical = document.createElement('option');
        historical.value = currentBindingKey;
        historical.textContent = '当前分配记录 · 账号 ' + (currentAssignee.account_id || '未返回')
          + ' · 客户端 ' + currentAssignee.client_id + '（目录未返回或已撤销）';
        assignmentSelect.append(historical);
      }
      assignmentSelect.value = currentBindingKey;
    };
    populateAssignmentClients([]);
    assignmentSave.disabled = false;
    assignmentBody.append(assignmentStatus, assignmentSelect, assignmentSave);
    assignmentDetails.append(assignmentBody);
    assignmentDetails.addEventListener('toggle', () => {
      if (!assignmentDetails.open) return;
      const isCurrentDetail = () => !destroyed && version === contextVersion
        && detailVersion === feedbackDetailSequence && selectedFeedback?.feedback_id === value.feedback_id;
      if (!isCurrentDetail()) {
        assignmentStatus.className = 'fb-error';
        assignmentStatus.textContent = '当前登录上下文或反馈详情已变化，请重新打开反馈后再读取客户端目录。';
        return;
      }
      assignmentSave.disabled = true;
      populateAssignmentClients([]);
      assignmentStatus.className = 'fb-note';
      assignmentStatus.textContent = '正在读取当前租户公开客户端目录…';
      refreshFeedbackClients(version, detailVersion).then((items) => {
        if (items === null || !isCurrentDetail()) return;
        populateAssignmentClients(items);
        assignmentStatus.className = 'fb-note';
        assignmentStatus.textContent = items.length
          ? '候选项来自当前租户已批准客户端目录；保存时服务端会再次核验。历史分配不会自动改派。'
          : '当前目录没有可分配客户端；历史分配仍保留，不会自动改派。';
      }).catch((error) => {
        if (!isCurrentDetail()) return;
        feedbackClients = [];
        feedbackClientContextVersion = -1;
        feedbackClientDetailVersion = -1;
        populateAssignmentClients([]);
        assignmentStatus.className = 'fb-error';
        assignmentStatus.textContent = '无法读取客户端目录：' + (error?.message || String(error))
          + '。旧候选已清空；历史分配仍保留，请重新展开后重试。';
      }).finally(() => {
        if (isCurrentDetail()) assignmentSave.disabled = false;
      });
    });
    detailNodes.push(assignmentDetails);
    details.append(...detailNodes);
    const note = el('textarea', 'fb-field'); note.rows = 3; note.value = value.processing_note || ''; note.placeholder = '处理说明';
    const statusSelect = document.createElement('select');
    for (const [key, label] of [['open', '待处理'], ['resolved', '已解决']]) {
      const option = document.createElement('option'); option.value = key; option.textContent = label; statusSelect.append(option);
    }
    statusSelect.value = value.status === 'resolved' ? 'resolved' : 'open';
    const save = button('保存处理结果', async () => {
      save.disabled = true;
      const updateSequence = ++managerSequence;
      const updateVersion = contextVersion;
      try {
        const updated = await call(client, 'invoke', {
          operation: 'feedback.update', feedback_id: value.feedback_id,
          expected_revision: value.revision, status: statusSelect.value,
          processing_note: note.value,
        });
        if (destroyed || updateSequence !== managerSequence || updateVersion !== contextVersion) return;
        if (!updated.result || updated.result.feedback_id !== value.feedback_id) throw new Error('feedback.update 返回结构不兼容。');
        selectedFeedback = { ...value, ...updated.result };
        setManagerStatus(`已保存：${updated.result.feedback_id} · ${feedbackStatusLabel(updated.result.status)} · 版本 ${updated.result.revision}`, 'success');
        await loadFeedbackList();
        await loadFeedback(value.feedback_id);
      } catch (error) { setManagerStatus(error); }
      finally { save.disabled = false; }
    }, 'ov-btn primary');
    statusSelect.setAttribute('aria-label', '处理状态');
    const controls = el('div', managerOnly ? 'fb-admin-control-row' : 'fb-inline');
    if (managerOnly) {
      const statusControl = el('label', 'fb-admin-control', '处理状态');
      statusControl.append(statusSelect);
      controls.append(statusControl, save);
    } else controls.append(statusSelect, save);
    detailBox.append(details, el('label', managerOnly ? 'fb-admin-note-label' : 'fb-note', '处理说明'), note, controls);
  }
  function renderLegacyFeedback(value, version, detailVersion) {
    const original = value.legacy || {};
    const body = el('div', 'fb-admin-detail-body');
    body.append(el('strong', '', `历史台账 · ${value.feedback_id}`),
      el('div', 'fb-note', `提交人：${original.submitter || '未记录'} · 原租户：${original.tenant || '未记录'} · ${formatFeedbackTime(value.created_at)}`));
    for (const [label, text] of [['问题说明', value.description], ['原答复', original.answer], ['已存对话上下文', original.context]]) {
      const section = el('div', 'fb-section');
      section.append(el('strong', '', label), el('div', 'fb-quote', typeof text === 'string' && text ? text : '未记录'));
      body.append(section);
    }
    const references = Array.isArray(original.file_ids) ? original.file_ids : [];
    body.append(el('div', 'fb-note', `原附件引用：${references.length ? references.join('、') : '未记录'}`),
      el('div', 'fb-note', '保留原始提交；历史上下文未经新版现场核验，附件引用不代表已读取原件。'));
    const note = el('textarea', 'fb-field'); note.rows = 3; note.value = value.processing_note || ''; note.placeholder = '处理说明';
    const state = document.createElement('select'); state.setAttribute('aria-label', '处理状态');
    for (const [key, label] of [['open', '待处理'], ['resolved', '已解决']]) {
      const option = document.createElement('option'); option.value = key; option.textContent = label; state.append(option);
    }
    state.value = value.status;
    const current = () => !destroyed && version === contextVersion && detailVersion === feedbackDetailSequence
      && managerOriginSelect.value === 'legacy' && selectedFeedback?.feedback_id === value.feedback_id;
    const save = button('保存处理结果', async () => {
      if (!current()) return;
      save.disabled = true;
      try {
        const response = await call(client, 'invoke', {operation:'feedback.legacy.update',feedback_id:value.feedback_id,
          expected_revision:value.revision,status:state.value,processing_note:note.value});
        if (!current()) return;
        if (response.result?.feedback_id !== value.feedback_id) throw Error('历史处理回执不匹配，请重新读取。');
        setManagerStatus('历史问题处理结果已保存。', 'success');
        await loadFeedbackList();
        if (!current()) return;
        await loadFeedback(value.feedback_id);
      } catch (error) { if (current()) setManagerStatus(error); }
      finally { save.disabled = false; }
    }, 'ov-btn primary');
    const controls = el('div', 'fb-admin-control-row');
    const stateLabel = el('label', 'fb-admin-control', '处理状态'); stateLabel.append(state); controls.append(stateLabel, save);
    detailBox.append(body, el('label', 'fb-admin-note-label', '处理说明'), note, controls);
  }
  managerOriginSelect.addEventListener('change', () => {
    managerPage = 0; managerPageCursors = [null]; closeFeedbackDetails();
    feedbackDetailSequence += 1; selectedFeedback = null; detailBox.textContent = ''; detailBox.hidden = true;
    managerCursor = null;
    loadFeedbackList().catch((error) => setManagerStatus(error));
  });
  {
    if (!managerOnly) {
      nav.append(button(access.manage ? '反馈处理' : '我的反馈', () => {
        formView.hidden = true; managerView.hidden = false;
        loadFeedbackList().catch((error) => setManagerStatus(error));
      }, 'ov-btn'));
    }
  }
  if (managerOnly) status.hidden = true;

  function initializeFeedback() {
    if (destroyed) return;
    if (retryEnvelope) {
      renderCurrentSource(submissionContext, null);
      snapshotSummary.textContent = '已恢复原提交内容和编号；现场未缓存，重试将由服务端核对原提交。';
      return;
    }
    renderCurrentSource(submissionContext || currentContext, submissionContext ? null : pick);
    setStatus(autoSubmitIntent
      ? '已收到具体意见，正在准备现场并自动保存。'
      : '反馈入口已就绪，正在准备可核验的现场。');
    schedulePrepare();
  }
  const onContextChange = (next) => {
    const previousContext = stableContextSnapshot;
    currentContext = next || {};
    stableContextSnapshot = feedbackContextSnapshot(currentContext, pick);
    let nextSceneSignature = feedbackSceneSignature(currentContext, pick);
    const nextDraft = shellFeedbackDraft(currentContext);
    const hasNewDraft = Boolean(nextDraft
      && nextDraft.request_id !== handledDraftRequestId
      && !receivedDraftIds.has(nextDraft.request_id));
    if (hasNewDraft && !receipt && (retryEnvelope || description.value.trim() || autoSubmitIntent || submitInFlight)) {
      if (pendingDrafts.length >= 20) {
        setStatus(`等待意见已达20条，本条未接收，请复制后稍后提交：${nextDraft.description}`, 'error');
        return;
      }
      receivedDraftIds.add(nextDraft.request_id);
      pendingDrafts.push({ draft: nextDraft, context: feedbackContextSnapshot(currentContext, pick), sceneSignature: nextSceneSignature });
      if (!submissionContext) submissionContext = previousContext;
      latestSceneSignature = nextSceneSignature;
      queueNotice.textContent = `等待保存：${pendingDrafts.length}条意见；当前内容保存成功后依次提交。`;
      queueNotice.hidden = false;
      preserveDrafts();
      return;
    }
    if (submissionContext && !hasNewDraft && !retryEnvelope && !submitInFlight && !receipt && pick?.restore) {
      const original=feedbackContextPayload(submissionContext,null), live=feedbackContextPayload(stableContextSnapshot,null);
      const edited=Number.isFinite(stableContextSnapshot.mark_revision) && stableContextSnapshot.mark_revision!==previousContext.mark_revision;
      if (!edited && submissionContext.anchors?.length && !live.selections?.length
        && JSON.stringify(original.location)===JSON.stringify(live.location)
        && (original.source?.conversation_id || '')===(live.source?.conversation_id || '')) {
        pick.restore(submissionContext.anchors,false);
        const last=submissionContext.anchors.at(-1);
        currentContext={...feedbackContextSnapshot(currentContext,null),anchors:submissionContext.anchors,
          anchor:last || null,selection:last?.selection,mark_revision:pick.getContext?.()?.mark_revision};
        stableContextSnapshot=feedbackContextSnapshot(currentContext,null);
        nextSceneSignature=feedbackSceneSignature(currentContext,pick);
      }
    }
    const beforeSource = feedbackContextPayload(previousContext, null);
    const afterSource = feedbackContextPayload(stableContextSnapshot, null);
    const oldMarks=beforeSource.selections || [], newMarks=afterSource.selections || [];
    if (!managerOnly && !autoSubmitIntent && !retryEnvelope && !submitInFlight && !receipt && newMarks.length>oldMarks.length) {
      activeAnnotationIndex=newMarks.length-1;
      pick?.stop?.();
      setTimeout(()=>{if (!destroyed) annotationFields[activeAnnotationIndex]?.comment?.focus?.({preventScroll:true});},0);
    }
    const additiveMarks=newMarks.length>oldMarks.length
      && JSON.stringify(newMarks.slice(0,oldMarks.length))===JSON.stringify(oldMarks)
      && JSON.stringify(beforeSource.location)===JSON.stringify(afterSource.location)
      && (beforeSource.source?.conversation_id || '')===(afterSource.source?.conversation_id || '');
    const markEdited=Number.isFinite(stableContextSnapshot.mark_revision)
      && stableContextSnapshot.mark_revision!==previousContext.mark_revision;
    if (submissionContext && (additiveMarks || markEdited) && !retryEnvelope && !submitInFlight && !receipt) {
      const original=feedbackContextPayload(submissionContext,null);
      if (JSON.stringify(original.location)===JSON.stringify(afterSource.location)
        && (original.source?.conversation_id || '')===(afterSource.source?.conversation_id || '')) {
        submissionContext={...submissionContext,anchors:stableContextSnapshot.anchors,anchor:stableContextSnapshot.anchor || null,selection:stableContextSnapshot.selection,mark_revision:stableContextSnapshot.mark_revision};
      }
    }
    if (!receipt && !submissionContext && !additiveMarks && !markEdited && (description.value || expected.value || beforeSource.selection || beforeSource.selections?.length)
      && JSON.stringify([beforeSource.source, beforeSource.location]) !== JSON.stringify([afterSource.source, afterSource.location])) {
      submissionContext = previousContext;
    }
    const sceneChanged = nextSceneSignature !== latestSceneSignature;
    const receiptMismatch = Boolean(receipt && receiptSceneSignature !== nextSceneSignature);
    latestSceneSignature = nextSceneSignature;
    if (sceneChanged || hasNewDraft || receiptMismatch) {
      contextVersion += 1;
      prepareSequence += 1;
    }
    if (!sceneChanged && !hasNewDraft && !receiptMismatch) return;
    managerSequence += 1;
    feedbackClientSequence += 1;
    feedbackDetailSequence += 1;
    feedbackClients = [];
    feedbackClientContextVersion = -1;
    feedbackClientDetailVersion = -1;
    selectedFeedback = null;
    managerCursor = null;
    listBox.textContent = '';
    detailBox.textContent = '';
    detailBox.hidden = true;
    if (detailDialog) closeFeedbackDetails();
    if (!managerView.hidden) {
      setManagerStatus('反馈现场已变化；旧反馈详情与客户端候选已清除，请刷新列表。', 'error');
    }
    if (managerOnly) return;
    if (!sceneChanged && !hasNewDraft && !receiptMismatch) return;
    if (retryEnvelope) {
      sourceLine.textContent = '页面来源已变化；当前失败草稿仍对应此前准备的现场。';
      submitButton.textContent = '按原内容重试';
      submitButton.disabled = submitInFlight;
      retryPrepareButton.disabled = true;
      editNewButton.hidden = submitInFlight;
      setStatus(submitInFlight
        ? '页面来源已变化；正在保存的意见仍使用原现场，完成后会显示回执。'
        : '页面来源已变化。失败草稿与现场准备信息仍保留，按原内容重试会使用原现场；也可改为新反馈。', 'error');
      return;
    }
    if (hasNewDraft) {
      startDraftAttempt({
        draft: nextDraft,
        context: feedbackContextSnapshot(currentContext, pick),
        sceneSignature: nextSceneSignature,
      });
      return;
    }
    if (submissionContext) {
      activeSceneSignature = feedbackSceneSignature(submissionContext, null);
      prepared = null;
      preparedSceneSignature = null;
      renderCurrentSource(submissionContext, null);
      snapshotSummary.textContent = '页面已切换；仍按发起意见时的原会话准备现场。';
      setStatus('页面来源已变化；当前未保存内容仍绑定原页面，重新准备时不会改用新页面。');
      preserveDrafts();
      schedulePrepare();
      return;
    }
    if (receipt && receiptSceneSignature === nextSceneSignature) return;
    startSceneAttempt(nextSceneSignature, { clearDraft: receiptMismatch });
  };
  if (typeof options.context?.onChange === 'function') unsubContext = options.context.onChange(onContextChange);
  if (typeof pick?.onNotice === 'function') unsubPickNotice = pick.onNotice((notice) => setStatus(notice, 'error'));
  if (options.feedbackEntry) {
    formView.hidden = true; managerView.hidden = false;
    loadFeedback(options.feedbackEntry.feedback).catch((error) => {
      const message = error?.message || '';
      setManagerStatus(/HTTP 404|not_found|反馈不存在/.test(message)
        ? '反馈不存在或当前账号无权查看。' : error);
    });
  } else if (managerOnly) {
    loadFeedbackList().catch((error) => setManagerStatus(error));
  } else {
    const start = (incoming) => {
      if (destroyed) return;
      if (incoming) {
        description.value = incoming.description || '';
        if (incoming.selection) {
          currentContext = { ...currentContext, selection: incoming.selection };
          stableContextSnapshot = feedbackContextSnapshot(currentContext, pick);
          latestSceneSignature = feedbackSceneSignature(currentContext, pick);
          mainDraftNote.textContent = '用户选择共享的片段（未核验）：“' + incoming.selection.text + '”'
            + (incoming.selection.truncated ? '（超过长度的部分未携带）' : '');
        } else {
          mainDraftNote.textContent = '已带入主站点踩意见。可修改，确认后提交。';
        }
        mainDraftNote.hidden = false;
      } else {
        restoreLocalDrafts();
      }
      preserveDrafts();
      renderCurrentSource();
      initializeFeedback();
    };
    if (mainReply) cancelMainDraft = waitForMainFeedbackDraft(mainReply, (incoming) => {
      if (!incoming) {
        mainDraftNote.textContent = '未收到主站草稿。可回到主站重试，或在此填写新的反馈。';
        mainDraftNote.hidden = false;
      }
      start(incoming);
    });
    if (!cancelMainDraft) start(null);
  }
  return result;
}

function mountAdminDenied(element, options = {}) {
  if (!element || element.nodeType !== 1) throw new TypeError('需要可挂载 DOM 元素');
  mounted.get(element)?.destroy();
  const root = el('section', 'dsh-overlay fb-admin');
  root.setAttribute('data-diagnostics-overlay', '1');
  const style = el('style'); style.textContent = styles;
  const heading = el('h3', 'fb-admin-title', 'Bug 台');
  heading.hidden = options.headingProvided ?? (options.embedded === true && typeof options.onBack === 'function');
  root.append(style, heading, el('div', 'fb-error', '当前账号没有Bug 台管理权限。'));
  element.append(root);
  const result = {
    destroy() {
      root.remove();
      if (mounted.get(element) === result) mounted.delete(element);
    },
  };
  mounted.set(element, result);
  return result;
}

function mountDiagnosticsPlugin(element, options = {}) {
  const testingRoute = testingReference();
  const mainReply = mainReplyReference();
  let workbench = false, newReport = false;
  try {
    const top = window.top.location;
    workbench = top.origin === window.location.origin && top.pathname === '/workspace/diagnostics';
    newReport = workbench && top.search === '?new=1';
  } catch {}
  options = { ...options, workbench, feedbackEntry: feedbackEntry() };
  if (testingRoute) return mountOverlayPanel(element, { ...options, testingRoute, view: 'front' });
  if (mainReply) return mountOverlayPanel(element, { ...options, mainReply, view: 'front' });
  if (newReport) return mountOverlayPanel(element, { ...options, view: 'front' });
  if (workbench || options.view === 'admin') {
    if (!accessFor(options.identity, workbench).manage) return mountAdminDenied(element, options);
    return mountOverlayPanel(element, { ...options, view: 'admin' });
  }
  return mountOverlayPanel(element, options);
}

function mountDiagnosticsOverlay(element, options = {}) {
  if (options.view === 'admin') return mountDiagnosticsPlugin(element, options);
  return mountOverlayPanel(element, options);
}

function mountDiagnosticsSummary(element, options = {}) {
  if (!element || element.nodeType !== 1) throw new TypeError('需要可挂载 DOM 元素');
  mounted.get(element)?.destroy();
  const root = el('section', 'dsh-overlay');
  const style = el('style'); style.textContent = styles; root.append(style);
  root.append(el('h3', '', 'Bug 台'));
  root.append(el('div', 'fb-note', '问题可从前台悬浮入口提交，由具备管理权限的人员在后台处理。'));
  if (typeof options.onOpen === 'function') root.append(button('打开Bug 台', () => options.onOpen(), 'ov-btn primary'));
  element.append(root);
  const result = { destroy() { root.remove(); mounted.delete(element); } };
  mounted.set(element, result);
  return result;
}
export { UI_VERSION, parseMainFeedbackMessage, mountDiagnosticsPlugin, mountDiagnosticsOverlay, mountDiagnosticsSummary };
