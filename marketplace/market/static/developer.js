import {api, esc, notify} from './client.js';

function downloadCard(title, description, action, artifact) {
  return `<article class="developer-download">
    <div><h2>${title}</h2><p>${description}</p></div>
    ${artifact.available
      ? `<a class="button" href="/api/v1/developer/${encodeURIComponent(artifact.name)}" download>${action}</a>`
      : '<span class="muted" role="status">暂不可下载</span>'}
  </article>`;
}

function commandBlock(title, command) {
  return `<div class="developer-command">
    <div><span>${title}</span><button type="button" data-copy hidden>复制命令</button></div>
    <pre><code>${esc(command)}</code></pre>
  </div>`;
}

export async function renderDeveloper(root, user, active = () => true) {
  if (!user.publisher && !user.reviewer) throw new Error('当前账号没有开发者接入权限。');
  const workspace = user.reviewer ? '/operations' : '/workspace';
  const guide = await api('developer');
  if (!active()) return;
  const {sdk, example} = guide.artifacts;
  root.innerHTML = `
    <div class="developer-page">
      <div class="developer-intro">
        <div>
          <h1>开发者接入</h1>
          <p>下载开发工具和示例，在本地自测后打包送审。</p>
        </div>
        <a href="${workspace}" class="developer-back" data-route>返回工作台</a>
      </div>

      <section class="developer-downloads" aria-label="下载开发资料">
        ${downloadCard('插件开发工具包', `版本 ${esc(guide.sdk_version)} · Python ${esc(guide.python_requires)}`, '下载工具包', sdk)}
        ${downloadCard('文档统计示例', '包含可运行源码、自测脚本和参考用例。', '下载示例源码', example)}
      </section>

      <div class="developer-workflow">
        <section aria-labelledby="developer-local">
          <h2 id="developer-local">本地自测</h2>
          <p>把两个下载文件放在同一空目录，运行示例。修改插件标识、计数逻辑和预期结果，再跑一次。</p>
          ${commandBlock('在下载目录执行', guide.local_commands)}
          <details class="developer-detail">
            <summary>查看示例参考用例</summary>
            <pre><code>${esc(JSON.stringify(guide.case, null, 2))}</code></pre>
          </details>
        </section>
        <section aria-labelledby="developer-publish">
          <h2 id="developer-publish">打包发布</h2>
          <p>从验证过的源码版本摘取插件。上传源码包并填写参考用例，检查通过后提交审核。</p>
          ${commandBlock('在示例目录执行', guide.package_command)}
          ${user.publisher ? '<a class="button primary" href="/publish?kind=plugin" data-route>新建插件发布</a>' : ''}
        </section>
      </div>

      <div class="developer-reference">
        <details class="developer-detail">
          <summary>插件声明与验包要求</summary>
          <dl>
            <dt>公开入口</dt>
            <dd>插件 API 代次 ${esc(guide.api_version)}。<code>hosting.entrypoint</code> 使用 <code>module:factory</code>，工厂接收 <code>HostContext</code>，从包内相对路径 <code>hosting.python_path</code> 加载。</dd>
            <dt>调用与用例</dt>
            <dd>支持 <code>query(payload)</code>、<code>invoke(payload)</code> 及带 <code>principal</code> 的形式。参考方法须与 <code>hosting.interface.mode</code> 一致。<code>reference_case</code> 包含说明、方法、参数形式、JSON 输入及预期。配置型插件选择 <code>config_only</code>，以隔离 AAP 回执验证配置读回、实际生效、停用回退及恢复。</dd>
            <dt>版本、依赖与权限</dt>
            <dd>保持 <code>plugin_type</code> 稳定，市场、<code>plugin.json</code> 和 <code>pyproject.toml</code> 的版本一致。填写 Python 兼容范围、依赖、配置和最小 <code>required_permissions</code>。发布包根目录提供清单、源码及来源许可，限 20 MiB 压缩、60 MiB 解压、1200 个成员和 10 MiB 单文件。</dd>
            <dt>隔离检查与试用</dt>
            <dd>市场参考环境使用 Python ${esc(guide.reference_python)} 和隔离进程。使用合成数据，由宿主提供身份。缺少宿主服务、依赖或支持环境时，结果显示未能完成。发布后按确切版本下载，并在获准的独立环境试用。主站适用范围以该版本的验证记录为准。</dd>
          </dl>
        </details>
        <details class="developer-detail">
          <summary>下载校验与许可</summary>
          <p>用 <code>shasum -a 256 文件名</code> 比对工件 SHA-256。</p>
          <dl>
            ${[sdk, example].map(artifact => `<dt class="hash">${esc(artifact.name)}</dt><dd class="hash"><code>${esc(artifact.sha256)}</code></dd>`).join('')}
          </dl>
          <p>示例采用 AGPL-3.0-or-later。插件开发工具包采用 MIT，下载包内附版权及许可。</p>
        </details>
      </div>
    </div>`;

  if (!navigator.clipboard) return;
  root.querySelectorAll('[data-copy]').forEach(button => {
    button.hidden = false;
    button.addEventListener('click', async () => {
      const code = button.closest('.developer-command').querySelector('code').textContent;
      try {
        await navigator.clipboard.writeText(code);
        if (active()) notify('命令已复制');
      } catch {
        if (active()) notify('复制未完成，请选择命令后手动复制。', true);
      }
    });
  });
}
