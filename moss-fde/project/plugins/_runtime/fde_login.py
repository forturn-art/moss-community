"""Login surface for the standalone FDE host; authentication stays in /auth."""
import json
from urllib.parse import urlencode

from fastapi.responses import HTMLResponse, Response
from fde_workbench import BRAND, BRAND_HEAD, TITLES


PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>登录 · Moss FDE</title>
__BRAND_HEAD__<link rel="stylesheet" href="/login.css">
</head>
<body>
<main class="page"><div class="frame">
<section class="brand-panel" aria-label="平台介绍">
<div class="brand">__BRAND__</div>
<div><div class="kicker">开发与运维工作区</div><h2>把任务做到可交付。</h2><p>从任务登记、验证到交付，在同一个地方查进展、看结果。</p></div>
<figure class="illustration" aria-hidden="true">
<svg viewBox="0 0 380 94" fill="none" xmlns="http://www.w3.org/2000/svg">
<path d="M110 45h29m103 0h28" stroke="#8aa9df" stroke-width="1.5" stroke-dasharray="4 5"/><path d="m133 41 5 4-5 4m132-8 5 4-5 4" stroke="#6b8ac0" stroke-width="1.5" stroke-linecap="round"/>
<g fill="white" fill-opacity=".91" stroke="#c3d3ed"><rect x="0.5" y="13.5" width="108" height="65" rx="9"/><rect x="137.5" y="13.5" width="107" height="65" rx="9"/><rect x="271.5" y="13.5" width="108" height="65" rx="9"/></g>
<g fill="#e5edff"><rect x="13" y="31" width="28" height="28" rx="7"/><rect x="150" y="31" width="28" height="28" rx="7"/><rect x="284" y="31" width="28" height="28" rx="7"/></g>
<g fill="none" stroke="#315ab0" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M22 39h10v13H22zM24.5 43h5M24.5 47h5"/><path d="m158 45 4 4 7-8"/><path d="m292 43 6-4 6 4v7l-6 4-6-4zm0 0 6 4 6-4m-6 4v7"/></g>
<g fill="#233e69" font-size="14" font-family="system-ui,sans-serif" font-weight="650"><text x="50" y="50">任务</text><text x="187" y="50">验证</text><text x="321" y="50">交付</text></g>
</svg>
</figure>
</section>
<section class="login" aria-labelledby="title">
<div>
<h1 id="title">登录 Moss FDE</h1>
<p class="sub">__LOGIN_MESSAGE__</p>
<div class="destination" id="destination" hidden><svg width="15" height="15" viewBox="0 0 18 18" fill="none" aria-hidden="true"><path d="M4 9h10m-4-4 4 4-4 4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg><span>登录后返回：<strong id="destination-label"></strong></span></div>
<noscript><p class="notice">请启用 JavaScript 后登录。</p></noscript>
__FEDERATION__
<form id="login" method="post">
<div class="fields">
<div class="field"><label for="username">账号</label><div class="box" id="username-box"><input id="username" name="username" autocomplete="username" autocapitalize="none" spellcheck="false" placeholder="输入账号" required></div></div>
<div class="field"><label for="password">密码</label><div class="box" id="password-box"><input id="password" name="password" type="password" autocomplete="current-password" placeholder="输入密码" required><button class="reveal" id="password-toggle" hidden type="button" aria-label="显示密码" aria-controls="password" aria-pressed="false">显示</button></div></div>
</div>
<div class="options"><label class="remember"><input id="remember" name="keep_login" type="checkbox" checked>保持登录 7 天</label></div>
<div class="field" id="verification" hidden><label for="verification-answer">验证码</label>
<img id="verification-image" width="180" height="52" alt="图形验证码，也可以用下方播放器听取数字">
<audio id="verification-audio" controls preload="none" aria-label="听取验证码数字"></audio>
<div class="box"><input id="verification-answer" inputmode="numeric" autocomplete="off" maxlength="5"></div></div>
<p class="notice" id="error" role="alert" hidden></p>
<p class="notice good" id="feedback" role="status" hidden></p>
<button class="primary" id="submit-login" type="submit">登录</button>
__SIGNUP__
</form>
__HELP__
</div>
</section>
</div></main>
<script type="module" src="/login.js"></script>
</body>
</html>"""

SIGNUP = '<div class="signup"><span>首次使用 FDE？</span><button type="submit" value="register">注册</button></div>'
HELP = '<details class="help" id="help"><summary>无法登录？</summary><p>请确认使用的是 FDE 独立账号。未开通或忘记密码，请联系 FDE 管理员开通或重置。</p><p>若网页登录正常，只有 Codex 或其他开发工具连不上，请在登录后打开「平台接入」检查设备和当前对话。</p></details>'

STYLE = """
.app-login{display:block;width:100%;margin:0 0 15px;padding:11px 15px;border-radius:8px;text-align:center;background:#2353bd;color:#fff;font-weight:680;text-decoration:none}.app-login:hover{background:#184399}.app-login:focus-visible{outline:3px solid #172d5b;outline-offset:3px}.legacy-label{display:block;color:#475a77;font-size:14px;margin:0 0 9px}
:root{color-scheme:light;font:15px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;color:#17253b;--blue:#2454c5;--muted:#536279;--line:#dce4ee}*{box-sizing:border-box}body{margin:0;background:#f2f5fa}button,input,select{font:inherit}button,summary,select{cursor:pointer}:focus-visible{outline:3px solid #628bff;outline-offset:3px}[hidden]{display:none!important}
.page{min-height:100vh;display:grid;place-items:center;padding:44px 35px 35px;background:radial-gradient(ellipse at 14% 55%,#dce9fc 0%,transparent 58%),#f4f6fa}
.frame{width:min(1060px,100%);min-height:574px;display:grid;grid-template-columns:minmax(325px,1fr) minmax(435px,1fr);border:1px solid #dae3f0;border-radius:20px;overflow:hidden;background:white;box-shadow:0 20px 60px #29457112}
.brand-panel{position:relative;isolation:isolate;display:flex;flex-direction:column;justify-content:space-between;gap:43px;padding:46px 44px 40px;background:#edf3ff;overflow:hidden}
.brand-panel:before{content:"";position:absolute;z-index:-2;inset:0;background:radial-gradient(circle at 90% 92%,#d5e4ff,transparent 50%),radial-gradient(circle at 95% 0%,#e0eaff,transparent 46%)}
.brand-panel:after{content:"";position:absolute;z-index:-1;width:370px;height:290px;right:-8px;bottom:-18px;opacity:.54;background:linear-gradient(90deg,#b1c7ec64 1px,transparent 1px),linear-gradient(#b1c7ec64 1px,transparent 1px);background-size:25px 25px;mask-image:radial-gradient(ellipse at 65% 61%,#000 22%,transparent 69%)}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:17px;letter-spacing:.01em}
.kicker{color:#284c87;font-size:12px;letter-spacing:.14em;font-weight:720}.brand-panel h2{font-size:clamp(31px,3.5vw,48px);line-height:1.18;letter-spacing:-.045em;margin:12px 0 15px}.brand-panel p{font-size:15px;color:#475a77;margin:0;max-width:320px;line-height:1.75}
.illustration{position:relative;margin:0;max-width:100%;padding:8px 0 0}.illustration svg{display:block;width:100%;height:auto}
.login{display:grid;align-items:center;padding:41px clamp(32px,5vw,68px)}
h1{font-size:32px;line-height:1.22;margin:0 0 7px;letter-spacing:-.025em}.sub{margin:0 0 21px;color:var(--muted)}
.destination{display:flex;align-items:center;gap:9px;background:#f2f6ff;border:1px solid #e3ebfb;border-radius:8px;padding:8px 11px;margin:0 0 19px;color:#334e7b;font-size:13px}.destination svg{flex:none}
.fields{display:grid;gap:14px}.field label{font-size:14px;font-weight:645;display:block;margin-bottom:6px}.box{display:flex;align-items:center;border:1px solid #cbd5e4;border-radius:8px;background:#fff;min-height:46px}.box:focus-within{border-color:#3f69d2;box-shadow:0 0 0 3px #dce7ff}.box[aria-invalid=true]{border-color:#be524f}.box input{outline:none!important;color:#17253b;padding:10px 12px;width:100%;min-width:0;border:0;border-radius:8px;background:transparent}.box input::placeholder{color:#68768b}.reveal{flex:none;border:0;background:transparent;color:#3b5282;padding:7px 9px;border-radius:6px;margin-right:4px;min-width:48px}.reveal:hover{background:#f0f4fc}
.options{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:16px 0}.remember{display:flex;align-items:center;gap:7px;color:#374862;font-size:13px}.remember input{margin:0;width:15px;height:15px;accent-color:var(--blue)}.primary{display:block;width:100%;min-height:46px;border-radius:8px;border:1px solid #214dba;background:var(--blue);color:#fff;font-weight:680}.primary:hover:not(:disabled){background:#1644ad}.primary:disabled{opacity:.68;cursor:wait}
.notice{margin:0 0 14px;padding:9px 11px;border-radius:8px;border:1px solid #f1cecf;background:#fff2f2;color:#87282c;font-size:13px}.notice.good{color:#0c604b;background:#e8f7f0;border-color:#bde4d3}
#verification{margin-bottom:12px}#verification img,#verification audio{display:block;max-width:100%;margin:0 0 9px}
.help{border-top:1px solid var(--line);margin-top:18px;padding-top:13px;font-size:13px;color:var(--muted)}.help summary{display:inline-block;color:#2656b4;font-weight:620;border-radius:4px}.help summary:before{content:"›";display:inline-block;margin-right:6px}.help[open] summary:before{transform:rotate(90deg)}.help p{margin:8px 0 0}

.signup{margin-top:12px;display:flex;align-items:center;gap:9px;color:var(--muted)}.signup button{color:var(--blue);background:#fff;border:1px solid var(--line);border-radius:6px;padding:3px 10px}.brand .sz-brand{gap:9px}.brand .sz-brand__word{font-size:17px;font-weight:700}
"""

STYLE += """
.cancel-card{width:min(430px,100%);padding:28px;background:#fff;border:1px solid #dae3f0;border-radius:14px}
.cancel-card p{color:#475a77;margin:10px 0 20px}.legacy-login{color:#2454c5}
@media(max-width:800px){
  .page{min-height:100dvh;padding:16px 12px;align-content:start}
  .frame{display:block;min-height:0;width:100%;border-radius:14px}
  .brand-panel{padding:16px 20px;gap:0;border-bottom:1px solid #dae3f0}
  .brand-panel>div:not(.brand),.brand-panel .illustration{display:none}
  .login{padding:23px 20px 22px}
  .login h1{font-size:27px}
}
"""

SCRIPT = """const pages=__PAGES__, titles=__TITLES__, form=document.querySelector('#login');
const error=document.querySelector('#error'), status=document.querySelector('#feedback');
const password=form.elements.password, toggle=document.querySelector('#password-toggle');
const submitters=[...form.querySelectorAll('button[type=submit]')];
const login=document.querySelector('#submit-login');
let busy=false;
let challenge=null, retryUntil=0, retryTimer=0;
const verification=document.querySelector('#verification'), answer=document.querySelector('#verification-answer');
function showChallenge(value){
  challenge=value; verification.hidden=!value; answer.value='';
  for(const [id,key] of [['verification-image','image'],['verification-audio','audio']]){
    const media=document.querySelector('#'+id);
    if(value)media.src=value[key];else media.removeAttribute('src');
  }
  if(value)answer.focus();
}
function tick(){
  const seconds=Math.max(0,Math.ceil((retryUntil-Date.now())/1000));
  login.disabled=busy||!!seconds;
  if(!busy)login.textContent=seconds?seconds+' 秒后重试':'登录';
  if(!seconds){clearInterval(retryTimer);retryUntil=0;}
}
form.elements.username.addEventListener('input',()=>{showChallenge(null);retryUntil=0;tick();message(error,'');});
function message(element,text){element.textContent=text;element.hidden=!text;}
function showPassword(show){
  password.type=show?'text':'password';toggle.textContent=show?'隐藏':'显示';
  toggle.setAttribute('aria-label',show?'隐藏密码':'显示密码');
  toggle.setAttribute('aria-pressed',String(show));
}
toggle.hidden=false;toggle.addEventListener('click',()=>showPassword(password.type==='password'));
async function post(path,body){
  let response;
  try{
    response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body),redirect:'error',signal:AbortSignal.timeout(12000)});
  }catch{throw Error('暂时连不上 FDE，请稍后重试。');}
  const result=await response.json().catch(()=>null);
  if(!response.ok&&result?.detail?.code)throw Object.assign(Error(result.detail.message),{detail:result.detail});
  if(!response.ok)throw Error(typeof result?.detail==='string'?result.detail:
    path==='/auth/register'&&response.status===422?'账号须为 3 至 64 位字母、数字或 . _ -，密码至少 12 位。':'未能完成，请稍后重试。');
  if(!result)throw Error('未收到登录服务的结果，请重试。');
  return result;
}
function destination(){
  const fallback=new URL(pages[0],location.origin);
  try{
    const url=new URL(new URLSearchParams(location.search).get('return_to')||pages[0],location.origin);
    if(url.origin===location.origin&&!url.username&&!url.password&&pages.includes(url.pathname)){
      if(url.pathname==='/workspace/diagnostics'&&url.search===''&&/^#reply=[0-9a-f-]{32,36}[.][0-9a-f-]{32,36}$/.test(location.hash))url.hash=location.hash;
      return url.href;
    }
  }catch{}
  return fallback.href;
}
const returnLabel=document.querySelector('#destination-label');
const desired=new URL(destination());
if(new URLSearchParams(location.search).has('return_to') && titles[desired.pathname]){
  returnLabel.textContent=titles[desired.pathname];document.querySelector('#destination').hidden=false;
}
form.addEventListener('submit',async event=>{
  event.preventDefault();if(busy)return;
  message(error,'');message(status,'');
  showPassword(false);
  const button=event.submitter||login, register=button.value==='register', label=button.textContent;
  if(!register&&Date.now()<retryUntil)return;
  if(!register&&challenge&&!/^[0-9]{5}$/.test(answer.value)){message(error,'请输入 5 位验证码。');answer.focus();return;}
  const values={username:form.elements.username.value,password:password.value};
  busy=true;form.setAttribute('aria-busy','true');submitters.forEach(b=>b.disabled=true);
  button.textContent=register?'正在注册…':'正在登录…';
  try{
    if(register){
      const result=await post('/auth/register',values);
      if(typeof result.username!=='string')throw Error('注册结果未确认。');
      form.elements.username.value=result.username;showPassword(false);
      message(status,'注册成功，请登录');login.focus();return;
    }
    const verificationFields=challenge?{challenge_id:challenge.id,challenge_answer:answer.value}:{};
    const result=await post('/auth/login',{...values,keep_login:form.elements.keep_login.checked,...verificationFields});
    if(typeof result.token!=='string'||!result.token||!result.account)throw Error('登录结果未确认。');
    try{
      localStorage.setItem('dsh_account',JSON.stringify(result.account));
      localStorage.setItem('dsh_token',result.token);
    }catch{
      try{await fetch('/auth/logout',{method:'POST',headers:{Authorization:'Bearer '+result.token},signal:AbortSignal.timeout(3000)});}catch{}
      throw Error('浏览器无法保存登录状态，请启用此站点的存储权限。');
    }
    location.assign(destination());
  }catch(reason){
    const detail=reason.detail;
    if(!register&&form.elements.username.value===values.username){
      if(detail?.code==='login_challenge_required')showChallenge(detail.challenge);
      if(detail?.code==='login_retry_later'){
        showChallenge(null);retryUntil=Date.now()+Math.min(detail.retry_after,30)*1000;
        clearInterval(retryTimer);retryTimer=setInterval(tick,250);
      }
      message(error,reason.message||'登录未完成');
    } else if(register)message(error,reason.message||'注册未完成');
  }
  finally{busy=false;button.textContent=label;submitters.forEach(b=>b.disabled=false);form.removeAttribute('aria-busy');tick();}
});"""

SECURE_HEADERS = {'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}


def mount_login(app, pages, *, developer_signup, self_registration=True, federation=None):
    @app.get('/login')
    def login_page(return_to: str=''):
        rollout = bool(federation and federation.rollout)
        link = '/oidc/login?' + urlencode({'return_to': return_to})
        app_login = (f'<a class="app-login" href="{link}">使用 Moss Agent 账号登录</a>'
                     '<span class="legacy-label">使用 Moss FDE 账号登录</span>')
        html=(PAGE.replace('__BRAND_HEAD__',BRAND_HEAD).replace('__BRAND__',BRAND)
              .replace('__LOGIN_MESSAGE__','请选择账号的登录方式。' if rollout else '使用已开通的 Moss FDE 账号。')
              .replace('__FEDERATION__',app_login if rollout else '')
              .replace('__SIGNUP__',SIGNUP if developer_signup and self_registration and not rollout else '')
              .replace('__HELP__',('<p class="help">Moss Agent 账号可在统一登录页注册或找回密码。Moss FDE 账号请联系服务台。</p>'
                                   if rollout else HELP if developer_signup else '')))
        return HTMLResponse(html,headers={**SECURE_HEADERS,'Content-Security-Policy':
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' data:; frame-ancestors 'self'; form-action 'self'; base-uri 'none'"})

    @app.get('/login.css')
    def login_style():
        return Response(STYLE,media_type='text/css',headers=SECURE_HEADERS)

    @app.get('/login.js')
    def login_script():
        return Response(SCRIPT.replace('__PAGES__',json.dumps(pages)).replace(
            '__TITLES__',json.dumps({path: TITLES.get(path.rsplit('/',1)[-1], '任务台') for path in pages})),media_type='application/javascript',headers=SECURE_HEADERS)
