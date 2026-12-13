import {esc,lines,tag} from './client.js';
import {robotAvatar} from './art.js';
export const avatarMap={nucleus:'mint',flow:'lilac',echo:'sand',prism:'blue'};
export const roleDefaults=()=>({name:'',avatar:'flow',identity:'',responsibility:'',personality:'',tags:[],expertise:'',conversation_style:'',greeting:'',instructions:'',example_question:'',example_answer:'',skills:[],model_preference:'',memory_preference:'',materials_requirement:'',plan_requirement:'',channel_requirement:''});
export function field(name,label,value='',type='text',required=false,extra=''){
 return `<label class="form-field"><span class="field-label">${esc(label)} ${required?'<small>必填</small>':''}</span>${type==='textarea'?`<textarea aria-label="${esc(label)}" name="${name}" ${extra} ${required?'required':''}>${esc(value)}</textarea>`:`<input aria-label="${esc(label)}" type="${type}" name="${name}" value="${esc(value)}" ${extra} ${required?'required':''}>`}<span class="field-error" data-error="${name}"></span></label>`;
}
function section(n,title,desc,content){return `<section class="robot-section" id="section-${n}"><div class="robot-section-title"><span class="section-number">${n}</span><div><h2>${title}</h2><p class="muted">${desc}</p></div></div>${content}</section>`}
export function roleEditor(config,tools,privateCopy=false){
 const r={...roleDefaults(),...config};const available=tools.map(x=>({id:x.item_id,name:x.content.name}));
 for(const s of r.skills)if(!available.some(x=>x.id===s.id))available.push({id:s.id,name:s.id+' · 市场未找到'});
 return `<div class="robot-editor-header"><div class="robot-editor-avatar" data-preview-avatar>${robotAvatar(avatarMap[r.avatar])}</div><div><span class="eyebrow">${privateCopy?'我的角色 / 配置副本':'机器人角色 / 发布配置'}</span><h2 data-preview-name>${esc(r.name||'角色名称')}</h2><span data-preview-identity>${esc(r.identity)}</span></div><div class="draft-indicator"><b id="saveState">${privateCopy?'服务端私人草稿':'保存后进入检查'}</b><small>不写入主站，不调用模型</small></div></div>
 <div class="robot-section-nav">${[['01','身份与形象'],['02','交流与工作'],['03','技能搭配'],['04','运行偏好']].map(([n,t])=>`<a href="#section-${n}">${n}　${t}</a>`).join('')}</div>
 ${section('01','身份与形象','定义它是谁，以及别人如何认识它。',`<div class="avatar-choices" role="group" aria-label="数字形象">${Object.entries(avatarMap).map(([v,a],i)=>`<button type="button" data-avatar="${v}" aria-pressed="${r.avatar===v}" class="avatar-choice ${r.avatar===v?'selected':''}">${robotAvatar(a)}<span>${['晶核','流动','回声','棱镜'][i]}</span></button>`).join('')}<input name="avatar" type="hidden" value="${esc(r.avatar)}"></div><div class="form-grid">${field('name','机器人名称',r.name,'text',true)}${field('identity','身份定位',r.identity,'text',true)}${field('responsibility','一句话职责',r.responsibility,'textarea',true)}${field('personality','性格特点',r.personality,'textarea',true)}${field('tags','性格标签（逗号分隔）',r.tags.join('，'))}${field('expertise','擅长领域',r.expertise)}</div>`)}
 ${section('02','交流与工作方式','保留完整工作要求；文字预览不调用模型。',`<div class="work-layout"><div><div class="form-grid">${field('conversation_style','对话风格',r.conversation_style,'textarea')}${field('greeting','开场白',r.greeting,'textarea',true)}</div>${field('instructions','工作说明',r.instructions,'textarea',true,'rows="7"')}<div class="form-grid">${field('example_question','示例提问',r.example_question,'textarea')}${field('example_answer','示例回答',r.example_answer,'textarea')}</div></div><aside class="robot-text-preview"><div><b data-preview-name>${esc(r.name||'角色名称')}</b><small>文字预览</small></div><p data-preview-greeting>${esc(r.greeting)}</p><p class="preview-question" data-preview-question>${esc(r.example_question)}</p><p data-preview-answer>${esc(r.example_answer)}</p><small>仅预览当前配置 · 非模型回复</small></aside></div>`)}
 ${section('03','技能搭配','只声明稳定技能标识和需求，不安装、不授予实际权限。',`<div class="skill-options">${available.map(t=>{const skill=r.skills.find(x=>x.id===t.id);return `<div class="skill-option"><label><input type="checkbox" data-skill="${esc(t.id)}" ${skill?'checked':''}> <span>${esc(t.name)}<small>复制后在主站重新绑定</small></span></label><div class="skill-requirements">${field('skill-version-'+t.id,'版本要求',skill?.version||'')}${field('skill-capability-'+t.id,'能力要求',skill?.capability||'')}</div></div>`}).join('')||'<p class="muted">市场暂无公开工具，可填写稳定技能标识作为待绑定需求。</p>'}</div><div class="form-grid extra-skill">${field('extra_skill','补充技能稳定ID（可选）','','text',false,'placeholder="例如 document-export"')}${field('extra_skill_version','版本要求','','text',false,'placeholder=">=1.0.0"')}${field('extra_skill_capability','能力要求','','text',false,'placeholder="例如 export"')}</div>`)}
 ${section('04','运行偏好','偏好跟随副本；模型、资料与权限需在自己的主站重新绑定。',`<div class="form-grid">${field('model_preference','模型偏好（实际型号，可留空）',r.model_preference,'textarea',false,'placeholder="未指定；在主站选择可用型号"')}${field('memory_preference','记忆偏好',r.memory_preference,'textarea')}${field('materials_requirement','资料需求说明',r.materials_requirement,'textarea')}${field('plan_requirement','计划需求说明',r.plan_requirement,'textarea')}${field('channel_requirement','渠道需求说明',r.channel_requirement,'textarea')}</div><div class="robot-copy-note">历史记忆不复制　·　资料重新选择　·　计划、自动执行与外部渠道默认未启用　·　不携带作者密钥</div>`)}
 `;
}
export function readRole(form){
 const r=roleDefaults();for(const k of Object.keys(r))if(k!=='tags'&&k!=='skills')r[k]=form.elements.namedItem(k)?.value??r[k];r.tags=lines(form.elements.namedItem('tags')?.value);
 r.skills=[...form.querySelectorAll('[data-skill]:checked')].map(el=>({id:el.dataset.skill,version:form.elements.namedItem('skill-version-'+el.dataset.skill).value,capability:form.elements.namedItem('skill-capability-'+el.dataset.skill).value}));
 const id=form.elements.namedItem('extra_skill')?.value.trim();if(id&&!r.skills.some(x=>x.id===id))r.skills.push({id,version:form.elements.namedItem('extra_skill_version').value,capability:form.elements.namedItem('extra_skill_capability').value});return r;
}
export function bindRoleEditor(form,onChange=()=>{}){
 const syncSkills=()=>form.querySelectorAll('[data-skill]').forEach(box=>{for(const key of ['skill-version-','skill-capability-']){const input=form.elements.namedItem(key+box.dataset.skill);if(input)input.disabled=!box.checked}});syncSkills();
 const preview=()=>{syncSkills();const r=readRole(form);for(const [key,value] of Object.entries({name:r.name||'角色名称',identity:r.identity,greeting:r.greeting,question:r.example_question,answer:r.example_answer}))form.querySelectorAll('[data-preview-'+key+']').forEach(el=>el.textContent=value);onChange(r)};
 form.querySelectorAll('[data-avatar]').forEach(b=>b.addEventListener('click',()=>{form.elements.namedItem('avatar').value=b.dataset.avatar;form.querySelectorAll('[data-avatar]').forEach(el=>{el.classList.toggle('selected',el===b);el.setAttribute('aria-pressed',el===b)});form.querySelector('[data-preview-avatar]').innerHTML=robotAvatar(avatarMap[b.dataset.avatar]);preview()}));
 form.addEventListener('input',e=>{e.target.removeAttribute('aria-invalid');const error=e.target.closest('label')?.querySelector('[data-error]');if(error)error.textContent='';preview()});form.addEventListener('change',preview);
}
const roleSummaryGroups = [
 ['身份与形象', [
  ['name','角色名称'], ['avatar','数字形象'], ['identity','身份定位'],
  ['responsibility','一句话职责'], ['personality','性格特点',true],
  ['tags','性格标签'], ['expertise','擅长领域'],
 ]],
 ['交流与工作', [
  ['conversation_style','对话风格',true], ['greeting','开场白',true],
  ['instructions','完整工作说明',true], ['example_question','示例提问',true],
  ['example_answer','示例回答',true],
 ]],
 ['技能搭配', [['skills','技能引用',true]]],
 ['运行偏好', [
  ['model_preference','模型偏好'], ['memory_preference','记忆偏好'],
  ['materials_requirement','资料需求',true], ['plan_requirement','计划需求'],
  ['channel_requirement','渠道需求'],
 ]],
];

function roleSummaryValue(key, value){
 if(key==='skills'){
  if(!value?.length)return '<span class="role-config-empty">未配置技能</span>';
  return `<ul class="role-config-skills">${value.map(skill=>`<li>
   <strong>${esc(skill.id)}</strong>
   <span>版本 ${esc(skill.version||'未指定')} · 能力 ${esc(skill.capability||'未指定')}</span>
  </li>`).join('')}</ul>`;
 }
 if(key==='tags'&&Array.isArray(value)&&value.length)return `<div class="tags">${value.map(tag).join('')}</div>`;
 if(key==='avatar')value=({nucleus:'晶核',flow:'流动',echo:'回声',prism:'棱镜'})[value];
 return value&&String(value).trim()&&(!Array.isArray(value)||value.length)
  ? esc(value) : '<span class="role-config-empty">未填写</span>';
}

export function roleSummary(config){
 const role={...roleDefaults(),...config};
 return `<div class="role-config-groups">
  ${roleSummaryGroups.map(([name,fields])=>`<section class="role-config-group">
   <h3>${name}</h3>
   <dl>${fields.map(([key,label,wide])=>`<div data-config-field="${key}" ${wide?'data-wide':''}>
    <dt>${label}</dt><dd>${roleSummaryValue(key,role[key])}</dd>
   </div>`).join('')}</dl>
  </section>`).join('')}
 </div><div class="robot-copy-note">模型试用：未测试。复制不携带实际权限、密钥、历史对话或客户文件；计划与渠道默认未启用。</div>`;
}
