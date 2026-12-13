import {api, busy, date, esc, tag} from './client.js';

export async function renderTrial(root, identifier, active = () => true) {
  if (!identifier) {
    const rows = await api('installations');
    if (!active()) return;
    root.innerHTML = `<div class="pagehead"><div><h1>我的试用</h1><p class="muted">此处保留我从市场安装的确切版本。</p></div><a class="button" href="/" data-route>浏览市场</a></div>
      <section class="workspace-list">${rows.map(row => `<article class="workspace-row"><div><h3>${esc(row.name)}</h3>
        <p>${tag('v' + row.version)} ${tag(row.state === 'ready' ? '已安装' : '已撤回')}</p>
        <small>${date(row.installed_at)}</small></div><a class="button" href="/trial/${row.id}" data-route>打开试用</a></article>`).join('') || '<div class="empty">从已发布的插件详情安装到验证环境后，试用记录会出现在这里。</div>'}</section>`;
    return;
  }
  const item = await api('installations/' + encodeURIComponent(identifier));
  if (!active()) return;
  root.innerHTML = `<a class="back" href="/trial" data-route>‹ 返回我的试用</a>
    <div class="pagehead"><div><h1>${esc(item.name)}</h1><p>${tag('v' + item.version)} ${tag('独立验证环境')}</p></div>
      <a class="button" href="/items/${encodeURIComponent(item.item_id)}?version=${item.version_id}" data-route>市场版本详情</a></div>
    <section class="detail-section"><h2>已安装工件</h2><dl class="metadata">
      <dt>版本状态</dt><dd>${item.state === 'ready' ? '已安装' : '该版本已撤回，试用已停止'}</dd>
      <dt>SHA256</dt><dd class="hash">${esc(item.sha256)}</dd>
      <dt>运行环境</dt><dd>${esc(item.environment.sdk)} · ${esc(item.environment.runner)}</dd>
    </dl></section>
    ${item.state === 'ready' ? '<form id="trialForm" class="detail-section"><h2>执行公开方法</h2><label class="form-field">试用输入（JSON）<textarea name="input" rows="7" spellcheck="false"></textarea></label><div class="inline"><button class="primary">运行试用</button><p class="muted">使用模拟输入。环境不连接客户主站或外部服务。</p></div><div id="trialResult" aria-live="polite"></div></form>' : ''}`;
  const form = root.querySelector('#trialForm');
  if (!form) return;
  form.elements.input.value = JSON.stringify(item.example_input, null, 2);
  form.addEventListener('submit', event => {
    event.preventDefault();
    busy(event.submitter, async () => {
      let input;
      try { input = JSON.parse(form.elements.input.value); }
      catch { throw new Error('试用输入须是有效的 JSON 对象。'); }
      const proof = await api('installations/' + item.id + '/invoke', 'POST', {input});
      form.querySelector('#trialResult').innerHTML = `<h3>试用回执</h3><p>${esc(proof.message)}</p>
        <pre>${esc(JSON.stringify(proof.response ?? {status: proof.status}, null, 2))}</pre>`;
    });
  });
}
