import {esc} from './client.js';
export function renderToolOverview(content) {
  return `<section><h2>适用场景</h2><p class="preserve">${esc(content.description)}</p>
    <h3>使用步骤</h3><p class="preserve">${esc(content.steps || '作者未提供')}</p>
    <h3>输出结果</h3><p class="preserve">${esc(content.result || '作者未提供')}</p></section>`;
}
