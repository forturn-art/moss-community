/** Shared transient message lifecycle; consumers retain their established appearance. */
export function createTransientNotice(target, { className = '', errorClassName = className, closeClassName = '', successMs = 4000, errorMs = 6000 } = {}) {
  let timer, destroyed = false;
  const clear = () => { clearTimeout(timer); timer = undefined; target.replaceChildren(); };
  const show = (text, failed = false) => {
    if (destroyed) return;
    clear();
    target.className = failed ? errorClassName : className;
    target.setAttribute('role', failed ? 'alert' : 'status');
    if (!text) return;
    const message = document.createElement('span'), close = document.createElement('button');
    message.textContent = String(text);
    close.type = 'button'; close.textContent = '×'; close.className = closeClassName;
    close.setAttribute('aria-label', '关闭提示'); close.onclick = () => show('');
    target.append(message, close);
    timer = setTimeout(() => show(''), failed ? errorMs : successMs);
  };
  return { show, destroy() { destroyed = true; clear(); } };
}
