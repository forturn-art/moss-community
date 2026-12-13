/** FDE admin content. The public host owns navigation, title, auth and theme. */
// LAN HTTP has getRandomValues but does not expose the secure-context randomUUID API.
function requestId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}
export function mountFdeTesting(element, options = {}) {
  const node = (tag, text = '', className = '') => {
    const result = document.createElement(tag)
    result.textContent = text
    result.className = className
    return result
  }
  const root = node('section', '', 'fde-admin')
  root.setAttribute('aria-label', '测试案例与执行')
  element.append(root)
  const style = node('style', `
    .fde-admin{width:100%;min-width:0;padding:24px;color:var(--ink);font-family:inherit;font-size:13px;line-height:1.6}
    .fde-admin *{box-sizing:border-box}.fde-admin [hidden]{display:none!important}.fde-admin h2{font-size:22px;font-weight:600;margin:5px 0}.fde-admin h3{font-size:15px;font-weight:500;margin:0}
    .fde-admin .fde-heading{margin-bottom:18px}.fde-admin .fde-breadcrumb,.fde-admin .fde-meta,.fde-admin .fde-help{color:var(--ink-2);font-size:12px;line-height:1.6}.fde-admin .fde-help{margin:4px 0}
    .fde-admin .fde-tabs,.fde-admin .fde-actions,.fde-admin .fde-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.fde-admin .fde-row{justify-content:space-between;gap:12px}
    .fde-admin .fde-tabs{gap:22px;border-bottom:1px solid var(--border);margin:21px 0 18px}.fde-admin .fde-tabs:empty{display:none}.fde-admin .fde-tab{font:inherit;cursor:pointer}.fde-admin .fde-tabs .fde-meta{margin-left:5px}
    .fde-admin .fde-tabs .fde-tab{background:transparent;border:0;border-bottom:2px solid transparent;border-radius:0;padding:9px 0;color:var(--ink-2);box-shadow:none;min-width:0;min-height:0;line-height:1.6;font-weight:400}
    .fde-admin .fde-tabs [aria-selected=true]{color:var(--accent);border-bottom-color:var(--accent)}.fde-admin .fde-tabs .fde-issue-tab{margin-left:auto}
    .fde-admin .fde-actions{margin-top:12px}.fde-admin .fde-toolbar{margin:12px 0 16px}.fde-admin .fde-toolbar .fde-actions,.fde-admin .fde-row>.fde-actions{margin:0}
    .fde-admin .btn{border-radius:6px;padding:7px 11px;font:inherit;line-height:1.6;min-width:0;box-shadow:none}.fde-admin .fde-toolbox{font-size:12px;color:var(--ink-2);margin:0 0 14px}
    .fde-admin .fde-workspace{display:grid;grid-template-columns:minmax(0,1fr) minmax(240px,.87fr);gap:16px;align-items:start}
    .fde-admin .fde-card,.fde-admin .fde-list{border:1px solid var(--border);border-radius:8px;background:var(--card);min-width:0;overflow-wrap:anywhere}.fde-admin .fde-card{padding:17px}
    .fde-admin .fde-list:empty{display:none}.fde-admin .fde-list>.fde-card{border:0;border-radius:0;border-top:1px solid var(--border)}.fde-admin .fde-list>.fde-card:first-child{border-top:0}
    .fde-admin .fde-case-row{padding:17px 18px}.fde-admin .fde-case-row h3{font-size:14px}.fde-admin .fde-case-row>.fde-sub .btn{padding:7px 11px}.fde-admin .fde-case-row>details{margin-top:4px}.fde-admin .fde-sub{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-top:5px}
    .fde-admin .fde-form>.fde-card{border:0;border-top:1px solid var(--border);border-radius:0;padding:12px 0}
    .fde-admin details{margin-top:12px}.fde-admin summary{cursor:pointer;color:var(--ink-2);font-size:12px}.fde-admin details>summary{padding:4px 0}
    .fde-admin label.fde-field{display:grid;gap:6px;min-width:0;font-weight:400;margin:10px 0}
    .fde-admin input:not([type=checkbox]),.fde-admin select,.fde-admin textarea{width:100%;min-width:0;border:1px solid var(--border);border-radius:6px;background:var(--card);color:var(--ink);padding:8px 10px;font:inherit}
    .fde-admin textarea{min-height:70px;resize:vertical}.fde-admin input:focus-visible,.fde-admin textarea:focus-visible,.fde-admin select:focus-visible,.fde-admin button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
    .fde-admin .fde-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
    .fde-admin .switch{position:relative;display:inline-block;width:34px;height:20px}
    .fde-admin .switch input{position:absolute;inset:0;opacity:0;width:100%;height:100%;margin:0;z-index:1;cursor:pointer}
    .fde-admin .fde-toggle{display:flex;align-items:center;justify-content:space-between;gap:16px;font-weight:400;margin:10px 0;padding:10px 0;border-top:1px solid var(--border)}.fde-admin .fde-toggle .switch{flex-shrink:0}.fde-admin .switch input:focus-visible+span{outline:2px solid var(--accent);outline-offset:2px}.fde-admin .switch input:disabled+span{cursor:not-allowed;opacity:.55}
    .fde-admin .fde-notice:empty{display:none}.fde-admin .fde-notice{display:flex;align-items:flex-start;gap:12px}.fde-notice .fde-notice-text{flex:1;min-width:0}.fde-notice .btn{padding:0 4px;background:transparent;border:0;flex-shrink:0;color:inherit}.fde-admin .fde-notice{margin-bottom:12px;padding:10px 12px;border-radius:6px;background:var(--accent-soft);overflow-wrap:anywhere}
    .fde-admin .fde-notice[role=alert]{background:var(--danger-bg);color:var(--danger);border:1px solid var(--danger-bd)}
    .fde-admin .fde-evidence{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;margin:6px 0;max-height:360px;overflow:auto}
    .fde-admin .fde-badge{display:inline-flex;border-radius:4px;padding:1px 6px;font-size:12px;background:var(--bg);color:var(--ink-2)}
    .fde-admin .fde-badge[data-tone=failed],.fde-admin .fde-badge[data-tone=rejected]{color:var(--danger);background:var(--danger-bg)}
    .fde-admin .fde-badge[data-tone=accepted],.fde-admin .fde-badge[data-tone=automatic_pass]{color:var(--ok);background:var(--ok-bg)}
    .fde-admin .fde-badge[data-tone=pending],.fde-admin .fde-badge[data-tone=waiting],.fde-admin .fde-badge[data-tone=blocked]{color:var(--warn);background:var(--warn-bg)}
    .fde-admin .fde-empty{padding:38px 16px;color:var(--ink-2);text-align:center}.fde-admin .fde-empty h3{font-size:14px}
    .fde-admin .fde-message{background:var(--bg);padding:11px 12px;border-radius:7px;margin:10px 0;overflow-wrap:anywhere}.fde-admin .fde-message[data-role=user]{background:var(--accent-soft)}.fde-admin .fde-message .fde-who{font-size:12px;color:var(--ink-2);margin-bottom:4px}
    .fde-admin .fde-composer{margin-top:14px}.fde-admin .fde-composer label.fde-field{margin:0 0 10px;gap:0;font-size:12px;color:var(--ink-2)}.fde-admin .fde-composer textarea{min-height:80px}.fde-admin .fde-materials{display:flex;gap:7px;flex-wrap:wrap;margin-top:10px}.fde-admin .fde-materials details{margin:0;background:var(--bg);border:1px solid var(--border);border-radius:4px;padding:3px 9px;max-width:100%}.fde-admin .fde-materials summary{padding:0;color:var(--ink)}.fde-admin .fde-composer .fde-row{margin-top:10px}
    .fde-admin .fde-flow-step{margin:0;padding:0;border:0}.fde-admin .fde-flow-step>summary{list-style:none;padding:0}.fde-admin .fde-flow-step>summary::-webkit-details-marker{display:none}.fde-admin .fde-flow-step>summary:hover{color:var(--accent)}.fde-admin .fde-flow-step>summary,.fde-admin .fde-flow-label{display:flex;align-items:center;gap:9px;color:var(--ink);font-size:13px}.fde-admin .fde-stepnum{width:14px;flex-shrink:0;color:var(--ink-2);display:inline-flex;align-items:center;justify-content:center;font-size:12px}
    .fde-admin .fde-flow-title{flex:1;white-space:normal;min-width:0;overflow-wrap:anywhere}.fde-admin .fde-flow-step>summary{align-items:flex-start}.fde-admin .fde-form>.fde-row{margin-bottom:0}.fde-admin .fde-form label.fde-field{font-size:12px;color:var(--ink-2);margin:13px 0;gap:5px}.fde-admin .fde-form label.fde-field input,.fde-admin .fde-form label.fde-field textarea{font-size:13px;color:var(--ink)}.fde-admin .fde-form .fde-flow{margin:0;padding:12px 0;display:grid;gap:8px}.fde-admin .fde-standards{margin-top:0}.fde-admin .fde-standards>summary{padding:0}.fde-admin .fde-standards textarea{min-height:80px}.fde-admin .fde-message .fde-evidence{margin:0;max-height:none;overflow:visible}.fde-admin .fde-foot .fde-help{margin:0}.fde-admin .fde-status{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--ink-2)}.fde-admin .fde-status:before{content:"";width:6px;height:6px;background:currentColor;border-radius:50%}.fde-admin .fde-status[data-tone=blocked],.fde-admin .fde-status[data-tone=waiting]{color:var(--warn)}.fde-admin .fde-status[data-tone=failed],.fde-admin .fde-status[data-tone=rejected]{color:var(--danger)}.fde-admin .fde-status[data-tone=accepted],.fde-admin .fde-status[data-tone=automatic_pass]{color:var(--ok)}.fde-admin .fde-diff{background:var(--bg);border-radius:6px;padding:12px}.fde-admin .fde-diff strong{font-size:17px;font-weight:500}.fde-admin .fde-flow-label .fde-meta{white-space:nowrap;flex-shrink:0;margin-left:auto}.fde-admin .fde-flow{margin:14px 0}.fde-admin .fde-foot{margin-top:10px;padding-top:13px;border-top:1px solid var(--border)}
    .fde-admin button:disabled{cursor:not-allowed;opacity:.55}
    @media(max-width:780px){.fde-admin .fde-workspace{grid-template-columns:1fr}.fde-admin{padding:18px}}
    @media(max-width:560px){.fde-admin{padding:15px}.fde-admin .fde-grid{grid-template-columns:1fr}.fde-admin .fde-card{padding:14px}.fde-admin .fde-tabs{gap:16px}.fde-admin .fde-tabs .fde-issue-tab{margin-left:0}.fde-admin input,.fde-admin textarea,.fde-admin select{font-size:16px!important}}

    .fde-admin .fde-filters{display:flex;gap:12px;align-items:center;margin-bottom:14px}.fde-filters .fde-field{margin:0!important;flex:1}.fde-filters .fde-target-field{flex:0 0 180px}.fde-filters select{max-width:180px}.fde-case-number span{white-space:normal;min-width:0;flex:1}.fde-result-summary{margin:12px 0;padding:10px 12px;background:var(--bg);border:1px solid var(--border);border-radius:7px}.fde-result-summary p{margin:5px 0}.fde-result-summary .fde-meta{font-size:12px}.fde-run-note{color:var(--warn);margin:6px 0}.fde-quality-evidence pre{max-height:none;overflow:visible}.fde-case-table{position:relative}
    .fde-admin .fde-case-table{overflow:auto}.fde-admin .fde-table-head,.fde-admin .fde-case-row{display:grid;grid-template-columns:95px minmax(210px,1.45fr) minmax(165px,1fr) 115px 130px 108px;gap:12px;min-width:900px;align-items:start}.fde-admin .fde-table-head{background:var(--bg);padding:10px 16px;color:var(--ink-2);font-size:12px}.fde-admin .fde-case-row{padding:16px;border-top:1px solid var(--border)}.fde-case-row h3{margin:0!important}.fde-case-story{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;margin:6px 0;font-size:12px;line-height:1.8}.fde-case-number{display:flex;align-items:center;gap:6px;font-size:12px}.fde-case-purpose,.fde-case-criteria{display:-webkit-box;-webkit-box-orient:vertical;overflow:hidden}.fde-case-purpose{-webkit-line-clamp:2}.fde-case-criteria{-webkit-line-clamp:3}.fde-case-controls{display:flex;gap:5px;flex-wrap:wrap}.fde-case-controls .btn{font-size:12px!important;padding:3px 7px!important}.fde-quality{color:var(--ink);font-variant-numeric:tabular-nums;margin:7px 0}.fde-admin .fde-case-row>div{min-width:0;overflow-wrap:anywhere}
    .fde-admin.fde-studio-open{display:flex;flex-direction:column}.fde-studio-open .fde-body{min-height:0;display:flex;flex-direction:column}.fde-studio-open .fde-toolbar{flex-shrink:0;margin:0 0 14px}.fde-admin .fde-workspace{border:1px solid var(--border);border-radius:12px}.fde-admin .fde-workspace>.fde-card{border:0;border-radius:0;padding:16px;min-height:0;overflow:auto;border-left:1px solid var(--border);overscroll-behavior:contain}.fde-admin .fde-workspace>.fde-card:first-child{border-left:0}.fde-admin .fde-workspace .fde-assistant{display:flex;flex-direction:column;overflow:hidden}.fde-admin .fde-assistant-scroll{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain}.fde-admin .fde-composer .fde-materials{max-height:110px;overflow:auto}.fde-admin .fde-composer{flex-shrink:0;margin-top:10px;border-top:1px solid var(--border);padding-top:10px}.fde-admin .fde-composer textarea{height:80px;min-height:60px;max-height:150px}.fde-admin .fde-assistant>details{flex-shrink:0}.fde-admin .fde-form .fde-flow-step{padding:10px 0;border-bottom:1px solid var(--border)}.fde-admin .fde-read-flow>h3{margin:18px 0 8px}.fde-admin .fde-read-flow>.fde-evidence{max-height:none;overflow:visible}.fde-admin .fde-read-flow .fde-flow-label{margin:12px 0;line-height:1.9}.fde-admin .fde-history-picker{display:flex;align-items:center;gap:6px}.fde-admin .fde-history-picker select{flex:1;min-width:0}.fde-admin .fde-history-picker .btn{white-space:nowrap;font-size:12px;padding:5px 7px}.fde-admin .fde-result-tabs{display:flex;gap:18px;border-bottom:1px solid var(--border);margin:12px 0}.fde-admin .fde-result-tabs .fde-result-tab{font:inherit;font-size:12px;font-weight:500;line-height:1.6;color:var(--ink-2);cursor:pointer;border:0;border-bottom:2px solid transparent;border-radius:0;padding:9px 0;background:transparent;box-shadow:none;min-width:0;white-space:nowrap}.fde-admin .fde-result-tabs [aria-pressed=true]{color:var(--accent);border-bottom-color:var(--accent)}.fde-admin .fde-result>h3{margin:12px 0}.fde-admin .fde-result .fde-card{padding:12px 0;border:0;border-bottom:1px solid var(--border);border-radius:0}.fde-admin .fde-mobile-parts{display:none}.fde-admin .fde-result .fde-evidence{max-height:none;overflow:visible}
    @media(max-width:560px){.fde-admin .fde-filters{flex-wrap:wrap}.fde-admin .fde-filters .fde-field{flex-basis:100%}.fde-admin .fde-tabs{flex-wrap:nowrap;overflow:auto;gap:16px}.fde-admin .fde-tabs .fde-tab{white-space:nowrap}.fde-admin .fde-workspace>.fde-card{padding:14px}.fde-admin .fde-composer .fde-materials{max-height:90px;overflow:auto}}

    .fde-admin .fde-detail-top{margin-bottom:16px;flex-shrink:0}.fde-admin .fde-detail-breadcrumb{display:flex;align-items:center;gap:8px;margin-bottom:8px;min-width:0}.fde-admin .fde-detail-breadcrumb .fde-back{padding:5px 9px;font-size:12px;border-radius:8px;white-space:nowrap;line-height:1.4}.fde-admin .fde-detail-title{min-width:0;flex:1}.fde-admin .fde-detail-title h2{font-size:18px;font-weight:600;line-height:1.4;margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.fde-admin .fde-detail-meta{font-size:12px;color:var(--ink-2);margin-top:6px;line-height:1.6}.fde-admin .fde-frozen-input{border:1px solid var(--border);background:var(--bg);border-radius:7px;padding:9px 11px;font-size:12px;line-height:1.95}
    @media(max-width:760px){.fde-admin .fde-detail-breadcrumb{padding-left:32px}}
    @media(max-width:900px){.fde-admin .fde-detail-title h2{font-size:17px;white-space:normal}.fde-admin .fde-detail-top{margin-bottom:12px}}


    .fde-admin.fde-studio-open{height:auto;min-height:0;overflow:visible}.fde-studio-open .fde-body{flex:none;overflow:visible}.fde-admin .fde-workspace{display:grid;flex:none;min-height:540px;overflow:visible;align-items:start;gap:0}.fde-admin .fde-workspace>.fde-column{min-width:0;align-self:stretch;border-left:1px solid var(--border)}.fde-admin .fde-workspace>.fde-column:first-child{border-left:0}.fde-admin .fde-column-content{border:0;border-radius:0;padding:16px;min-width:0;min-height:540px;overflow:visible;position:relative}.fde-admin .fde-column-content[hidden],.fde-admin .fde-column[hidden],.fde-admin .fde-column-rail[hidden],.fde-admin .fde-layout-presets[hidden],.fde-admin .fde-mobile-parts[hidden]{display:none!important}.fde-admin .fde-column .fde-assistant{display:flex;flex-direction:column;position:sticky;top:16px;height:min(540px,calc(100dvh - 32px));min-height:510px;overflow:hidden}.fde-admin .fde-column-collapse{border:0;background:transparent;color:var(--ink-2);font:inherit;font-size:12px;cursor:pointer;padding:4px;margin-left:auto;position:static;flex-shrink:0}.fde-admin .fde-column-heading{display:flex;align-items:center;gap:8px;min-width:0}.fde-admin .fde-layout-fold{font:inherit;font-size:12px;background:transparent;color:var(--accent);border:0;border-radius:0;padding:3px 0;cursor:pointer}.fde-admin .fde-workspace{border-radius:12px}.fde-admin .fde-column-rail{border:0;background:transparent;color:var(--ink-2);font:inherit;display:flex;flex-direction:column;align-items:center;gap:14px;letter-spacing:2px;padding:18px 10px;width:100%;min-height:160px;cursor:pointer;position:sticky;top:0}.fde-admin .fde-column-rail span:first-child{writing-mode:vertical-rl}.fde-admin .fde-column[data-open=false]{background:var(--bg)}.fde-admin .fde-wrap-three>.fde-column[data-column=result]{border-left:0;border-top:1px solid var(--border)}.fde-admin .fde-column .fde-evidence,.fde-admin .fde-column pre{max-height:none;overflow:visible}.fde-admin .fde-layout-tools{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}.fde-admin .fde-layout-presets,.fde-admin .fde-mobile-parts{display:flex;gap:18px;border-bottom:1px solid var(--border);background:transparent;padding:0;border-radius:0}.fde-admin .fde-layout-tab{font:inherit;font-size:12px;padding:8px 0;border:0;border-bottom:2px solid transparent;border-radius:0;box-shadow:none;background:transparent;color:var(--ink-2);cursor:pointer}.fde-admin .fde-layout-tab[aria-pressed=true]{color:var(--accent);border-bottom-color:var(--accent)}.fde-admin .fde-mobile-parts{margin-bottom:12px}.fde-admin .fde-workspace[data-compact=true]{min-height:0}.fde-admin .fde-workspace[data-compact=true]>.fde-column{border:0}.fde-admin .fde-workspace[data-compact=true] .fde-column-collapse{display:none}.fde-admin .fde-workspace[data-compact=true] .fde-assistant{position:static}.fde-admin .fde-workspace[data-compact=true] .fde-column-content{width:100%}
  `)
  const notice = node('div', '', 'fde-notice')
  notice.setAttribute('role', 'status'); notice.setAttribute('aria-live', 'polite')
  const nav = node('div', '', 'fde-tabs'); nav.setAttribute('role', 'tablist'); nav.setAttribute('aria-label', '测试台页面')
  const body = node('div', '', 'fde-body')
  const heading = node('header', '', 'fde-heading')
  // Menu content also uses embedded=true, but has no enclosing title/back container.
  const withinContainer = options.headingProvided ?? (options.embedded === true && typeof options.onBack === 'function')
  heading.hidden = !!withinContainer
  if (!withinContainer) heading.append(node('div','FDE开发管理 / 测试台','fde-breadcrumb'),node('h2','测试台'),node('p','准备一次，自动重跑；平时只看问题。','fde-help'))
  style.textContent += ".fde-admin .fde-heading{margin:0 0 24px}.fde-admin .fde-heading h2{line-height:1.4;margin:0}.fde-admin .fde-heading .fde-help{font-size:13px;margin:6px 0 0}.fde-admin .fde-heading .fde-breadcrumb{display:none}.fde-admin .fde-tabs{margin:0;gap:4px;border:0;position:relative;z-index:1}.fde-admin .fde-tabs .fde-tab{flex:none;min-height:42px;line-height:20px;padding:10px 20px;border:1px solid var(--border-soft,var(--border));border-bottom:1px solid var(--border-soft,var(--border));border-radius:7px 7px 0 0;white-space:nowrap;background:color-mix(in srgb,var(--bg) 94%,var(--ink-3) 6%)}.fde-admin .fde-tabs [aria-selected=true]{border:1px solid var(--border);border-bottom:0;background:var(--card);color:var(--ink);font-weight:600;border-bottom:0;border-color:color-mix(in srgb,var(--border) 70%,var(--ink-3))}.fde-admin .fde-page-body{padding:20px;border:1px solid var(--border);border-radius:0 10px 10px 10px;background:var(--card);margin-top:-1px;min-width:0}.fde-admin .fde-body{min-width:0}@media(max-width:560px){.fde-admin{padding:16px}.fde-admin .fde-tabs{gap:4px}.fde-admin .fde-tabs .fde-tab{padding-left:16px;padding-right:16px}.fde-admin .fde-page-body{padding:16px}}"
  const pageBody = node('div', '', 'fde-page-body')
  pageBody.append(notice, body)
  root.append(style, heading, nav, pageBody)
  const kinds = { smoke: '冒烟', functional: '功能与集成', regression: '回归', uat: 'UAT 业务验收', exploratory: '探索与反向', quality: '体验与质量' }
  const labels = { queued: '排队中', running: '执行中', failed: '执行失败', blocked: '环境阻塞', cancelled: '已取消', waiting: '等待补充', completed: '执行完成', interrupted: '执行中断', timeout: '已超时', timed_out: '已超时', automatic_pass: '自动检查通过', pending: '待人工验收', rejected: '人工已拒绝', accepted: '人工已接受', unjudged: '尚未验收' }
  let state = { cases: [], runs: [], preferences: [], ready: false }
  const controller = new AbortController()
  let alive = true, busy = false, loading = true, tab = '案例', editor = null, selectedRun = null, runCandidate = null, importing = false
  let assistantTask = requestId(), assistantRevision = 0, proposal = null, chatController = null, chatBusy = false
  let subject = 'dialogue', editorChat = [], importText = '', prefText = '', listFilter = '', draftGoal = '', editorBaseline = null
  let targetFilter = 'main', showArchived = false, mobilePart = 'flow', assistantField = null, batchPlan = null
  const selectedCases = new Set()
  const runKeys = new Map(), reviewDrafts = new Map(), resumeDrafts = new Map()
  const clone = value => JSON.parse(JSON.stringify(value))
  const editorChanged = (current, saved) => {
    if (!current || !saved) return current !== saved
    const normalize = value => JSON.stringify({ ...value, token_budget: Number(value.token_budget || 100000) })
    return normalize(current) !== normalize(saved)
  }
  const hasDirtyContent = () => !!(editor && editorChanged(editor, editorBaseline)) || !!draftGoal.trim() || !!importText.trim() || !!prefText.trim() || [...reviewDrafts.values(), ...resumeDrafts.values()].some(value => !!value.trim())
  const reportDirty = () => options.onDirtyChange?.(hasDirtyContent())
  const showNotice = (message, error = false) => { notice.replaceChildren();notice.setAttribute('role', error ? 'alert' : 'status');if(message){const content=node('span',message,'fde-notice-text'),close=button('×',()=>showNotice(''));close.setAttribute('aria-label','关闭操作提示');close.disabled=false;notice.append(content,close)} }
  const clearSuccessNotice = () => {if(notice.getAttribute('role')==='status')showNotice('')}
  const button = (text, fn, primary = false) => { const b = node('button', text, `btn${primary ? ' primary' : ''}`); b.type = 'button'; b.onclick = fn; b.disabled = busy; return b }
  const text = (value, fallback = '未知') => value === undefined || value === null || value === '' ? fallback : String(value)
  const date = value => { if (!value) return '未记录'; const d = new Date(typeof value === 'number' ? value * 1000 : value); return Number.isNaN(d.valueOf()) ? '未记录' : d.toLocaleString('zh-CN',{hour12:false}) }
  const acceptance = run => ['failed', 'blocked', 'cancelled', 'timeout', 'timed_out', 'interrupted'].includes(run.state) && run.acceptance === 'pending' ? 'unjudged' : run.acceptance
  const badge = value => { const b = node('span', labels[value] || value || '未知', 'fde-badge'); b.dataset.tone = value || ''; return b }
  function statusLabel(value) {const b=badge(value);b.className='fde-status';return b}
  async function invoke(payload) {
    const response = await options.client.invoke(payload, { signal: controller.signal })
    if (!response?.ok) throw new Error(typeof response?.error === 'string' ? response.error : response?.error?.message || response?.detail || '操作未完成，请重试')
    return response.result
  }
  let activeUpload = null, uploadCancelled = false
  const maxFileBytes = () => state.upload_limits?.max_file_bytes || 120517260
  function checkFile(file) {
    if (!file.size || file.size > maxFileBytes()) throw Error(`单文件上限120.52MB（${maxFileBytes()}字节），空文件不能上传`)
  }
  async function uploadFile(file, purpose) {
    checkFile(file)
    uploadCancelled = false
    const started = await invoke({action:'upload_begin',name:file.name,size:file.size,purpose})
    activeUpload = started.upload_id
    const chunkSize = Math.min(started.chunk_bytes || 262144, 262144)
    try {
      for (let offset=0;offset<file.size;offset+=chunkSize) {
        if (uploadCancelled || !alive) throw Error('上传已取消，当前草稿保留')
        showNotice(`正在上传 ${file.name} · ${Math.floor(offset/file.size*100)}%`)
        const cancelUpload=button('取消上传',()=>{uploadCancelled=true;cancelUpload.disabled=true})
        cancelUpload.disabled=false;notice.append(cancelUpload)
        const bytes=new Uint8Array(await file.slice(offset,offset+chunkSize).arrayBuffer())
        let binary='';for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192))
        await invoke({action:'upload_chunk',upload_id:activeUpload,offset,base64:btoa(binary)})
      }
      if (uploadCancelled || !alive) throw Error('上传已取消，当前草稿保留')
      showNotice('上传完成，正在读取文件…')
      const result=await invoke({action:'upload_finish',upload_id:activeUpload})
      activeUpload=null
      showNotice(`已完整读取 ${file.name}，请核对内容`)
      return result
    } finally {
      if(activeUpload){const id=activeUpload;activeUpload=null;try{await invoke({action:'upload_cancel',upload_id:id})}catch{}}
    }
  }
  function field(parent, name, value, change, multiline = false, trackDirty = false) {
    const label = node('label', '', 'fde-field'), input = node(multiline ? 'textarea' : 'input')
    label.append(node('span', name)); input.value = value || ''; input.setAttribute('aria-label', name)
    input.oninput = () => { change(input.value); if (trackDirty) reportDirty() }; label.append(input); parent.append(label); return input
  }
  function toggle(parent, name, checked, change) {
    const row = node('label', '', 'fde-toggle'), wrap = node('span', '', 'switch'), input = node('input'), track = node('span', '', 'slider')
    input.type = 'checkbox'; input.setAttribute('role', 'switch'); input.setAttribute('aria-label', name); input.checked = !!checked
    input.onchange = () => { change(input.checked); reportDirty() }; wrap.append(input, track); row.append(node('span', name),wrap); parent.append(row); return input
  }
  function actions(parent, ...buttons) { const row = node('div', '', 'fde-actions'); row.append(...buttons); parent.append(row); return row }
  function download(name, value) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' }))
    const anchor = node('a'); anchor.href = url; anchor.download = name; root.append(anchor); anchor.click(); anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  async function load() {
    const result = await invoke({ action: 'status', include_archived: showArchived })
    if (!alive) return
    state = { ...state, ...result }; loading = false
  }
  // Keep the live form mounted on errors. Disabling controls cannot erase drafts or focus.
  async function act(work, success = '') {
    if (busy || !alive) return
    busy = true
    const disabled = Array.from(root.querySelectorAll('button,input,textarea,select')).map(control => [control, control.disabled])
    for (const [control] of disabled) control.disabled = true
    try { await work(); if (alive && success) showNotice(success) } catch (error) { if (alive) showNotice(error.message || '操作失败，请重试', true) }
    finally { busy = false; for (const [control, before] of disabled) if (control.isConnected) control.disabled = before; if (alive) root.querySelectorAll('[data-after-busy]').forEach(b => { b.disabled = false; delete b.dataset.afterBusy }) }
  }
  let layoutKey='', layoutOpen=['assistant','flow'], layoutManual=false, allContentOpen=false
  const contentFolds=new Map()
  function preserveFolds(restore=false,parent=root){
    const counts=new Map()
    for(const detail of parent.querySelectorAll('.fde-workspace details')){
      const label=detail.dataset.uiKey||detail.querySelector(':scope > summary')?.textContent||'details'
      const occurrence=counts.get(label)||0;counts.set(label,occurrence+1)
      const key=label+':'+occurrence
      if(restore){if(contentFolds.has(key))detail.open=contentFolds.get(key);detail.addEventListener('toggle',()=>contentFolds.set(key,detail.open),{signal:controller.signal})}
      else contentFolds.set(key,detail.open)
    }
  }
  function render(){
    const key=editor?'editor:'+assistantTask:selectedRun?'history:'+(selectedRun.case_id||selectedRun.case_snapshot?.id||selectedRun.id):''
    const enteringWorkspace=!!key&&key!==layoutKey
    if(key!==layoutKey){layoutKey=key;layoutOpen=selectedRun?['flow','result']:['assistant','flow'];layoutManual=false;allContentOpen=false;contentFolds.clear()}
    else preserveFolds()
    const draw=()=>{renderContent();preserveFolds(true);resizeStudio();if(enteringWorkspace)root.scrollIntoView({block:'start',inline:'nearest',behavior:'instant'})}
    return typeof options.preserveView==='function'?options.preserveView(JSON.stringify([tab,subject,key,selectedRun?.id,editorEditing,resultTab,targetFilter,listFilter,importing]),draw):draw()
  }
 function renderContent() {
    if (!alive) return
    reportDirty()
    nav.replaceChildren(); body.replaceChildren(); root.classList.toggle('fde-studio-open',!!(editor||selectedRun));heading.hidden=!!(withinContainer||editor||selectedRun);resizeStudio()
    for (const name of (editor || selectedRun ? [] : [...(state.regression_available ? ['插件回归'] : []), '回归测试', '对话测试', '权限测试', '待处理问题'])) {
      const b = button(name, () => { clearSuccessNotice();tab = ['待处理问题','插件回归'].includes(name) ? name : '案例'; targetFilter = name === '对话测试' ? 'main' : ''; selectedCases.clear(); subject = {'回归测试':'regression','对话测试':'dialogue','权限测试':'permission'}[name] || subject; render() }); b.className='fde-tab'; if(name==='待处理问题'){b.classList.add('fde-issue-tab');const count=node('span',String(new Set((state.issues||[]).filter(i=>i.state!=='resolved').map(i=>i.case_id||i.case_title)).size),'fde-meta');count.setAttribute('aria-hidden','true');b.append(count)} b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', String(['待处理问题','插件回归'].includes(name) ? tab === name : tab === '案例' && subject === {'回归测试':'regression','对话测试':'dialogue','权限测试':'permission'}[name])); nav.append(b)
    }
    if (loading) { body.append(node('p', '正在读取案例与执行环境…', 'fde-help')); body.append(button('重试', () => act(async () => { await load(); render() }))); return }
    if (tab === '案例') { if (editor) renderEditor(); else if (importing) renderImport(); else renderCases() }
    else if (tab === '执行记录') { if (selectedRun) renderRun(); else renderRuns() }
    else if (tab === '待处理问题') renderIssues()
    else renderPreferences()
    // Newly rendered action controls become usable only once their enclosing action finishes.
    if (busy) root.querySelectorAll('button,input,textarea,select').forEach(b => { if (!b.disabled) { b.disabled = true; b.dataset.afterBusy = '1' } else if (b.tagName === 'BUTTON' && !b.dataset.permanentDisabled) b.dataset.afterBusy = '1' })
  }
  function newCase() {
    clearSuccessNotice();resultTab='result'
    chatController?.abort();chatBusy=false
    editor = { title: '', kind: 'regression', subject, materials: [], criteria: [], confirmed: false, goal: '', story: '', expected: '', category: '', difficulty: '', dialogue_target: 'main', quality_enabled: subject==='dialogue', steps: [{ message: '', checks: [] }], human_review: true, shared: false }
    editorBaseline = clone(editor)
    editorRun=null;editorEditing=true;mobilePart='flow'
    draftGoal = ''; editorChat = []; proposal = null; assistantTask=requestId(); assistantRevision=0; runCandidate = null; render()
  }
  function environment() {
    const ready = state.ready === true || state.ready?.ready === true
    if(state.environment?.model_connections_only)return node('p',ready ? '可运行已验证的本人模型与本地确定性检查；不会调用原主对话。' : '本地确定性检查可运行。模型用例请先在模型接入中验证本人连接。','fde-help')
    if(!ready&&(state.environment?.local_targets||[]).length)return node('p','本地确定性检查可运行。对话、模型评分和整卷执行尚未接通，案例可继续维护。','fde-help')
    return node('p', ready ? '对话执行接口已就绪 · 按当前账号权限执行，不代表 UI 自动点击。运行前请确认允许的操作。' : `执行环境尚未就绪${state.ready?.reason ? '：' + state.ready.reason : '，可以先准备案例。'}`, 'fde-help')
  }
  const caseRuns = c => state.runs.filter(r=>(r.case_id||r.case_snapshot?.id)===c.id)
  const inFlight = c => caseRuns(c).some(r=>['running','queued','waiting'].includes(r.state))
  function runBlock(c) {
    if(c.archived)return '已移出'
    if(c.read_only)return '共享只读，请先复用'
    if((c.subject||'regression')==='permission')return '多身份执行尚未接通'
    if((c.execution_target||'dialogue')!=='dialogue')return '业务工作台尚未接通'
    const local=(state.environment?.local_targets||[]).some(t=>t.id===c.dialogue_target)
    const model=state.environment?.model_connections_only&&(state.environment?.evaluation_targets||[]).find(t=>t.id===c.dialogue_target)
    if(!local&&state.environment?.model_connections_only&&!model)return '请选择已验证的本人模型或本地检查'
    if(!local&&!(state.ready===true||state.ready?.ready===true))return '执行环境未就绪'
    if(c.confirmed!==true)return '材料与标准未确认'
    const hasCriteria=(c.criteria||[]).some(v=>typeof v==='string'&&v.trim());const hasChecks=(c.steps||[]).some(step=>(step.checks||[]).length>0)
    if(model&&Object.keys(c.target_context||{}).length)return '独立模型不读取旧目标参数'
    if(model&&(c.materials||[]).some(m=>m.raw_required&&(m.role!=='reference'||hasCriteria)))return '独立模型不能读取原件，请提供可读文本'
    if(model&&hasCriteria&&!model.judge)return '评分需要不同型号的默认连接'
    if(local&&((c.steps||[]).length!==1||!hasChecks||hasCriteria||c.quality_enabled||(c.materials||[]).length||Object.keys(c.target_context||{}).length))return '本地目录检查只支持一步文字断言'
    if(c.quality_enabled===true&&!hasCriteria)return '内容品质量表需要检查标准'
    if(!hasCriteria&&!hasChecks)return '检查标准为空'
    if(inFlight(c))return '已有在途运行'
    return ''
  }
  function dialogueTargets(){const targets=new Map([['main',{id:'main',label:'主对话'}]]);for(const t of [...(state.environment?.evaluation_targets||[]),...(state.environment?.local_targets||[])])if(t.id)targets.set(t.id,{id:t.id,label:t.label||t.id});for(const c of state.cases)if(c.dialogue_target&&!targets.has(c.dialogue_target))targets.set(c.dialogue_target,{id:c.dialogue_target,label:c.dialogue_target});return [...targets.values()]}
  function targetLabel(id='main'){return dialogueTargets().find(item=>item.id===id)?.label||id}
  function visibleCases() {
    return state.cases.filter(c=>(c.subject||'regression')===subject)
      .filter(c=>!targetFilter||(c.dialogue_target||'main')===targetFilter)
      .filter(c=>`${c.case_code||''} ${c.title} ${c.story||''} ${c.goal} ${c.category||''}`.toLowerCase().includes(listFilter.toLowerCase()))
  }
  function qualityLabel(run) {
    if(run?.evaluation_protocol==='local-peer-read-v1')return '确定性检查不评分'
    const q=run?.assessment?.quality
    return !run?'未评分':run.state!=='completed'?'未评分（执行未完成）':!q?'未评分（旧版）':q.state==='scored'&&Number.isFinite(q.score)?`${q.score} / 100`:'未评分'
  }
  function metrics(run) {
    if(!run)return '耗时未知 · 用量未知'
    const start=typeof run.started_at==='number'?run.started_at*1000:Date.parse(run.started_at)
    const end=typeof run.finished_at==='number'?run.finished_at*1000:Date.parse(run.finished_at)
    const seconds=Number.isFinite(start)&&Number.isFinite(end)?Math.max(0,(end-start)/1000).toFixed(1)+' 秒':'未知'
    if(run.evaluation_protocol==='local-peer-read-v1')return `总耗时 ${seconds} · 未调用模型`
    const usage=run.usage?.total_tokens??(typeof run.usage==='number'?run.usage:null)
    const judge=run.assessment?.usage?.total_tokens
    const total=Number.isFinite(usage)&&Number.isFinite(judge)&&run.usage?.settled!==false&&run.assessment?.usage?.settled!==false?usage+judge:null
    return `总耗时 ${seconds} · ${total==null?`执行 ${usage==null?'未知':usage+' tok'} · 评审 ${judge==null?'未知':judge+' tok'}`:`总用量 ${total} tok`}`
  }
  function openCase(c) {
    clearSuccessNotice()
    chatController?.abort();assistantRevision=0;assistantTask=requestId();chatBusy=false
    editor=clone(c);editor.steps ||= [];editor.criteria ||= [];editorBaseline=clone(editor)
    selectedRun=null;editorRun=null;editorEditing=!c.id;resultTab='result';editorChat=[];draftGoal='';proposal=null;mobilePart='flow';tab='案例';render()
  }
  function openHistory(c) {
    const runs=caseRuns(c)
    if(!runs.length){showNotice('此案例尚无运行历史');return}
    clearSuccessNotice();resultTab='result'
    act(async()=>{selectedRun=await invoke({action:'run_get',id:runs[0].id});editor=null;editorBaseline=null;tab='执行记录';mobilePart='result';render()})
  }
  async function launch(c) {
    const reason=runBlock(c);if(reason)throw Error('未执行：'+reason)
    if(!runKeys.has(c.id))runKeys.set(c.id,requestId())
    const result=await invoke({action:'run_start',case_id:c.id,idempotency_key:runKeys.get(c.id)})
    const id=result.id||result.run_id||result.run?.id
    if(!id)throw Error('执行已请求，但没有返回记录标识；请刷新历史核对')
    runKeys.delete(c.id)
    return result.events?result:await invoke({action:'run_get',id})
  }
  function planBatch() {
    const scope=visibleCases().filter(c=>!selectedCases.size||selectedCases.has(c.id))
    const eligible=scope.filter(c=>!runBlock(c));const chosen=eligible.slice(0,20)
    batchPlan={cases:chosen,total:chosen.length,skipped:scope.filter(c=>runBlock(c)).map(c=>`${c.case_code||c.title}：${runBlock(c)}`),overflow:Math.max(0,eligible.length-20)}
    render();runBatch()
  }
  function runBatch(){return act(async()=>{const planned=batchPlan.cases.slice();let count=0;for(const c of planned){const r=await launch(c);state.runs=[r,...state.runs.filter(x=>x.id!==r.id)];count++;batchPlan.cases=batchPlan.cases.filter(x=>x.id!==c.id);batchPlan.completed=[...(batchPlan.completed||[]),{case_id:c.id,run_id:r.id}];render()}await load();render();showNotice(`已加入${count}项串行队列；运行编号和结果保留在历史`)})}
  function renderCases() {
    const toolbar=node('div','','fde-row fde-toolbar');toolbar.append(node('span','准备一次，自动重跑；日常在列表运行，深入调试再打开。','fde-help'))
    const batchButton=button(selectedCases.size?'一键测试所选':'一键测试当前筛选',planBatch);batchButton.dataset.batchAction='1';actions(toolbar,button('＋ 新增测试',newCase,true),batchButton);body.append(toolbar)
    const filters=node('div','','fde-filters');body.append(filters)
    field(filters,'查找案例',listFilter,value=>{listFilter=value;selectedCases.clear();renderCaseList(list)})
    const target=node('select');target.setAttribute('aria-label','被测对象');target.append(new Option('全部对象',''),new Option('主对话','main'))
    for(const item of dialogueTargets())if(item.id!=='main')target.append(new Option(item.label,item.id))
    target.value=targetFilter;target.onchange=()=>{targetFilter=target.value;selectedCases.clear();render()};const targetLabel=node('label','','fde-field fde-target-field');targetLabel.append(node('span','被测对象'),target);filters.append(targetLabel)
    const more=node('details','','fde-toolbox');more.append(node('summary','导入、执行记录与检查偏好'))
    actions(more,button('导入案例',()=>{importing=true;render()}),button('导出案例',()=>download('fde-cases.json',state.cases)),button('刷新',()=>act(async()=>{await load();render()})),button('执行记录',()=>{tab='执行记录';render()}),button('检查偏好',()=>{tab='检查偏好';render()}),button('导入Promptfoo',()=>{importing=true;render()}),button(showArchived?'隐藏已移出':'查看已移出',()=>act(async()=>{showArchived=!showArchived;await load();render()})))
    more.append(environment())
    if(subject==='permission')body.append(node('p','多身份执行通道尚未就绪；可以准备案例，不会用管理员对话代替权限验证。','fde-help'))
    if(batchPlan){const box=node('section','','fde-card fde-batch');box.append(node('h3',`串行计划：${batchPlan.total} 项 · 已提交${batchPlan.completed?.length||0} · 剩余${batchPlan.cases.length} · 最多20项`),node('p',batchPlan.cases.map(c=>c.case_code||c.title).join('、')||'没有可执行案例','fde-help'),node('p',`跳过 ${batchPlan.skipped.length} 项；超过上限 ${batchPlan.overflow} 项。`,'fde-help'))
      for(const done of batchPlan.completed||[])box.append(node('p',`已提交 ${done.case_id} · 运行 ${done.run_id}`,'fde-meta'));for(const reason of batchPlan.skipped)box.append(node('p',reason,'fde-meta'))
      if(batchPlan.cases.length)actions(box,button('重试剩余',runBatch,true));box.append(button('收起批次进度',()=>{batchPlan=null;render()}));body.append(box)}
    const list=node('div','','fde-list fde-case-table');body.append(list);renderCaseList(list);body.append(more)
    const recent=node('details');recent.append(node('summary','最近执行'));for(const r of state.runs.slice(0,5))recent.append(node('p',`${r.case_snapshot?.title||'测试'} · ${labels[r.state]||r.state}`,'fde-meta'),button('查看结果',()=>act(async()=>{selectedRun=await invoke({action:'run_get',id:r.id});tab='执行记录';render()})));body.append(recent)
  }
  function renderCaseList(list) {
    list.replaceChildren();const visible=visibleCases();const batch=root.querySelector('[data-batch-action]');if(batch)batch.textContent=selectedCases.size?'一键测试所选':'一键测试当前筛选'
    const head=node('div','','fde-table-head');for(const label of ['选择 / 编号','案例与背景目的','预期标准','最新状态 / 品质','耗时 / 用量','操作'])head.append(node('span',label));list.append(head)
    if(!visible.length)list.append(node('div','没有匹配的案例；可调整筛选或新增测试。','fde-empty'))
    for(const [index,c] of visible.entries()){
      const row=node('article','','fde-case-row');row.dataset.caseId=c.id
      const number=node('div','','fde-case-number'),check=node('input');check.type='checkbox';check.setAttribute('aria-label',`选择 ${c.title}`);check.checked=selectedCases.has(c.id);check.onchange=()=>{check.checked?selectedCases.add(c.id):selectedCases.delete(c.id);const batch=root.querySelector('[data-batch-action]');if(batch)batch.textContent=selectedCases.size?'一键测试所选':'一键测试当前筛选'};number.append(check,node('span',`${index+1}. ${c.case_code||'编号待分配'}`));row.append(number)
      const info=node('div');info.append(node('h3',c.title),node('p',c.story||c.goal||'尚未补充背景','fde-case-story'),node('p',`目的：${c.goal||'尚未填写'}`,'fde-meta fde-case-purpose'),node('span',[c.category,c.difficulty,targetLabel(c.dialogue_target||'main')].filter(Boolean).join(' · '),'fde-meta'));row.append(info)
      const expected=node('div');expected.append(node('p',c.expected||'尚未补充预期','fde-case-story'),node('p',(c.criteria||[]).join('；')||'检查标准为空','fde-meta fde-case-criteria'));row.append(expected)
      const runs=caseRuns(c),latest=runs[0],lastCompleted=runs.find(r=>r.state==='completed'),status=node('div');status.append(latest?badge(latest.state==='completed'?acceptance(latest):latest.state):node('span',c.confirmed?'未运行':'待确认','fde-meta'),node('p',qualityLabel(latest),'fde-quality'));if(latest&&latest.state!=='completed'&&lastCompleted)status.append(node('p',`上次完成：${labels[acceptance(lastCompleted)]||acceptance(lastCompleted)} · ${qualityLabel(lastCompleted)}`,'fde-meta'));if(latest?.case_snapshot?.revision && latest.case_snapshot.revision!==c.revision)status.append(node('p',`上次修订r${latest.case_snapshot.revision} · 当前r${c.revision}未测`,'fde-meta'));if(c.archived)status.append(node('span','已移出','fde-badge'));row.append(status)
      const use=node('div');use.append(node('p',metrics(latest),'fde-meta'),node('p',latest?date(latest.started_at):'未运行','fde-meta'));row.append(use)
      const controls=node('div','','fde-case-controls'),run=button('运行',()=>start(c),true);const reason=runBlock(c);run.disabled=busy||!!reason;if(reason){run.dataset.permanentDisabled='1';run.title=reason}
      if(!c.archived)controls.append(run)
      const history=button(`历史${runs.length?' · '+runs.length:''}`,()=>openHistory(c));if(!runs.length){history.disabled=true;history.dataset.permanentDisabled='1';history.title='尚无运行记录'}
      controls.append(button(c.read_only?'查看共享流程':'调试',()=>openCase(c)),history)
      const more=node('details');more.append(node('summary','更多'));actions(more,button('复用流程',()=>act(async()=>{const result=await invoke({action:'case_reuse',id:c.id});await load();openCase(result.case||result)})))
      if(!c.read_only)more.append(button(c.archived?'恢复案例':'移出日常列表',()=>act(async()=>{await invoke({action:c.archived?'case_restore':'case_delete',id:c.id});await load();render()},c.archived?'案例已恢复':'已移出，历史仍保留')))
      controls.append(more);if(reason)controls.append(node('span',reason,'fde-meta'));row.append(controls);list.append(row)
    }
  }
  function unconfirm() {
    if(!editor)return
    editor.confirmed=false
    const control=root.querySelector('input[role="switch"][aria-label="材料与检查标准已确认"]')
    if(control)control.checked=false
    const execute=[...root.querySelectorAll('button')].find(b=>b.textContent==='开始执行');if(execute){execute.disabled=true;execute.dataset.permanentDisabled='1';execute.title='内容已修改，请保存并重新确认标准'}
  }
  function mergeDraft(current,draft) {
    const content={};for(const key of ['title','goal','story','expected','steps','criteria'])if(key in draft)content[key]=draft[key]
    return {...current,...content,confirmed:false}
  }
  function resizeStudio(){
    const workspace=root.querySelector('.fde-workspace');if(!workspace)return
    const compact=workspace.getBoundingClientRect().width<680,wrap=layoutOpen.length===3&&workspace.getBoundingClientRect().width<1210
    workspace.dataset.compact=String(compact);workspace.classList.toggle('fde-wrap-three',wrap)
    workspace.style.gridTemplateColumns=compact?'minmax(0,1fr)':wrap?'repeat(2,minmax(0,1fr))':['assistant','flow','result'].map(id=>layoutOpen.includes(id)?'minmax(0,1fr)':'44px').join(' ')
    for(const column of workspace.children){const id=column.dataset.column,open=layoutOpen.includes(id);column.dataset.open=String(open);column.hidden=compact&&id!==mobilePart;column.querySelector('.fde-column-content').hidden=!compact&&!open;column.querySelector('.fde-column-rail').hidden=compact||open;column.style.gridColumn=wrap&&id==='result'?'1 / -1':'';column.querySelector('.fde-column-rail').setAttribute('aria-expanded',String(open));column.querySelector('.fde-column-collapse').setAttribute('aria-expanded',String(open))}
    root.querySelector('.fde-layout-presets').hidden=compact;root.querySelector('.fde-mobile-parts').hidden=!compact
    for(const b of root.querySelectorAll('[data-layout]'))b.setAttribute('aria-pressed',String(b.dataset.layout===layoutOpen.join(',')))
    for(const b of root.querySelectorAll('[data-mobile]'))b.setAttribute('aria-pressed',String(b.dataset.mobile===mobilePart))
  }
  const studioObserver=new ResizeObserver(resizeStudio);studioObserver.observe(root)
  window.addEventListener('resize',resizeStudio,{signal:controller.signal})
  function workspaceToolbar(title,status,onBack) {
    const c=editor||selectedRun?.case_snapshot||{},bar=node('header','','fde-detail-top')
    const breadcrumb=node('div','','fde-detail-breadcrumb'),back=button('← 返回'+{'regression':'回归测试','dialogue':'对话测试','permission':'权限测试'}[subject],onBack);back.classList.add('fde-back');breadcrumb.append(back,node('span',selectedRun?'/ 历史结果':'/ 调试','fde-meta'),node('span',c.case_code||state.cases.find(item=>item.id===(selectedRun?.case_id||c.id))?.case_code||(selectedRun?'编号未记录':'新增案例'),'fde-meta'));bar.append(breadcrumb)
    const row=node('div','','fde-row'),titleBlock=node('div','','fde-detail-title');titleBlock.append(node('h2',title));titleBlock.append(node('div',`${targetLabel(c.dialogue_target||'main')} · ${c.category||'分类未填写'} · ${c.difficulty||'难度未填写'} · ${selectedRun?'冻结修订':c.confirmed?'已确认':'待确认'} r${c.revision||'未保存'} · ${caseRuns(c).length} 次历史`,'fde-detail-meta'));row.append(titleBlock)
    if(editor){const run=button('运行',()=>start(editor),true),reason=runBlock(editor);const blocked=!editor.id||!!reason||editorChanged(editor,editorBaseline);run.disabled=busy||blocked;if(blocked){run.dataset.permanentDisabled='1';run.title=reason||'请先保存修改'};row.append(run)}else row.append(node('span',status,'fde-meta'))
    bar.append(row);body.append(bar)
  }
  function chatMessage(parent,who,message,role='assistant') {
    const bubble=node('div','','fde-message');bubble.dataset.role=role;bubble.append(node('div',who,'fde-who'),node('pre',message,'fde-evidence'));parent.append(bubble)
  }
  function runFlow(parent,run) {
    const flow=node('div','','fde-flow')
    for(const [index,step] of (run.case_snapshot?.steps||[]).entries()){
      const row=node('div','','fde-flow-step fde-flow-label');const event=(run.events||[])[index];const complete=event&&!event.error&&!(event.checks||[]).some(c=>c.passed===false)&&(!event.state||['ok','completed'].includes(event.state));row.append(node('span',complete?'✓':String(index+1),'fde-stepnum'),node('span',step.message,'fde-flow-title'));if(event)row.append(node('span',`${event.elapsed??'未知'} 秒`,'fde-meta'));flow.append(row)
    }
    parent.append(flow)
  }
  async function sendAssistant(){
    if(chatBusy||busy||!alive)return
    if(!draftGoal.trim()){showNotice('请描述测试目标或补充说明',true);return}
    const editField=assistantField, current=editor, snapshot=JSON.stringify(current), task=current.id||assistantTask, message=draftGoal, history=editorChat.map(m=>({role:m.role,content:m.text})), revision=++assistantRevision
    chatController=new AbortController();const ownController=chatController;chatBusy=true;proposal=null
    editorChat.push({role:'user',text:message});render()
    try{
      const response=await options.client.invoke({action:'chat',...(editField?{edit_field:editField}:{}),message,draft:clone(current),history,task_id:task,base_revision:revision},{signal:AbortSignal.any([controller.signal,ownController.signal])})
      if(ownController.signal.aborted||!alive)return
      if(!response?.ok)throw Error(typeof response?.error==='string'?response.error:'助手未完成回复')
      const result=response.result
      if(!editor||task!==(editor.id||assistantTask)||result.task_id!==task||result.base_revision!==revision)return
      editorChat.push({role:'assistant',text:result.reply});if(draftGoal===message)draftGoal=''
      if(Object.keys(result.patch||{}).length){
        if(snapshot!==JSON.stringify(editor))showNotice('回复期间草稿有修改，建议已过期；人工内容保留',true)
        else {const patch=editField?Object.fromEntries(Object.entries(result.patch).filter(([key])=>key===editField)):result.patch;proposal={patch,snapshot,task}}
      }
      render()
    }catch(error){if(!ownController.signal.aborted&&alive)showNotice('本轮未完成，当前草稿和输入保留。'+(error.message||'请重试'),true)}
    finally{if(chatController===ownController)chatBusy=false;if(alive)render()}
  }
  function renderEditor() {
    workspaceToolbar(editor.title || '新增'+{'regression':'回归测试','dialogue':'对话测试','permission':'权限测试'}[subject],'准备测试',async()=>{
      const editorDirty=(editor&&editorChanged(editor,editorBaseline))||!!draftGoal.trim()
      if(editorDirty&&(!options.confirmDiscard||!(await options.confirmDiscard())))return
      editor=null;editorBaseline=null;draftGoal='';render()
    })
    const workspace=node('div','','fde-workspace'),left=node('section','','fde-card fde-assistant'),form=node('section','','fde-card fde-form'),resultPanel=node('section','','fde-card fde-result');workspace.append(left,form,resultPanel);body.append(workspace);renderResultPanel(resultPanel,editor)
    const chathead=node('div','','fde-row');chathead.append(node('h3','准备AI'),node('span','测试助手','fde-meta'),node('span','不自动保存或确认','fde-meta'));left.append(chathead)
    chatMessage(left,'测试助手',subject==='dialogue'?'描述对话场景、已知事实和不能发生的事。回答可有不同写法，检查标准需要明确。':subject==='permission'?'说明谁可以做什么、谁不能。执行前需准备获准的隔离环境和真实测试身份。':'添加材料，告诉我以后要保证什么；已有正确成果可一起提供。')
    for(const message of editorChat)chatMessage(left,message.role==='user'?'你':'测试助手',message.text,message.role==='user'?'user':'assistant')
    const chatScroll=node('div','','fde-assistant-scroll');chatScroll.dataset.dshScrollPolicy='follow-end';while(left.children.length>1)chatScroll.append(left.children[1]);left.append(chatScroll)
    const composer=node('div','','fde-composer');left.append(composer)
    const prompt=field(composer,'测试要求或补充说明',draftGoal,v=>{draftGoal=v;reportDirty()},true);prompt.placeholder='说清目标即可，AI整理流程和检查点。'
    const composerActions=node('div','','fde-row');composer.append(composerActions)
    const send=button(chatBusy?'回复中…':'发送',()=>{assistantField=null;sendAssistant()},true);send.disabled=chatBusy
    const cancel=button('取消本轮',()=>{chatController?.abort();proposal=null;showNotice('本轮已取消，当前草稿保留')});cancel.hidden=!chatBusy
    const materialInput=node('input');materialInput.type='file';materialInput.accept='.pdf,.docx,.xlsx,.xls,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff,.txt,.md,.csv,.json';materialInput.setAttribute('aria-label','添加材料')
    materialInput.hidden=true;materialInput.onchange=()=>act(async()=>{
      const file=materialInput.files?.[0];if(!file)return
      const material=await uploadFile(file,'material')
      editor.materials=[...(editor.materials||[]),material];unconfirm();render()
    });composerActions.append(button('添加材料',()=>materialInput.click()),cancel,send);composer.append(materialInput)
    materialInput.title='单文件120.52MB；PDF文本、Word、XLSX Excel和UTF-8文本；扫描件需要OCR'
    composer.append(node('p','单文件上限120.52MB；支持Excel（.xlsx/.xls）和图片；图片需选择支持原件的被测插件。可读材料每份最多24000字，超出会明确提示。','fde-help'))
    if(state.environment?.model_connections_only)composer.append(node('p','独立模型仅接收可读文本。输入材料发给所选模型，参考成果只发给评审模型；图片和扫描件保留原件。','fde-help'))
    const materials=node('div','','fde-materials');composer.append(materials)
    for(const [i,m] of (editor.materials||[]).entries()){
      const detail=node('details');detail.append(node('summary',m.name),node('pre',m.content,'fde-evidence'))
      const purpose=node('select');purpose.setAttribute('aria-label',`材料用途 ${m.name}`);purpose.append(new Option('被测系统可见（输入材料）','input'),new Option('仅裁判可见（参考成果）','reference'));purpose.value=m.role||'input';purpose.onchange=()=>{m.role=purpose.value;unconfirm();reportDirty()};detail.append(purpose,node('p',(m.role||'input')==='reference'?'仅给裁判，不能提前发给被测系统。':'给被测系统读取；不要放参考答案。','fde-help'));detail.append(button('移除材料',()=>{editor.materials.splice(i,1);unconfirm();render()}));materials.append(detail)
    }
    if(proposal){
      const box=node('section','','fde-card');box.append(node('h3','建议修改'))
      for(const [key,value] of Object.entries(proposal.patch)){const label={title:'测试名称',goal:'测试目标',story:'背景',expected:'预期',steps:'测试步骤',criteria:'检查标准'}[key];box.append(node('p',label+' · 当前 → 建议','fde-meta'),node('pre',typeof editor[key]==='string'?editor[key]:JSON.stringify(editor[key]),'fde-evidence'),node('pre',Array.isArray(value)?value.map(v=>typeof v==='string'?v:v.message).join('\n'):value,'fde-evidence'))}
      actions(box,button('应用到草稿',()=>{
        if(!editor||proposal.task!==(editor.id||assistantTask)||proposal.snapshot!==JSON.stringify(editor)){proposal=null;showNotice('草稿已经修改，旧建议不能覆盖；请基于现有内容重新提出要求',true);render();return}
        editor=mergeDraft(editor,proposal.patch);editorEditing=true;proposal=null;assistantRevision++;render();showNotice('已应用到未保存草稿，请核对后保存')
      },true),button('保留现有内容',()=>{proposal=null;render()}));chatScroll.append(box)
    }
    const assistantSettings=node('details');assistantSettings.append(node('summary','助手设置'));chatScroll.append(assistantSettings)
    let settingsLoaded=false
    assistantSettings.ontoggle=async()=>{
      if(!assistantSettings.open||settingsLoaded)return
      settingsLoaded=true
      try{
        const settings=await options.client.settings.get();let value=settings.config.assistant_prompt||''
        field(assistantSettings,'专业表达要求',value,v=>value=v,true)
        assistantSettings.append(node('p','只调整本测试助手的专业表达；不会改变工具、权限或确认流程。保存后后续对话生效。','fde-help'))
        assistantSettings.append(button('保存助手设置',()=>act(async()=>{const saved=await options.client.settings.update({assistant_prompt:value},settings.revision);if(saved?.ok===false)throw Error('保存失败');settings.revision=saved.revision;showNotice('助手设置已保存，下一轮使用')})))
      }catch{settingsLoaded=false;assistantSettings.append(node('p','设置读取失败，请重新展开重试','fde-help'))}
    }
    const flowhead=node('div','','fde-row');flowhead.append(node('h3','测试流程'),node('span',{'regression':'回归测试','dialogue':'对话测试','permission':'权限测试'}[subject],'fde-badge'));form.append(flowhead)
    const businessWorkflow=editor.execution_target==='business_workbench'
    if(businessWorkflow)form.append(node('p','这是业务操作流程草稿。请修改实际使用的材料、补填步骤和检查标准；工作台自动执行尚未接通。','fde-help'))
    const prepared=true
    if(!prepared){const empty=node('div','','fde-empty');empty.append(node('p','AI整理后显示流程。'),node('p','材料 → 操作 → 检查标准 → 执行结果','fde-help'));form.append(empty)}
    const manual=prepared?node('div'):node('details');if(!prepared)manual.append(node('summary','手动填写流程'));form.append(manual)
    const content=node('div');manual.append(content)
    field(content,'测试名称',editor.title,v=>editor.title=v,false,true)
    const advanced=node('details');advanced.dataset.uiKey='execution-settings';advanced.append(node('summary','执行预算与高级设置'))
    const top=node('div','','fde-grid');advanced.append(top)
    const typeLabel = node('label', '', 'fde-field'), select = node('select'); select.setAttribute('aria-label', '测试类型'); typeLabel.append(node('span', '测试类型'), select)
    for (const [value, label] of Object.entries(kinds)) { const option = node('option', label); option.value = value; select.append(option) }
    select.value = editor.kind; select.onchange = () => { editor.kind = select.value; if (['uat', 'quality'].includes(editor.kind)) { editor.human_review = true; render() } else reportDirty() }; top.append(typeLabel)
    field(content,'背景',editor.story||'',v=>{editor.story=v;unconfirm()},true,true)
    field(content,'想验证什么',editor.goal,v=>{editor.goal=v;unconfirm()},true,true)
    actions(content,button('帮我完善要求',()=>assistField('goal')),button('完善背景',()=>assistField('story')))
    field(content,'预期结果',editor.expected||'',v=>{editor.expected=v;unconfirm()},true,true)
    actions(content,button('完善预期',()=>assistField('expected')))
    const targetLabel=node('label','','fde-field'),targetSelect=node('select');targetSelect.setAttribute('aria-label','测试执行对象');targetLabel.append(node('span','测试执行对象'),targetSelect);for(const item of dialogueTargets())targetSelect.append(new Option(item.label,item.id));targetSelect.value=editor.dialogue_target||'main';targetSelect.onchange=()=>{editor.dialogue_target=targetSelect.value;unconfirm();reportDirty()};advanced.append(targetLabel)
    toggle(advanced,'启用内容品质评分',editor.quality_enabled===true,v=>{editor.quality_enabled=v;unconfirm()})
    field(advanced,'分类',editor.category||'',v=>{editor.category=v;unconfirm()},false,true)
    field(advanced,'难度',editor.difficulty||'',v=>{editor.difficulty=v;unconfirm()},false,true)
    const aiDraft = node('details');aiDraft.append(node('summary','按目标重新草拟'));advanced.append(aiDraft)
    actions(aiDraft, button('AI 草拟步骤',()=>{draftGoal='根据当前目标完善步骤和检查标准，保留其他人工修改。';sendAssistant()}))
    const flow=node('div','','fde-flow');content.append(flow)
    editor.steps.forEach((step, index) => {
      const card=node('details','','fde-flow-step');card.dataset.uiKey='step:'+index;card.open=true;const summary=node('summary');summary.append(node('span',String(index+1),'fde-stepnum'),node('span',step.message||`步骤 ${index+1} · 待填写输入`,'fde-flow-title'));card.append(summary)
      field(card, `步骤 ${index + 1} · ${businessWorkflow?'操作内容':'发送内容'}`, step.message, v => {step.message=v;unconfirm()}, true, true)
      const checks = node('div', '', 'fde-grid'); card.append(checks)
      for (const [kind, label] of [['contains', '应包含'], ['not_contains', '不应包含']]) {
        const value = (step.checks || []).filter(c => c.kind === kind).map(c => c.text).join('\n')
        field(checks, `步骤 ${index + 1} · ${label}`, value, v => { unconfirm();step.checks = [...(step.checks || []).filter(c => c.kind !== kind), ...v.split('\n').filter(t => t.trim()).map(t => ({ kind, text: t.trim() }))] }, true, true)
      }
      card.append(node('p', '每行一个检查词。关键词通过只是客观检查；内容品质由独立评审提供证据，人工验收另行记录。', 'fde-help'))
      if (editor.steps.length > 1) actions(card, button(`移除步骤 ${index + 1}`, () => { editor.steps.splice(index, 1);unconfirm();render() }))
      flow.append(card)
    })
    actions(advanced, button('添加步骤', () => { editor.steps.push({ message: '', checks: [] });unconfirm();render() }))
    const standards=node('details','','fde-standards');standards.open=false;standards.append(node('summary','检查标准'));content.append(standards)
    field(standards,subject==='dialogue'?'必须做到／禁止发生（不要求唯一答案）':'什么结果才算正确？',(editor.criteria||[]).join('\n'),v=>{editor.criteria=v.split('\n').map(x=>x.trim()).filter(Boolean);unconfirm()},true,true)
    actions(standards,button('帮我完善标准',()=>assistField('criteria')))
    const confirmed=toggle(content,'材料与检查标准已确认',editor.confirmed,v=>editor.confirmed=v)
    confirmed.closest('.fde-toggle').firstElementChild.append(node('div','当前系统回答不会自动成为正确答案。','fde-meta'))
    const budget = field(advanced, '单次 token 上限', String(editor.token_budget || 100000), v => editor.token_budget = Number(v), false, true); budget.type = 'number'; budget.min = '1000'; budget.max = '1000000';
    const timeout=field(advanced,'单轮超时（秒）',String(editor.timeout_s||120),v=>editor.timeout_s=Number(v),false,true);timeout.type='number';timeout.min='1';timeout.max='600'
    const human = toggle(advanced, '需要人工验收', editor.human_review, v => editor.human_review = v)
    if (['uat', 'quality'].includes(editor.kind)) { human.disabled = true; advanced.append(node('p', 'UAT 与体验质量案例必须人工验收。', 'fde-help')) }
    toggle(advanced, '共享为团队模板', editor.shared, v => editor.shared = v)
    advanced.append(node('p', '共享后，获授权同事可查看并复制案例；不共享运行记录或个人检查偏好。', 'fde-help'))
    const foot=node('div','','fde-foot');foot.append(node('p',businessWorkflow?'执行：业务工作台自动操作尚未接通，可先保存流程':'执行：平台已接入模型及工具','fde-help'),node('p','检查：客观检查＋独立AI评审，疑点交人工','fde-help'),node('p',`预算：最多${editor.steps.length}轮 · 单轮${editor.timeout_s||120}秒 · ${editor.token_budget||100000} tok上限`,'fde-help'));content.append(foot)
    const footer=actions(foot, button('保存测试', () => act(async () => {
      if (!editor.title.trim() || !editor.goal.trim() || !editor.steps.length || editor.steps.some(s => !s.message.trim())) throw Error('请填写案例名称、目标和每一步发送内容')
      const saved = { subject: editor.subject || subject, execution_target: editor.execution_target || 'dialogue', materials: editor.materials || [], criteria: editor.criteria || [], confirmed: editor.confirmed===true, story: editor.story||'', expected:editor.expected||'', category:editor.category||'', difficulty:editor.difficulty||'', dialogue_target:editor.dialogue_target||'main', target_context:editor.target_context||{}, quality_enabled:editor.quality_enabled===true, title: editor.title, kind: editor.kind, goal: editor.goal, steps: editor.steps, human_review: editor.human_review, shared: editor.shared, token_budget: editor.token_budget || 100000, timeout_s: editor.timeout_s || 120 }
      if (editor.id) { saved.id = editor.id; saved.expected_revision = editor.revision }
      editor = await invoke({ action: 'case_save', case: saved }); editorBaseline=clone(editor); await load(); render()
    }, '案例已保存，新运行将使用本次修订')))
    const execute=button('开始执行',()=> {if(editorChanged(editor,editorBaseline)){showNotice('请先保存修改，再开始执行',true);return}start(editor)},true);execute.disabled=busy||!editor.id||!!runBlock(editor);if(runBlock(editor)){execute.dataset.permanentDisabled='1';execute.title=runBlock(editor)}if(businessWorkflow){execute.dataset.permanentDisabled='1';execute.title='业务工作台自动执行尚未接通'}if(!editor.id){execute.dataset.permanentDisabled='1';execute.title='请先保存测试'}footer.append(execute);content.append(advanced)
    if(editor.read_only){for(const control of workspace.querySelectorAll('input,textarea,select,button')){control.disabled=true;control.dataset.permanentDisabled='1'}resultPanel.querySelectorAll('button,select').forEach(control=>{control.disabled=busy;delete control.dataset.permanentDisabled});form.prepend(node('p','共享只读案例；回到列表复用后可编辑个人副本。','fde-help'))}
    if(!editorEditing&&editor.id){
      manual.hidden=true
      const read=node('div','','fde-read-flow');form.append(read)
      const controls=node('div','','fde-row');controls.append(node('span',`${editor.case_code||'编号待分配'} · 修订${editor.revision||'未知'}`,'fde-meta'))
      if(!editor.read_only)controls.append(button('直接编辑',()=>{editorEditing=true;render()}));read.append(controls)
      for(const [label,value] of [['背景',editor.story||editor.goal],['测试目的与要求',editor.goal],['预期结果',editor.expected||'尚未补充']]){read.append(node('h3',label),node('pre',value||'尚未填写','fde-evidence'));if(label==='测试目的与要求')actions(read,button('帮我完善要求',()=>assistField('goal')))}
      const materials=node('details');materials.append(node('summary',`材料 · ${editor.materials?.length||0}`));for(const m of editor.materials||[])materials.append(node('p',`${m.name} · ${m.role==='reference'?'仅裁判可见':'被测系统可见'}`,'fde-meta'),node('pre',m.content||'','fde-evidence'));read.append(materials)
      read.append(node('h3','完整用户步骤'));for(const [index,step] of editor.steps.entries())read.append(node('div',`${index+1} · ${step.message}`,'fde-flow-label'),node('p',(step.checks||[]).map(check=>`${check.kind==='not_contains'?'不应包含':'应包含'}：${check.text}`).join('；'),'fde-meta'))
      const fullStandards=node('details');fullStandards.append(node('summary','检查标准'));actions(fullStandards,button('帮我完善标准',()=>assistField('criteria')));for(const criterion of editor.criteria||[])fullStandards.append(node('p',criterion,'fde-help'));read.append(fullStandards)
      read.append(node('p',editor.confirmed?'材料与检查标准已确认':'待确认材料与标准','fde-meta'),node('p',`预算 ${editor.token_budget||100000} tok · 单轮 ${editor.timeout_s||120} 秒`,'fde-meta'))
      const execute=button('开始执行',()=>start(editor),true);const reason=runBlock(editor);execute.disabled=busy||!!reason;if(reason){execute.dataset.permanentDisabled='1';execute.title=reason};read.append(execute)
    }
    partition(workspace)
    chatScroll.scrollTop=chatScroll.scrollHeight
  }
  function renderImport() {
    actions(body, button('返回案例列表', async () => {
      if (importText.trim() && (!options.confirmDiscard || !(await options.confirmDiscard()))) return
      importing = false; importText = ''; render()
    }))
    body.append(node('p', '可上传Excel（.xlsx）或JSON，单文件上限120.52MB。Excel第一行为表头，必填「测试输入」「预期结果」，可选「测试名称」「背景」「分类」；也支持input / expected_output列名。每条数据一行，最多100条，公式请先粘贴为值。上传后先预览，确认导入不会自动执行。原有静态Promptfoo JSON导入保持可用。', 'fde-help'))
    const input = node('input'); input.type = 'file'; input.accept = '.xlsx,.json,application/json'; input.setAttribute('aria-label', '选择案例 Excel 或 JSON 文件'); input.onchange = () => act(async () => {
      const file=input.files?.[0];if(!file)return
      checkFile(file)
      if(file.name.toLowerCase().endsWith('.xlsx')){
        const preview=await uploadFile(file,'cases');importText=JSON.stringify(preview.items,null,2)
      }else{
        const content=await file.text();if(content.length>2000000)throw Error('案例JSON内容超过200万字，请拆分后导入')
        JSON.parse(content);importText=content
      }
      reportDirty();render()
    }); body.append(input)
    if(importText.trim()){try{const preview=JSON.parse(importText);const items=Array.isArray(preview)?preview:preview.items||preview.cases;if(Array.isArray(items)){const list=node('details');list.open=true;list.append(node('summary',`导入预览 · ${items.length}条（尚未保存）`));for(const item of items)list.append(node('p',item.title||item.input||'未命名案例','fde-meta'));body.append(list)}}catch{}}
    field(body, '案例 JSON', importText, v => importText = v, true, true)
    actions(body, button('确认导入', () => act(async () => {
      let parsed; try { parsed = JSON.parse(importText) } catch { throw Error('JSON 格式不正确，请检查后重试') }
      if (parsed.tests) { await invoke({action:'import_promptfoo',config:parsed}); await load(); importing=false;importText='';subject='dialogue';render();return }
      const items = Array.isArray(parsed) ? parsed : parsed.items || parsed.cases
      if (!Array.isArray(items) || !items.length) throw Error('请提供非空案例数组，或含 items / cases 的导出文件')
      await invoke({ action: 'import_cases', items }); await load(); importing = false; importText = ''; render()
    }, '案例已导入，请核对步骤及预期'), true))
  }
  async function start(c) {
    const reason=runBlock(c);if(reason){showNotice('未执行：'+reason,true);return}
    if(editor&&editorChanged(editor,editorBaseline)){showNotice('请先保存修改，再开始执行',true);return}
    await act(async()=>{const run=await launch(c);if(!layoutManual){layoutOpen=['flow','result'];mobilePart='result'}if(editor)editorRun=run;if(selectedRun)selectedRun=run;state.runs=[run,...state.runs.filter(r=>r.id!==run.id)];await load();render();showNotice(`测试已启动：${c.title||'当前案例'}；结果会保存在历史中`)})
  }
  function assistField(key) {
    assistantField=key
    if(!draftGoal.trim())draftGoal={goal:'请根据当前背景、材料和用户步骤完善测试目的与要求，不编造事实；只修改这部分，其他保持。',criteria:'请根据当前案例完善可核对的检查标准，分清明确事实、例外和证据缺口；只改标准，不修改输入或自动确认。',story:'请整理当前材料中谁在什么情况下、为了什么开展测试，不编造背景；只改背景。',expected:'请根据已知材料和测试要求整理可核对的预期结果，缺依据的内容说明缺口；只改预期。'}[key]
    sendAssistant()
  }
  function partition(workspace) {
    const tools=node('div','','fde-layout-tools'),presets=node('div','','fde-layout-presets'),tabs=node('div','','fde-mobile-parts');workspace.before(tools,tabs);tools.append(presets)
    for(const [ids,label] of [[['assistant','flow'],'AI＋流程'],[['flow','result'],'流程＋结果'],[['assistant','flow','result'],'三栏展开']]){const b=button(label,()=>{layoutOpen=ids.slice();layoutManual=true;resizeStudio()});b.className='fde-layout-tab';b.dataset.layout=ids.join(',');presets.append(b)}
    for(const [id,label] of [['assistant','助手'],['flow','流程'],['result','结果']]){const b=button(label,()=>{mobilePart=id;layoutManual=true;resizeStudio()});b.className='fde-layout-tab';b.dataset.mobile=id;tabs.append(b)}
    for(const [i,id] of ['assistant','flow','result'].entries()){
      const panel=workspace.children[i],column=node('div','','fde-column');column.dataset.column=id
      const label={assistant:'准备AI',flow:'测试流程',result:'实际结果'}[id]
      const toggleColumn=()=>{if(layoutOpen.includes(id)){if(layoutOpen.length===1)return;layoutOpen=layoutOpen.filter(x=>x!==id)}else layoutOpen=['assistant','flow','result'].filter(x=>layoutOpen.includes(x)||x===id);layoutManual=true;resizeStudio();(layoutOpen.includes(id)?collapse:rail).focus({preventScroll:true})}
      const rail=button('',toggleColumn);rail.append(node('span',label),node('span','＋'));rail.className='fde-column-rail';rail.setAttribute('aria-label','展开'+label)
      const collapse=button('收起',toggleColumn);collapse.setAttribute('aria-label','收起'+label);collapse.className='fde-column-collapse';panel.classList.add('fde-column-content');let header=panel.querySelector(':scope > .fde-row > h3')?.parentElement;if(!header){const title=panel.querySelector(':scope > h3');header=node('div','','fde-column-heading');if(title){title.before(header);header.append(title)}else panel.prepend(header)}header.classList.add('fde-column-heading');header.append(collapse);panel.before(column);column.append(rail,panel)
    }
    const fold=button(allContentOpen?'收起次要内容':'展开全部内容',()=>{const open=!allContentOpen;allContentOpen=open;for(const detail of workspace.querySelectorAll('details'))if(open||!detail.classList.contains('fde-flow-step'))detail.open=open;fold.textContent=open?'收起次要内容':'展开全部内容';preserveFolds()});fold.className='fde-layout-fold';tools.append(fold)
    resizeStudio()
  }
  function historyPicker(parent,c,current) {
    const runs=caseRuns(c),picker=node('select');picker.setAttribute('aria-label','历史运行');picker.append(new Option('选择历史运行',''))
    for(const run of runs)picker.append(new Option(`${date(run.started_at)} · 修订${run.case_snapshot?.revision??'未知'} · ${labels[run.state]||run.state} · ${qualityLabel(run)}`,run.id))
    picker.value=current?.id||runs[0]?.id||'';picker.onchange=()=>{if(!picker.value)return;act(async()=>{const run=await invoke({action:'run_get',id:picker.value});resultTab='result';if(editor){editorRun=run;render()}else{selectedRun=run;render()}})};const row=node('div','','fde-history-picker');row.append(picker);const index=runs.findIndex(r=>r.id===picker.value),previous=runs[index+1];const prior=button('上一次结果',()=>act(async()=>{const run=await invoke({action:'run_get',id:previous.id});resultTab='result';if(editor){editorRun=run;render()}else{selectedRun=run;render()}}));prior.disabled=busy||!previous;if(!previous)prior.dataset.permanentDisabled='1';row.append(prior);parent.append(row)
  }
  let editorRun=null, resultTab='result', editorEditing=true
  function renderResultPanel(parent,c) {
    parent.append(node('h3',c.dialogue_target==='fde-resource-folder-count'?'检查结果':'被测对话与结果'));historyPicker(parent,c,editorRun)
    appendResultTabs(parent,c)
    const run=editorRun&&(editorRun.case_id||editorRun.case_snapshot?.id)===c.id?editorRun:caseRuns(c)[0]
    if(!run){parent.append(node('p','尚未运行。保存并确认标准后执行；准备AI回复不会作为被测结果。','fde-help'));const rubric=node('details');rubric.append(node('summary','默认品质量表与评分锚点'));for(const d of state.rubric_defaults||[])rubric.append(node('h3',`${d.name} · 权重${d.weight}%`),node('pre',typeof d.anchors==='string'?d.anchors:JSON.stringify(d.anchors||{},null,2),'fde-evidence'));parent.append(rubric);return}
    appendRunSummary(parent,run)
    if(resultTab==='result')for(const [index,event] of Array.from({length:Math.max(run.events?.length||0,run.case_snapshot?.steps?.length||0)},(_,i)=>run.events?.[i]||{}).entries()){parent.append(node('h3',`步骤 ${event.step||index+1} · 用户输入（冻结）`),node('pre',event.input??run.case_snapshot?.steps?.[index]?.message??'输入未记录','fde-evidence fde-frozen-input'),node('h3',`步骤 ${event.step||index+1} · 实际回复`),node('pre',event.answer||'尚无回复','fde-evidence'));if(event.error)parent.append(node('p',typeof event.error==='string'?event.error:JSON.stringify(event.error),'fde-help'))}
    if(resultTab==='checks'){appendQuality(parent,run);for(const item of run.assessment?.items||[])parent.append(node('p',`${{satisfied:'满足',violated:'有问题',unknown:'待判断'}[item.verdict]||'待判断'} · ${item.criterion}`,'fde-help'),node('blockquote',item.evidence||item.reason||'证据不足'));parent.append(node('p',`执行用量：${run.usage?.total_tokens??'未知'} tok · 评审用量：${run.assessment?.usage?.total_tokens??'未知'} tok`,'fde-meta'))}
    if(resultTab==='history')for(const r of caseRuns(c))actions(parent,button(`${date(r.started_at)} · 修订${r.case_snapshot?.revision??'未知'} · ${labels[r.state]||r.state} · ${qualityLabel(r)}`,()=>act(async()=>{editorRun=await invoke({action:'run_get',id:r.id});resultTab='result';render()})))
    actions(parent,button('刷新结果',()=>act(async()=>{editorRun=await invoke({action:'run_get',id:run.id});await load();render()})),button('完整证据与人工调试',()=>act(async()=>{if(editorChanged(editor,editorBaseline)&&(!options.confirmDiscard||!await options.confirmDiscard()))return;selectedRun=await invoke({action:'run_get',id:run.id});editor=null;editorBaseline=null;tab='执行记录';resultTab='checks';mobilePart='result';render()})))
  }
  function appendResultTabs(parent,c) {
    const tabs=node('div','','fde-result-tabs')
    const local=c.dialogue_target==='fde-resource-folder-count'
    for(const [id,label] of [['result',local?'实际结果':'实际回答'],['checks',local?'检查证据':'检查与评分'],['history',`历史 ${caseRuns(c).length}`]]){const b=button(label,()=>{resultTab=id;render()});b.className='fde-result-tab';b.setAttribute('aria-pressed',String(resultTab===id));tabs.append(b)}parent.append(tabs)
  }
  function runFromLocation() {
    try {
      const location = window.top.location
      if (location.origin !== window.location.origin || location.pathname !== '/workspace/fde-testing') return null
      return /^\?run=([a-f0-9]{32})$/.exec(location.search)?.[1] || null
    } catch { return null }
  }
  function reportRunLink(run) {
    if (!['failed','blocked','interrupted','timeout','timed_out'].includes(run.state) && run.acceptance !== 'rejected') return null
    if (typeof run.id !== 'string' || !/^[a-f0-9]{32}$/.test(run.id)) return null
    const link = node('a', '到 Bug 台登记', 'btn')
    link.href = '/workspace/diagnostics?from_test=' + run.id
    link.target = '_top'
    return link
  }
  async function openRun(id) {
    selectedRun = await invoke({action:'run_get',id})
    tab = '执行记录'
    resultTab = 'result'
    mobilePart = 'result'
    render()
  }
  function appendRunSummary(parent,run) {
    const summary=node('section','','fde-result-summary')
    summary.append(badge(run.state),document.createTextNode(' '),badge(acceptance(run)),node('p',`品质：${qualityLabel(run)}`,'fde-quality'),node('p',metrics(run),'fde-meta'),node('p',`冻结修订 ${run.case_snapshot?.revision??'未知'} · ${date(run.started_at)}`,'fde-meta'))
    if(run.reason)summary.append(node('p',run.reason,'fde-run-note'))
    const report = reportRunLink(run)
    if (report) actions(summary, report)
    const details=node('details');details.append(node('summary','运行信息'),node('p',`运行编号：${run.id} · 结束：${date(run.finished_at)}`,'fde-meta'));summary.append(details);parent.append(summary)
  }
  function appendQuality(parent,run) {
    const quality=run.assessment?.quality
    parent.append(node('h3','内容品质'),node('p',qualityLabel(run),'fde-quality'))
    if(!quality)return
    parent.append(node('p',`覆盖 ${quality.coverage??0}% · ${quality.version||'量表版本未记录'} · ${quality.reason||''}`,'fde-meta'))
    for(const d of quality.dimensions||[]){parent.append(node('p',`${d.name} · 权重${d.weight}% · 等级${d.grade??'未知'}/5`,'fde-help'),node('p',d.reason||'缺少说明','fde-help'));const evidence=node('details','','fde-quality-evidence');evidence.append(node('summary','查看评分依据'),node('pre',typeof d.evidence==='string'?d.evidence:JSON.stringify(d.evidence||d.evidence_refs||[],null,2),'fde-evidence'));parent.append(evidence)}
  }
  function renderRuns() {
    actions(body, button('刷新记录', () => act(async () => { await load(); render() })))
    body.append(node('p', '执行完成与验收通过分别记录；自动检查通过不代表 UAT 已被接受。', 'fde-help'))
    const counts = { '失败': 0, '自动检查通过': 0, '待人工': 0, '已接受': 0, '已拒绝': 0, '未完成': 0 }
    for (const run of state.runs) {
      if (['failed', 'blocked', 'timeout', 'timed_out', 'interrupted'].includes(run.state)) counts['失败']++
      else if (run.state !== 'completed') counts['未完成']++
      else if (run.acceptance === 'automatic_pass') counts['自动检查通过']++
      else if (run.acceptance === 'accepted') counts['已接受']++
      else if (run.acceptance === 'rejected') counts['已拒绝']++
      else counts['待人工']++
    }
    body.append(node('p', Object.entries(counts).map(([name, count]) => `${name} ${count}`).join(' · '), 'fde-meta'))
    const list = node('div', '', 'fde-list'); body.append(list)
    if (!state.runs.length) list.append(node('div', '暂无执行记录。从案例列表确认一个案例后开始运行。', 'fde-empty'))
    for (const run of state.runs) {
      const card = node('article', '', 'fde-card'); card.append(node('h3', run.case_title || run.case_snapshot?.title || '测试运行'), badge(run.state), document.createTextNode(' '), badge(acceptance(run)), node('p', `开始：${date(run.started_at)} · 运行 ${run.id}`, 'fde-meta'))
      actions(card, button('查看结果', () => act(async () => { selectedRun = await invoke({ action: 'run_get', id: run.id }); render() }))); list.append(card)
    }
  }
  function renderRun() {
    const run = selectedRun
    subject=run.case_snapshot?.subject||'regression'
    workspaceToolbar(run.case_title||run.case_snapshot?.title||'执行结果',labels[run.state]||run.state,()=>{selectedRun=null;tab='案例';render()})
    const workspace=node('div','','fde-workspace'),left=node('section','','fde-card fde-assistant'),flowPanel=node('section','','fde-card fde-form'),resultPanel=node('section','','fde-card fde-result');workspace.append(left,flowPanel,resultPanel);root.querySelector('.fde-body').append(workspace)
    const c=run.case_snapshot||{id:run.case_id},answers=node('div'),body=node('div'),history=node('div');const local=run.evaluation_protocol==='local-peer-read-v1';resultPanel.append(node('h3',local?'检查结果':'被测对话与结果'));historyPicker(resultPanel,c,run);appendResultTabs(resultPanel,c);appendRunSummary(resultPanel,run)
    answers.hidden=resultTab!=='result';body.hidden=resultTab!=='checks';history.hidden=resultTab!=='history';resultPanel.append(answers,body,history)
    for(const r of caseRuns(c))actions(history,button(`${date(r.started_at)} · 修订${r.case_snapshot?.revision??'未知'} · ${labels[r.state]||r.state} · ${qualityLabel(r)}`,()=>act(async()=>{selectedRun=await invoke({action:'run_get',id:r.id});resultTab='result';render()})))
    left.append(node('h3','准备AI'),node('p','右侧为本次真实执行记录，准备助手不参与被测结果。','fde-help'))
    left.append(node('p','历史冻结材料与标准只读。准备助手在当前案例调试中使用。','fde-help'))
    const originalCase=state.cases.find(c=>c.id===(run.case_id||run.case_snapshot?.id));if(originalCase)actions(left,button('调试当前案例',()=>openCase(originalCase)))
    if(!run.events?.length)answers.append(node('p','尚无实际回复，请按当前执行状态判断；不能据此视为通过。','fde-help'))
    for(const [index,e] of (run.events||[]).entries()){chatMessage(answers,local?'检查步骤':'测试用户输入',e.input??run.case_snapshot?.steps?.[index]?.message??'输入未记录','user');chatMessage(answers,local?'开发资源返回':'被测对话返回',e.answer||'尚无结果')}
    const flowhead=node('div','','fde-row');flowhead.append(node('h3','测试流程'),node('span',{'regression':'回归测试','dialogue':'对话测试','permission':'权限测试'}[subject],'fde-badge'));flowPanel.append(flowhead)
    for(const [label,value] of [['背景',run.case_snapshot?.story||run.case_snapshot?.goal],['要求',run.case_snapshot?.goal],['预期',run.case_snapshot?.expected||'旧版未记录']])flowPanel.append(node('h3',label),node('pre',value||'未记录','fde-evidence'))
    const title=field(flowPanel,'测试名称',run.case_title||run.case_snapshot?.title||'执行结果',()=>{});title.readOnly=true
    runFlow(flowPanel,run)
    const standards=node('details','','fde-standards');standards.append(node('summary','检查标准'));flowPanel.append(standards)
    const expected=[...(run.case_snapshot?.criteria||[]),...(run.case_snapshot?.steps||[]).flatMap((s,i)=>(s.checks||[]).map(c=>`步骤${i+1} · ${c.kind==='not_contains'?'不应包含':'应包含'} ${c.text}`))].join('\n')
    const criteria=field(standards,subject==='dialogue'?'必须做到／禁止发生（不要求唯一答案）':'什么结果才算正确？',expected||'未记录内容标准',()=>{},true);criteria.readOnly=true
    standards.append(node('p',`本次运行使用案例修订 ${run.case_snapshot?.revision||'未知'}，不随后续编辑改变。`,'fde-help'))
    const controls=node('div','','fde-run-controls'),tools=node('div','','fde-foot');resultPanel.append(controls,tools)
    actions(tools, button('刷新结果', () => refreshRun()), button('导出证据', () => download(`fde-run-${run.id}.json`, run)))
    const header = node('div', '', 'fde-card'); header.append(node('h3','检查与验收'))
    header.append(node('p', `案例修订 ${run.case_snapshot?.revision || '未知'} · 开始 ${date(run.started_at)} · 结束 ${date(run.finished_at)}`, 'fde-meta'))
    const usage = run.usage
    header.append(node('p',`执行用量：${usage?.total_tokens!=null?usage.total_tokens+' tok':typeof usage==='number'?usage+' tok':'未知'}`,'fde-meta'))
    if (usage?.complete === false || usage && Object.hasOwn(usage, 'total_tokens') && usage.total_tokens == null) header.append(node('p', '部分步骤用量未知，总用量暂不完整。', 'fde-help'))
    if (usage?.settled === false) header.append(node('p', '部分用量尚未结算，当前统计不是最终用量。', 'fde-help'))
    if (run.review?.reason) header.append(node('p', `验收意见：${run.review.reason}`, 'fde-help'))
    if (run.reason) header.append(node('p', run.reason, 'fde-help'))
    appendQuality(header,run);body.append(header)
    if (run.preference_snapshot?.length) {
      const preferences = node('div', '', 'fde-card')
      preferences.append(node('h3', '本次启用的检查偏好'), node('p', '以下为运行开始时保存的个人检查项，请结合证据逐项判断，再填写验收理由。开关后续变化不会改写本次记录。', 'fde-help'))
      const list = node('ul')
      for (const preference of run.preference_snapshot) list.append(node('li', preference.text))
      preferences.append(list); body.append(preferences)
    }
    if(run.assessment?.items?.length){const assessment=node('div','','fde-card');assessment.append(node('h3','逐项内容评审'))
      for(const item of run.assessment.items)assessment.append(node('p',`${{satisfied:'满足',violated:'有问题',unknown:'待判断'}[item.verdict]||'待判断'} · ${item.criterion}`,'fde-help'),node('blockquote',item.evidence||item.reason||'证据不足'))
      assessment.append(node('p',`评审用量：${run.assessment.usage?.total_tokens??'未知'} tok`,'fde-meta'));body.append(assessment)
    }
    actions(body,button('查看集中问题',()=>{selectedRun=null;tab='待处理问题';render()}))
    const detail=node('details');detail.append(node('summary','展开步骤证据'));const timeline=node('div','','fde-list');detail.append(timeline);body.append(detail)

    if (!run.events?.length) timeline.append(node('p', '还没有步骤证据；不能据此判定通过。', 'fde-help'))
    for (const [index, event] of (run.events || []).entries()) {
      const card = node('article', '', 'fde-card'); card.append(node('h3', `步骤 ${event.step ?? index + 1}`), node('p', `耗时：${event.elapsed == null ? '未知' : event.elapsed + ' 秒'}`, 'fde-meta'), node('strong', '发送内容'), node('pre', event.input || '', 'fde-evidence'), node('strong', '实际回答'), node('pre', event.answer_parts ? event.answer_parts.groups.flat().join('') : event.answer || '尚无回答', 'fde-evidence'))
      if (event.error) card.append(node('p', typeof event.error === 'string' ? event.error : event.error.message || '步骤执行失败', 'fde-help'))
      for (const check of event.checks || []) card.append(node('p', `${check.passed === true ? '通过' : check.passed === false ? '未通过' : '未判定'} · ${check.kind === 'not_contains' ? '不应包含' : '应包含'}「${check.text || check.expected || ''}」${check.reason ? ' · ' + check.reason : ''}`, 'fde-help'))
      if (event.answer_truncated) card.append(node('p', `回答证据已截断，原始长度 ${event.answer_length} 字符；检查覆盖全文。`, 'fde-help'))
      for (const artifact of event.artifacts || []) {
        const name = artifact.name || artifact.filename || artifact.id || '未命名'
        const row = node('div', '', 'fde-actions'); row.append(node('span', `产物：${name}`, 'fde-help'))
        const id = artifact.file_id || artifact.id
        if (id && options.client.downloadFile) row.append(button('下载产物', () => act(async () => {
          const blob = await options.client.downloadFile(id)
          const url = URL.createObjectURL(blob), link = document.createElement('a')
          link.href = url; link.download = name; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
        })))
        else row.append(node('span', '当前环境不支持下载，请核对文件是否仍可用。', 'fde-help'))
        card.append(row)
      }
      timeline.append(card)
    }
    const original = state.cases.find(c => c.id === (run.case_id || run.case_snapshot?.id))
    if (original) actions(controls, button('重跑当前案例', () => start(original)))
    if (['running', 'queued'].includes(run.state)) actions(controls, button('暂停执行', () => act(async () => { await invoke({ action: 'run_pause', id: run.id }); selectedRun = await invoke({ action: 'run_get', id: run.id }); render() }, '暂停请求已记录，当前步骤结束后可补充输入')))
    if (['running', 'queued', 'waiting'].includes(run.state)) actions(controls, button('取消本次执行', () => act(async () => { await invoke({ action: 'run_cancel', id: run.id }); selectedRun = await invoke({ action: 'run_get', id: run.id }); await load(); render() }, '已发送取消请求，请以执行状态为准')))
    if (run.state === 'waiting') {
      field(controls, '补充输入', resumeDrafts.get(run.id) || '', v => resumeDrafts.set(run.id, v), true, true)
      actions(controls, button('补充并继续', () => act(async () => {
        const message = resumeDrafts.get(run.id)?.trim(); if (!message) throw Error('请填写补充输入')
        await invoke({ action: 'run_resume', id: run.id, message }); selectedRun = await invoke({ action: 'run_get', id: run.id }); resumeDrafts.delete(run.id); render()
      })))
    }
    if (run.state === 'completed' && ['pending', 'automatic_pass'].includes(run.acceptance)) {
      field(controls, '验收理由', reviewDrafts.get(run.id) || '', v => reviewDrafts.set(run.id, v), true, true)
      const review = verdict => act(async () => {
        const reason = reviewDrafts.get(run.id)?.trim(); if (!reason) throw Error('请填写验收理由，说明检查了什么')
        await invoke({ action: 'review', id: run.id, verdict, reason }); selectedRun = await invoke({ action: 'run_get', id: run.id }); reviewDrafts.delete(run.id); await load(); render()
      }, '人工验收意见已保存')
      actions(controls, button('接受结果', () => review('accepted'), true), button('拒绝结果', () => review('rejected')))
    }
    const currentIndex = state.runs.findIndex(r => r.id === run.id)
    const comparison = currentIndex < 0 ? null : state.runs.slice(currentIndex + 1).find(r => (r.case_id || r.case_snapshot?.id) === (run.case_id || run.case_snapshot?.id))
    if (comparison) {
      const box = node('details'); box.append(node('summary', '与上一次记录对比'), node('p', `上次：修订 ${comparison.case_snapshot?.revision || '未知'} · ${labels[comparison.state] || comparison.state} · ${labels[comparison.acceptance] || comparison.acceptance}；本次：修订 ${run.case_snapshot?.revision || '未知'} · ${labels[run.state] || run.state} · ${labels[run.acceptance] || run.acceptance}`, 'fde-help')); body.append(box)
    }
    partition(workspace)
  }
  function refreshRun() { return act(async () => { selectedRun = await invoke({ action: 'run_get', id: selectedRun.id }); await load(); render() }) }
  function renderIssues() {
    if(!Array.isArray(state.issues)){body.append(node('p','测试台页面已更新，但后台执行器尚未加载本批源码。历史失败仍保留在执行记录，不能据此显示全部通过。','fde-help'));actions(body,button('查看执行记录',()=>{tab='执行记录';render()}));return}
    actions(body,button('刷新',()=>act(async()=>{await load();render()})))
    body.append(node('p','问题集中展示；修复后原例复测。改变材料或标准不会自动清掉旧问题。','fde-help'))
    const resolved=node('details');resolved.dataset.uiKey='resolved-issues';resolved.append(node('summary',`已解决 · ${(state.issues||[]).filter(i=>i.state==='resolved').length}项`))
    const list=node('div','','fde-list');body.append(list,resolved)
    if(!(state.issues||[]).some(i=>i.state!=='resolved'))list.append(node('p','暂无待处理问题。未执行或尚未判定不代表已经通过。','fde-help'))
    const groups=new Map()
    for(const issue of state.issues||[]){const key=(issue.case_id||issue.case_title)+'/'+(issue.state==='resolved'?'resolved':'open');if(!groups.has(key)){const group=node('article','','fde-card fde-issue-group');group.append(node('h3',issue.case_title));const details=node('details');details.dataset.uiKey='issue-group:'+key;details.append(node('summary','展开案例检查明细'));group.append(details);groups.set(key,details);(issue.state==='resolved'?resolved:list).append(group)}}
    for(const issue of state.issues||[]){const card=node('article','','fde-card');const head=node('div','','fde-row');head.append(node('h3',issue.case_title),node('span',issue.category==='judgement'?'待判断':'待处理','fde-badge'));card.append(head,node('p',issue.reason,'fde-help'),node('p',`${{business:'业务结果',environment:'环境阻塞',budget:'执行预算',execution:'执行失败',quality:'内容问题',judgement:'内容未知'}[issue.category]||'待判断'} · 出现${issue.occurrences}次`,'fde-meta'))
      const detail=node('details');detail.dataset.uiKey='issue-evidence:'+issue.id;detail.append(node('summary','查看差异与复现说明'));card.append(detail)
      let issueEvidenceLoaded=false
      detail.ontoggle=async()=>{
        if(!detail.open||issueEvidenceLoaded)return
        issueEvidenceLoaded=true
        try{
          const run=await invoke({action:'run_get',id:issue.latest_run_id});if(!alive||!detail.isConnected)return
          const evidence=node('div','','fde-grid')
          const expected=[...(run.case_snapshot?.criteria||[]),...(run.case_snapshot?.steps||[]).flatMap(s=>(s.checks||[]).map(c=>`${c.kind==='not_contains'?'不应包含':'应包含'} ${c.text}`))].join('\n')||run.case_snapshot?.goal||'未记录'
          const actual=(run.assessment?.items||[]).filter(i=>i.verdict!=='satisfied').map(i=>i.evidence||i.reason).join('\n')||run.reason||(run.events||[]).map(e=>e.error?.message||e.error||e.answer).filter(Boolean).join('\n')||'尚无完成证据'
          for(const [name,value] of [['要求',expected],['实际',actual]]){const box=node('div','','fde-diff');box.append(node('strong',name),node('pre',value,'fde-evidence'));evidence.append(box)}
          detail.insertBefore(evidence,detail.children[1]||null)
        }catch(error){issueEvidenceLoaded=false;if(alive&&detail.isConnected)detail.append(node('p',error.message||'证据读取失败，请重试','fde-help'))}
      }
      actions(detail,button('打开原测试',()=>act(()=>openRun(issue.latest_run_id))),button('复制复现说明',()=>act(async()=>{const run=await invoke({action:'run_get',id:issue.latest_run_id});const summary=JSON.stringify({issue,run},null,2);try{await navigator.clipboard.writeText(summary);showNotice('复现说明已复制')}catch{const evidence=node('pre',summary,'fde-evidence');card.append(evidence);showNotice('浏览器不允许复制，请选中说明复制')}})))
      ;groups.get((issue.case_id||issue.case_title)+'/'+(issue.state==='resolved'?'resolved':'open')).append(card)
    }
  }
  function renderPreferences() {
    actions(body,button('返回案例列表',()=>{tab='案例';render()}))

    body.append(node('p', '仅保存自己的检查习惯，不写入聊天记忆，也不能覆盖案例的必需条件。列表开关即时保存，失败恢复原状态。', 'fde-help'))
    field(body, '新增检查偏好', prefText, v => prefText = v, true, true)
    actions(body, button('保存偏好', () => act(async () => {
      if (!prefText.trim()) throw Error('请填写检查偏好')
      await invoke({ action: 'preference_save', text: prefText.trim(), enabled: true }); await load(); prefText = ''; render()
    }, '检查偏好已保存'), true))
    const list = node('div', '', 'fde-list'); body.append(list)
    if (!state.preferences.length) list.append(node('p', '暂无检查偏好。例如：先复核数字与依据，再检查格式。', 'fde-help'))
    for (const pref of state.preferences) {
      const card = node('div', '', 'fde-card')
      const input = toggle(card, pref.text, pref.enabled, enabled => {
        input.checked = !!pref.enabled
        act(async () => { await invoke({ action: 'preference_save', id: pref.id, text: pref.text, enabled }); await load(); render() }, '检查偏好已更新')
      }); list.append(card)
    }
  }
  render()
  act(async () => {
    await load()
    render()
    const linkedRun = runFromLocation()
    if (linkedRun) await openRun(linkedRun)
  })
  const timer = setInterval(async () => {
    if (!alive || busy || !['案例','执行记录'].includes(tab) || chatBusy || document.hidden || root.contains(document.activeElement) && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return
    const active = selectedRun ? ['running', 'queued'].includes(selectedRun.state) : state.runs.some(run => ['running', 'queued'].includes(run.state))
    if (!active) return
    await act(async () => { if (selectedRun&&['running','queued'].includes(selectedRun.state)) selectedRun = await invoke({ action: 'run_get', id: selectedRun.id });if(editorRun&&['running','queued'].includes(editorRun.state))editorRun=await invoke({action:'run_get',id:editorRun.id}); await load(); render() })
  }, 2500)
  return { destroy() { alive = false; uploadCancelled=true;if(activeUpload)options.client.invoke({action:'upload_cancel',upload_id:activeUpload}).catch(()=>{});controller.abort(); studioObserver.disconnect(); clearInterval(timer); options.onDirtyChange?.(false); root.remove() } }
}
