/** Shared transient message lifecycle; consumers retain their established appearance. */
export const NOTICE_MESSAGES=Object.freeze({'notice.close':'关闭提示'});
export function createTransientNotice(target, { className = '', errorClassName = className, closeClassName = '', successMs = 4000, errorMs = 6000, localization, resolveText } = {}) {
  let timer, destroyed = false, current;
  const clear = () => { clearTimeout(timer); timer = undefined; current=undefined;target.replaceChildren(); };
  const render = () => {
    if(destroyed||!current)return;
    const {message,close,value}=current;
    message.textContent=String(resolveText?resolveText(value):typeof value==='function'?value():value);
    let label=NOTICE_MESSAGES['notice.close'];
    try{const text=localization?.t?.('platform.common','notice.close',{},label);if(typeof text==='string')label=text;}catch{/* teardown keeps the local label */}
    close.setAttribute('aria-label',label);
  };
  const show = (text, failed = false) => {
    if (destroyed) return;
    clear();
    target.className = failed ? errorClassName : className;
    target.setAttribute('role', failed ? 'alert' : 'status');
    if (!text) return;
    const message = document.createElement('span'), close = document.createElement('button');
    message.dir='auto';
    current={message,close,value:text};
    close.type = 'button'; close.textContent = '×'; close.className = closeClassName;
    render();close.onclick = () => show('');
    target.append(message, close);
    timer = setTimeout(() => show(''), failed ? errorMs : successMs);
  };
  const unsubscribe=localization?.subscribeLocale?.(render);
  return { show, destroy() { if(destroyed)return;destroyed = true;unsubscribe?.();clear(); } };
}
