// BEGIN GENERATED PUBLIC pagination.mjs SHA256 2292786fba4f6de5aa380681f7ac814d471c9265e7a4680d54598aeb8a7156f9
/** DSH public DOM pagination. Canonical source; see UI规范 §6.9. */
export function pageWindow(page,totalPages){
 const count=Math.max(1,Math.trunc(Number(totalPages)||1)),current=Math.min(count,Math.max(1,Math.trunc(Number(page)||1)));
 const start=Math.max(1,Math.min(current-3,count-6)),end=Math.min(count,start+6);
 const selected=[...new Set([1,...Array.from({length:end-start+1},(_,i)=>start+i),count])].sort((a,b)=>a-b),out=[];
 for(const n of selected){const last=out.at(-1);if(last&&n-last===2)out.push(last+1);else if(last&&n-last>2)out.push('…');out.push(n);}return out;
}
const css=`.dsh-pagination{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin:16px 0;font-family:inherit;font-size:12px;line-height:1.6;color:var(--ink-3,#68758a)}.dsh-pagination *{box-sizing:border-box}.dsh-pagination .dsh-page-controls,.dsh-pagination .dsh-page-numbers,.dsh-pagination .dsh-page-jump{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.dsh-pagination .dsh-page-controls{gap:16px}.dsh-pagination button{font:inherit;min-width:32px;height:32px;padding:4px 8px;border:1px solid var(--border,#e6eaf0);border-radius:7px;background:var(--card,#fff);color:var(--ink,#202b3d);cursor:pointer}.dsh-pagination button:disabled{opacity:.45;cursor:default}.dsh-pagination button[aria-current=page]{background:var(--accent,#4176e6);border-color:var(--accent,#4176e6);color:white;opacity:1}.dsh-pagination .dsh-page-input{font:inherit;width:54px;min-width:0;height:32px;padding:4px 6px;text-align:center;background:var(--card,#fff);color:var(--ink,#202b3d);border:1px solid var(--border,#e6eaf0);border-radius:7px;appearance:textfield}.dsh-page-input::-webkit-inner-spin-button{appearance:none}.dsh-pagination .dsh-page-jump{flex-wrap:nowrap}.dsh-pagination :focus-visible{outline:2px solid var(--accent,#4176e6);outline-offset:2px}.dsh-pagination .dsh-page-gap{padding:0 2px}.dsh-pagination .dsh-page-error{width:100%;color:var(--danger,#bf423b)}.dsh-pagination .dsh-page-error:empty{display:none}@media(max-width:650px){.dsh-pagination .dsh-page-controls{width:100%;gap:8px}.dsh-pagination .dsh-page-numbers{gap:4px}.dsh-pagination .dsh-page-jump{margin-left:auto}}`;
export function createPagination({total=0,page=1,pageSize=20,onPage,onError,position='bottom'}={}){
 const count=Math.max(1,Math.ceil(Math.max(0,Number(total)||0)/Math.max(1,Number(pageSize)||20)));page=Math.min(count,Math.max(1,Math.trunc(Number(page)||1)));
 const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
 const root=el('nav',undefined,'dsh-pagination'),top=position==='top',suffix=top?'（顶部）':'';root.setAttribute('aria-label',top?'结果顶部翻页':'结果底部翻页');
 root.append(el('style',css),el('span',top?`第 ${page} / ${count} 页 · 共 ${total} 条`:`共 ${total} 条 · 第 ${page} / ${count} 页`));
 const controls=el('div',undefined,'dsh-page-controls'),numbers=el('div',undefined,'dsh-page-numbers'),jump=el('div',undefined,'dsh-page-jump'),error=el('div',undefined,'dsh-page-error');error.setAttribute('role','alert');
 const report=e=>{if(onError)onError(e);else error.textContent=e.message||String(e);};let busy=false;
 const go=async n=>{if(busy||n===page)return;busy=true;error.textContent='';const buttons=[...root.querySelectorAll('button')],states=buttons.map(b=>b.disabled);buttons.forEach(b=>b.disabled=true);root.setAttribute('aria-busy','true');try{await onPage(n);}catch(e){report(e);}finally{busy=false;root.removeAttribute('aria-busy');buttons.forEach((b,i)=>b.disabled=states[i]);}};
 const button=(text,label,fn,disabled=false)=>{const b=el('button',text);b.type='button';b.setAttribute('aria-label',label+suffix);b.disabled=disabled;b.onclick=fn;return b;};
 numbers.append(button('‹','上一页',()=>go(page-1),page<=1));
 for(const n of pageWindow(page,count)){if(n==='…'){const gap=el('span','…','dsh-page-gap');gap.setAttribute('aria-hidden','true');numbers.append(gap);}else{const b=button(String(n),`第 ${n} 页`,()=>go(n),n===page);if(n===page)b.setAttribute('aria-current','page');numbers.append(b);}}
 numbers.append(button('›','下一页',()=>go(page+1),page>=count));
 const input=el('input',undefined,'dsh-page-input');input.type='number';input.value=String(page);input.min='1';input.max=String(count);input.step='1';input.setAttribute('aria-label','跳转页码'+suffix);
 const submit=()=>{const n=Number(input.value);if(!input.value||!Number.isInteger(n)||n<1||n>count){report(Error(`请输入 1–${count} 之间的整数页码`));return;}return go(n);};
 input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();submit();}};jump.append(el('span','前往'),input,el('span','页'),button('跳转','跳转',submit));controls.append(numbers,jump);root.append(controls,error);return root;
}
// END GENERATED PUBLIC pagination.mjs
// BEGIN GENERATED PUBLIC notice.mjs SHA256 044fb2e9ce583e9e1e250414fa9fac1fcf4dc6dc2cdc042d9b9857adb5835fbf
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
// END GENERATED PUBLIC notice.mjs

// Plugin-owned native DOM UI. Data structures retained from the approved page.
const actionLabels = {'auth.session_issued':'登录并签发会话','auth.login_failed':'登录被拒绝','auth.logout':'退出登录','audit.read':'读取审计记录','audit.detail':'查看审计详情','audit.export_prepared':'生成审计导出',
  'client.invitation_created':'生成接入邀请','client.request_received':'收到接入申请','client.approve':'批准客户端接入',
  'client.register':'登记对话凭据','client.credential_recovered':'恢复对话凭据','client.upgrade':'升级客户端接入',
  'client.legacy_migrated':'迁移旧对话授权','client.legacy_deleted':'清理旧接入','client.revoke':'撤销客户端授权',
  'file.download_started':'开始下载传输','file.download_server_finished':'下载传输结束（服务器）',
  'file.open_started':'开始打开文件','file.open_server_finished':'文件传输结束（服务器）',
  'asset.capability_published':'发布能力版本','asset.capability_rolled_back':'回退能力版本',
  'asset.resource_published':'发布资源版本','asset.resource_rolled_back':'回退资源版本',
  'client.delete':'删除客户端接入','client.rename':'修改客户端名称','client.pending_expired':'申请到期清理',
  'client.idle_expired':'闲置接入清理','client.invitation_expired':'接入邀请到期清理'}
const actionLabel=(code)=>actionLabels[code]||code

const policySets = {
  "登录与会话": {
    "owner": "平台身份服务 / 客户网络",
    "intro": "限制异常登录，保护管理员操作，同时给正常办公留出恢复入口。",
    "groups": [
      [
        "密码与登录防护",
        [
          {
            "id": "password_min",
            "label": "密码最少长度",
            "help": "示例值，结合认证方式和客户密码制度确认。"
          },
          {
            "id": "weak_password",
            "label": "常见弱密码检查",
            "help": "新增、修改密码时检查，不能把用户密码写入日志。"
          },
          {
            "id": "login_failure",
            "label": "失败次数与窗口",
            "help": "联合账号和来源限速；不能让攻击者反复锁死他人账号。"
          },
          {
            "id": "login_backoff",
            "label": "异常登录处理",
            "help": "不自动永久封号；恢复由可信身份流程完成。"
          }
        ]
      ],
      [
        "会话与强认证",
        [
          {
            "id": "idle",
            "label": "无操作自动退出",
            "help": "与绝对会话期限分别控制。"
          },
          {
            "id": "session_max",
            "label": "会话最长有效期",
            "help": "示例工作会话，与现行记住登录期限需兼容设计。"
          },
          {
            "id": "mfa_scope",
            "label": "需要再次认证的操作",
            "help": "提权、凭据签发、重要导出等具体范围需批准。"
          },
          {
            "id": "mfa_provider",
            "label": "强认证来源",
            "help": "未对接不能显示“已启用”。"
          }
        ]
      ],
      [
        "设备与网络边界",
        [
          {
            "id": "new_device",
            "label": "新设备登录提醒",
            "help": "仅通知实际责任人，设备指纹不能当强身份认证。"
          },
          {
            "id": "ip_scope",
            "label": "允许访问的网段",
            "help": "限制前必须预览影响并确认管理入口可用。"
          },
          {
            "id": "proxy",
            "label": "可信代理",
            "help": "只接受可信代理传递的来源地址，不能信任任意转发头。"
          }
        ]
      ]
    ]
  },
  "人员与权限": {
    "owner": "客户安全管理 / 平台权限服务",
    "intro": "职责和权限分开设置，检查人员无需获得整个平台管理权限。",
    "groups": [
      [
        "职责与审计权限",
        [
          {
            "id": "role_split",
            "label": "职责分离方式",
            "help": "角色名称不授予权限，具体动作仍走统一鉴权。"
          },
          {
            "id": "auditor_scope",
            "label": "审计员可查看",
            "help": "不因此取得文件或对话正文，不能删除日志。"
          },
          {
            "id": "audit_export",
            "label": "审计导出权限",
            "help": "查看权不等于导出权，导出自己也留痕。"
          },
          {
            "id": "review_period",
            "label": "权限复核周期",
            "help": "示例复核周期，离职和撤权应即时处理，不等周期。"
          }
        ]
      ],
      [
        "临时维护",
        [
          {
            "id": "maintenance",
            "label": "远程维护方式",
            "help": "目的、范围、人员、起止时间要有记录，不准自行批准自己的提权。"
          },
          {
            "id": "maint_hours",
            "label": "临时授权最长时间",
            "help": "示例值，到期撤权；不删除用户业务数据。"
          },
          {
            "id": "maint_scope",
            "label": "维护允许范围",
            "help": "主机、数据库最高权限归属依客户制度确认。"
          }
        ]
      ],
      [
        "AI开发工具接入",
        [
          {
            "id": "ai_registration",
            "label": "接入方式",
            "help": "复用任务台“开发工具对接”，不恢复逐任务授权码。"
          },
          {
            "id": "codex_lifetime",
            "label": "Codex有效期",
            "help": "保留Ben已确认规则，异常时仍可撤销，不被模板静默覆盖。"
          },
          {
            "id": "other_idle",
            "label": "其他客户端闲置规则",
            "help": "按现行任务台规则；历史任务和交付保留。"
          },
          {
            "id": "agent_actions",
            "label": "AI可执行范围",
            "help": "对话和模型不能自行批准提权，插件范围需明确。"
          }
        ]
      ]
    ]
  },
  "数据与外部模型": {
    "owner": "数据提供方 / 客户安全管理 / 平台",
    "intro": "能读取不等于能分享、导出或发送给模型。每一条数据流都要说清楚。",
    "groups": [
      [
        "资料与数据操作",
        [
          {
            "id": "classification",
            "label": "数据分类方式",
            "help": "不自行认定涉密数据或以分类标签改变权限。"
          },
          {
            "id": "share_scope",
            "label": "内部分享范围",
            "help": "保留个人空间的私有/授权共享基线。"
          },
          {
            "id": "share_days",
            "label": "分享有效期",
            "help": "示例新增分享到期策略，不能无依据改变既有分享。"
          },
          {
            "id": "export_policy",
            "label": "数据导出要求",
            "help": "已可阅读并不自动获得导出权。"
          },
          {
            "id": "projection",
            "label": "外发前字段处理",
            "help": "去除字段需保留任务准确性，不能粗截关键依据。"
          }
        ]
      ],
      [
        "模型与外部服务",
        [
          {
            "id": "model_mode",
            "label": "允许的模型部署",
            "help": "产品模型、开发工具与外部OCR分别说明去向。"
          },
          {
            "id": "outbound_hosts",
            "label": "外部目的地址",
            "help": "按批准白名单与真实消费者验证，不开放任意地址。"
          },
          {
            "id": "model_data",
            "label": "允许发送的数据",
            "help": "秘密、业务原件不默认允许发送；由客户确认。"
          }
        ]
      ],
      [
        "插件、工具及附件",
        [
          {
            "id": "tool_confirm",
            "label": "需人工确认的动作",
            "help": "接入MCP/插件不等于把全部工具暴露给AI。"
          },
          {
            "id": "attachments",
            "label": "附件类型与大小",
            "help": "统一存储和打开限制，不在这里复制私有附件规则。"
          },
          {
            "id": "url_policy",
            "label": "外部URL读取",
            "help": "内网数据连接通过明确授权接口，不用任意URL旁路。"
          }
        ]
      ]
    ]
  },
  "日志与归档": {
    "owner": "平台审计服务 / 客户运维",
    "intro": "记录必要事实，留足适用期限；容量告急先处理，不悄悄丢掉必须保留的日志。",
    "groups": [
      [
        "日志内容",
        [
          {
            "id": "events",
            "label": "重点记录范围",
            "help": "开始事件不代表成功，必须能串联最终结果。"
          },
          {
            "id": "exclude",
            "label": "不记录的内容",
            "help": "只保留可信身份、对象版本、关联编号和有限原因码。"
          }
        ]
      ],
      [
        "期限与容量",
        [
          {
            "id": "legal_basis",
            "label": "适用保留依据",
            "help": "法规适用由部署和客户要求核对，不给所有政府系统统一定级。"
          },
          {
            "id": "retention_months",
            "label": "合计保留期限",
            "help": "在线加可验证归档的总期限；低于所选最低要求不能启用。"
          },
          {
            "id": "online_days",
            "label": "在线快速查询",
            "help": "示例；旧日志转归档仍需可检索、可恢复。"
          },
          {
            "id": "capacity",
            "label": "审计空间预算",
            "help": "示例容量，需按实际日志增长估算；不是系统硬性上限。"
          },
          {
            "id": "capacity_warn",
            "label": "空间预警阈值",
            "help": "不足先归档与告警，法定期限内不得自动删日志。"
          },
          {
            "id": "archive",
            "label": "归档位置",
            "help": "不能把同一盘上的副本称独立防篡改。"
          }
        ]
      ],
      [
        "完整性与故障",
        [
          {
            "id": "integrity",
            "label": "完整性核验",
            "help": "同库哈希不能保证管理员无法篡改。"
          },
          {
            "id": "audit_fail",
            "label": "敏感动作审计失败",
            "help": "授权提升、凭据签发、导出等按批准范围执行。"
          },
          {
            "id": "revoke_fail",
            "label": "停用 / 撤权时审计失败",
            "help": "不能因为写日志失败而阻止停用失陷账号。"
          }
        ]
      ]
    ]
  },
  "异常与处置": {
    "owner": "客户指定责任人 / 平台告警服务",
    "intro": "异常先是线索。规则要有责任人、可撤销的动作和恢复条件。",
    "groups": [
      [
        "发现异常",
        [
          {
            "id": "alert_rule",
            "label": "规则类型",
            "help": "没有基线就不把正常批量操作认成攻击。"
          },
          {
            "id": "alert_threshold",
            "label": "示例阈值与窗口",
            "help": "数字是原型示例，实际阈值须正常使用基线验证。"
          },
          {
            "id": "dedup",
            "label": "相同异常聚合",
            "help": "保留逐条审计，通知合并，避免刷屏。"
          }
        ]
      ],
      [
        "通知与处理",
        [
          {
            "id": "responsible",
            "label": "主要责任人",
            "help": "需真实账号和备用联系人，不默认通知全体用户。"
          },
          {
            "id": "channel",
            "label": "通知方式",
            "help": "验证真实送达回执；本原型不会发消息。"
          },
          {
            "id": "response",
            "label": "建议响应时限",
            "help": "示例，依据风险等级和客户值守安排确认。"
          },
          {
            "id": "containment",
            "label": "触发后的动作",
            "help": "自动止损需另行批准，不能自动删除文件或停整站。"
          },
          {
            "id": "restore_condition",
            "label": "恢复条件",
            "help": "回退配置不能复活已撤销的凭据和权限。"
          }
        ]
      ],
      [
        "恢复与演练",
        [
          {
            "id": "backup",
            "label": "备份计划来源",
            "help": "备份频次与存储在唯一维护入口配置。"
          },
          {
            "id": "drill_cycle",
            "label": "恢复演练周期",
            "help": "示例演练计划，保留恢复结果和证据。"
          },
          {
            "id": "notification_test",
            "label": "通知测试",
            "help": "正式测试须临时材料和指定接收者，不向真人发测试信息。"
          }
        ]
      ]
    ]
  }
}
const documents = [
  [
    "architecture",
    "安全保障方案",
    "架构、网络边界与数据流向",
    "评审稿"
  ],
  [
    "requirements",
    "安全要求与证据对照",
    "逐项对应控制、责任方和实际证据",
    "待核实"
  ],
  [
    "data",
    "数据处理与责任说明",
    "存储、分享、出站及保留范围",
    "评审稿"
  ],
  [
    "operations",
    "安全管理与运维手册",
    "账号、权限、变更、补丁与维护",
    "待补齐"
  ],
  [
    "emergency",
    "事件应急与恢复预案",
    "账号失陷、泄露、故障及恢复步骤",
    "待演练"
  ],
  [
    "report",
    "版本化安全检查报告",
    "通过、失败、未测与遗留风险",
    "未出具"
  ],
  [
    "handover",
    "部署检查与交接表",
    "现场配置、客户责任与交接确认",
    "待现场确认"
  ]
]
const plans = [
  {
    "id": "CK-01",
    "name": "上线前基础检查",
    "owner": "实施方＋客户管理员",
    "time": "部署前",
    "scope": "网络、登录、权限、插件入口",
    "items": [
      "仅开放确认的访问入口，后台不能匿名进入",
      "撤销账号 / 客户端后，旧会话和后台任务被拒绝",
      "两个租户相互读取文件、数据、消息均被拒绝",
      "敏感操作留有可信结果，日志失败不会假报成功"
    ],
    "evidence": "部署版本、网络确认、拒绝回执、审计样本"
  },
  {
    "id": "CK-02",
    "name": "数据与外部调用检查",
    "owner": "产品方＋客户数据负责人",
    "time": "启用数据与模型前",
    "scope": "文件、共享、导出、外部模型",
    "items": [
      "文件按本人及明确共享范围读取，撤销共享后不可再读",
      "确认数据出站种类、接收方和关闭方式",
      "导出单独鉴权，文件及日志不含密码和token",
      "大文件分页 / 限量打开，容量不足不丢失原文件"
    ],
    "evidence": "数据流向表、客户确认、真实调用回执、脱敏样例"
  },
  {
    "id": "CK-03",
    "name": "日志与恢复演练",
    "owner": "运维方＋客户责任人",
    "time": "交付前及批准周期",
    "scope": "日志归档、备份、应急恢复",
    "items": [
      "按适用依据核对日志期限、归档和检索",
      "模拟空间不足及审计故障，告警与处置可追溯",
      "隔离位置恢复备份，再读取核对实际样本",
      "演练账号失陷撤权和恢复，旧凭据不得复活"
    ],
    "evidence": "归档批次、告警回执、恢复记录、演练结论"
  },
  {
    "id": "CK-04",
    "name": "变更后复查",
    "owner": "变更负责人＋复核人",
    "time": "升级 / 权限或接口变更后",
    "scope": "变更对象及实际使用方",
    "items": [
      "列明旧版本、新版本及受影响插件",
      "复跑原失败和受影响真实入口",
      "保存、读回、生效和撤销均有依据",
      "失败项和未测项保留，不能沿用旧版通过"
    ],
    "evidence": "变更单、受测版本、回归结果、遗留清单"
  }
]
const verifiedPolicy = {
 auditor_scope:'本租户审计元信息；平台管理员读取范围沿统一鉴权', audit_export:'需要显式 audit:export 和当前读取范围',
 exclude:'密码、令牌、完整提示词和业务原件不进入本页结构化审计',
 events:'当前覆盖登录、匿名失败、退出和审计查询/详情/导出；其他操作待接入',
 legal_basis:'部署适用依据未核实；期限未核实时不自动删除',retention_months:'未设置自动删除期限',
 audit_fail:'当前会话签发要求业务与审计待办同事务；其他高风险链待接入',
 revoke_fail:'当前退出先持久撤销与待补记；投递失败明确待补',proxy:'当前审计来源仅取直连地址；可信代理尚未配置',
}
const matrix = [
 ['撤权后不能继续操作','平台 / 实施方','旧会话、后台任务再次调用','本部署完整链未验'],
 ['文件不能越租户读取','文件提供方 / 消费者','双租户、共享撤销、直接API','本部署完整链未验'],
 ['日志期限符合适用要求','客户 / 实施方','核对适用依据、归档检索、空间不足','适用期限、归档及容量待核实'],
 ['外部模型发送范围明确','客户 / 产品实施','核对真实出站调用和关闭方式','数据去向与客户确认待补'],
 ['备份可以恢复使用','客户 / 运维方','隔离位置恢复后读取实际样本','本部署恢复证据未绑定'],
 ['检查与交付一致','实施 / 复核人','版本、失败项、签署与附件','本页尚未绑定正式报告'],
]
const tabs=[['audit','事件记录'],['sources','来源与接收'],['archive','归档与核验'],['materials','检查材料']];
const outcomes={success:'成功',denied:'拒绝',failed:'失败',cancelled:'已取消',unknown:'结果未确认'};
const categories=[['','全部事件'],['auth','账号与登录'],['permission','权限与客户端'],['file','文件与数据'],['plugin','规则与插件'],['audit','审计管理']];
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=value=>value&&Number.isFinite(new Date(value).getTime())?new Date(value).toLocaleString('zh-CN',{hour12:false}):'未记录';
const message=e=>e?.message||String(e||'读取失败，请重试');
const status=(text,kind='wait')=>`<span class="s-status ${esc(kind)}">${esc(text)}</span>`;
const btn=(text,action,extra='',cls='s-link')=>`<button type="button" class="${cls}" data-action="${action}" ${extra}>${esc(text)}</button>`;
const box=(title,body,aside='',cls='')=>`<div class="s-box ${cls}"><div class="s-title"><h2>${esc(title)}</h2>${aside}</div><div class="s-body">${body}</div></div>`;
const note=text=>`<div class="s-inline-note">${esc(text)}</div>`;
const table=(heads,rows,cls='')=>`<table class="${cls}"><thead><tr>${heads.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(cells=>`<tr>${cells.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
let nextMount=0;

/** Public mount. Identity is supplied by the host; it is never submitted in normal payloads.
 * client.query(payload,{signal,readOnly:true}), client.invoke(payload,{signal}).
 * onContextChange, when supplied, registers an invalidation callback and may return a disposer.
 * Policy/material write and read services remain explicit integration points; no sample facts are applied.
 */
export function mountSecurityAudit(element,options={}){return mountSecurityAuditView(element,options,false)}
export function mountSecurityAuditFront(element,options={}){return mountSecurityAuditView(element,options,true)}
function mountSecurityAuditView(element,options,front){
 if(!element?.replaceChildren)throw new TypeError('需要有效挂载元素');
 const id='security-audit-'+(++nextMount),client=options.client;
 const headingProvided=options.headingProvided??(options.embedded===true&&typeof options.onBack==='function');
 const visibleTabs=front?[['overview','安全概况'],['audit','审计记录']]:tabs;
 const fingerprint=()=>JSON.stringify([options.identity?.tenant_id,options.identity?.account_id,[...(options.identity?.permissions||[])].sort()]);
 const owner=fingerprint(),permissions=new Set(options.identity?.permissions||[]),canRead=permissions.has('platform:admin'),canExport=!front&&canRead&&permissions.has('audit:export'),canManage=!front&&canRead&&permissions.has('audit:manage'),canReview=!front&&canRead&&permissions.has('audit:review');
 let dead=false,invalid=false,unsubscribe;
 const root=document.createElement('section');root.className='security-audit';root.dataset.uiKey=id;
 const doc=element.ownerDocument,stylesheet=doc.createElement('link'),styleError=doc.createElement('p');stylesheet.rel='stylesheet';stylesheet.href=new URL('admin.css',import.meta.url).href;stylesheet.dataset.securityAuditStyle=id;styleError.className='s-error';styleError.setAttribute('role','alert');styleError.hidden=true;
 const content=document.createElement('div');content.className='s-content';const pane=document.createElement('div'),toast=document.createElement('div');toast.className='s-toast';const footer=document.createElement('div');footer.className='s-footer';footer.innerHTML='<span>安全状态按实际证据核对</span><span>未实现或未验证项不计通过</span>';content.append(pane,toast,footer);root.append(content);element.replaceChildren(root);
 const transient=createTransientNotice(toast,{className:'s-toast',errorClassName:'s-toast s-error'});
 const controllers=new Map(),urls=new Set(),urlTimers=new Set();
 const auxSlot=()=>({data:null,busy:false,error:'',loaded:false,everLoaded:false,page:1});
 const archiveFileInput=doc.createElement('input');archiveFileInput.type='file';archiveFileInput.accept='.json,application/json';archiveFileInput.setAttribute('aria-label','选择本地归档 JSON');archiveFileInput.dataset.uiKey=id+'-archive-file';
 const archiveState={exporting:false,exportError:'',summary:null,verifying:false,verifyError:'',file:null,expectedDigest:'',result:null};
 const state={aux:{policies:auxSlot(),reviews:auxSlot(),checks:auxSlot(),materials:auxSlot()},writing:{},policyDraft:{},policyDirty:false,reviewDraft:{note:'',status:'open'},reviewOperation:null,materialDraft:{kind:'',version:'',reference:'',note:''},materialTemplates:[],tab:front?'overview':'audit',policy:'登录与会话',mode:'plans',draft:{},filters:{},page:1,result:null,busy:false,error:'',more:false,selected:null,related:null,detailBusy:false,detailError:'',detailTab:'process',exporting:false,panel:null,pack:false,selection:new Set(documents.map(d=>d[0]))};
 const abort=key=>{controllers.get(key)?.abort();controllers.delete(key)};
 const clean=()=>{archiveFileInput.value='';archiveState.file=null;archiveState.summary=null;archiveState.result=null;archiveState.expectedDigest='';disposeStyle();controllers.forEach(c=>c.abort());controllers.clear();urls.forEach(u=>URL.revokeObjectURL(u));urls.clear();urlTimers.forEach(clearTimeout);urlTimers.clear()};
 const invalidate=()=>{if(dead||invalid)return;invalid=true;clean();state.result=null;state.selected=null;state.related=null;state.panel=null;transient.destroy();pane.replaceChildren();const n=document.createElement('p');n.className='s-error';n.setAttribute('role','alert');n.textContent='账号或页面上下文已改变，请重新进入安全与审计。';pane.append(n)};
 const current=()=>{if(dead||invalid)return false;let valid=false;try{valid=fingerprint()===owner&&(!options.isCurrent||options.isCurrent())}catch{valid=false}if(!valid)invalidate();return valid};
 const onStyleLoad=()=>{if(!current()||!root.isConnected)return;styleError.textContent='';styleError.hidden=true};
 const onStyleError=()=>{if(!current()||!root.isConnected)return;styleError.textContent='安全与审计样式加载失败，请重新进入页面。';styleError.hidden=false};
 const disposeStyle=()=>{stylesheet.removeEventListener('load',onStyleLoad);stylesheet.removeEventListener('error',onStyleError);stylesheet.remove();styleError.remove()};
 const start=key=>{abort(key);const controller=new AbortController();controllers.set(key,controller);return controller};
 const live=(key,c)=>current()&&!c.signal.aborted&&controllers.get(key)===c;
 const unwrap=body=>{if(body?.ok===false)throw Error(body.error?.message||body.error||body.message||'请求失败');return body?.ok===true?body.result:body};
 const request=async(kind,payload,controller)=>{if(!current())throw Error('页面上下文已改变');if(front&&(kind!=='query'||!['page','detail','reviews','overview'].includes(payload.action)))throw Error('前台仅供审计查阅，请在后台使用管理功能');if(typeof client?.[kind]!=='function')throw Error('公开审计客户端尚未接入');return unwrap(await client[kind](payload,{signal:controller.signal,...(kind==='query'?{readOnly:true}:{})}))};
 function render(){if(!current())return;const paint=()=>{pane.innerHTML=markup();installPagers();pane.querySelector('[data-archive-file-slot]')?.append(archiveFileInput)};if(options.preserveView)options.preserveView(`${id}:${state.tab}:${state.policy}:${state.mode}`,paint);else paint()}
 function installPagers(){
  if(state.result&&!state.busy&&!state.error)for(const position of ['top','bottom'])pane.querySelector(`[data-pager="${position}"]`)?.append(createPagination({total:state.result.total,page:state.result.page,pageSize:state.result.page_size||20,position,onPage:next=>loadPage(state.filters,next,state.result.snapshot,true),onError:e=>transient.show(message(e),true)}));
  for(const key of ['reviews','checks','materials']){const slot=state.aux[key],data=slot.data;if(!data||slot.busy||slot.error)continue;for(const position of ['top','bottom'])pane.querySelector(`[data-aux-pager="${key}:${position}"]`)?.append(createPagination({total:data.total,page:data.page,pageSize:data.page_size,position,onPage:next=>loadAuxPage(key,next),onError:e=>transient.show(message(e),true)}))}
 }
 function auxPager(key,position){return `<div class="s-pagination-slot" data-aux-pager="${key}:${position}"></div>`}
 async function loadAuxPage(key,page){const readers={reviews:loadReviews,checks:loadChecks,materials:loadMaterials};const ok=await readers[key](page);if(ok&&current())pane.querySelector(`[data-aux-pager="${key}:top"]`)?.scrollIntoView({block:'start',behavior:'instant'})}
 function validateListPage(data,label){if(!Array.isArray(data?.items)||!Number.isSafeInteger(data.total)||data.total<0||!Number.isSafeInteger(data.page)||data.page<1||!Number.isSafeInteger(data.page_size)||data.page_size<1||data.page_size>100||data.items.length>data.page_size||data.items.length>data.total)throw Error(label+'分页返回格式无效')}

 function closeDetail(){abort('read:reviews');abort('write:reviews');state.aux.reviews=auxSlot();state.writing.reviews=false;state.reviewDraft={note:'',status:'open'};state.reviewOperation=null;abort('detail');state.selected=null;state.related=null;state.detailError='';state.detailBusy=false}
 async function loadPage(filters=state.filters,page=1,snapshot,position=false){if(!current()||!canRead)return;closeDetail();abort('export');abort('archive-export');archiveState.exporting=false;archiveState.summary=null;archiveState.exportError='';state.exporting=false;const c=start('page');state.filters={...filters};state.page=page;state.result=null;state.error='';state.busy=true;transient.show('');render();try{const data=await request('query',{action:'page',filters:{...filters},page,page_size:20,...(snapshot?{snapshot}:{})},c);if(!live('page',c))return;if(!Array.isArray(data?.items)||!Number.isFinite(data.total))throw Error('审计服务返回格式无效');state.result=data;state.page=data.page||page}catch(e){if(live('page',c)){state.result=null;state.error=message(e)}}finally{if(live('page',c)){state.busy=false;render();if(position)pane.querySelector('.s-audit-filters')?.scrollIntoView({block:'start',behavior:'instant'})}}}
 async function detail(eventId){if(!current())return;closeDetail();const c=start('detail');state.selected=null;state.related=null;state.detailError='';state.detailBusy=true;state.detailTab='process';render();try{const row=await request('query',{action:'detail',event_id:eventId},c);if(!live('detail',c))return;if(!row?.event_id)throw Error('审计详情格式无效');state.selected=row;if(row.operation_id){const related=await request('query',{action:'page',filters:{operation_id:row.operation_id},page:1,page_size:20},c);if(!live('detail',c))return;if(!Array.isArray(related?.items))throw Error('关联过程格式无效');state.related=related}}catch(e){if(live('detail',c)){state.selected=null;state.related=null;state.detailError=message(e)}}finally{if(live('detail',c)){state.detailBusy=false;render()}}}
 function downloadBlob(blob,filename,key,c){if(!live(key,c))return false;const url=URL.createObjectURL(blob);urls.add(url);if(!live(key,c)){URL.revokeObjectURL(url);urls.delete(url);return false}const link=doc.createElement('a');link.href=url;link.download=filename;root.append(link);const valid=live(key,c);if(valid)link.click();link.remove();const timer=setTimeout(()=>{URL.revokeObjectURL(url);urls.delete(url);urlTimers.delete(timer)},1000);urlTimers.add(timer);return valid}
 async function exportCsv(){if(!current()||!canExport||!state.result||state.busy||state.exporting)return;const c=start('export'),snapshot=state.result.snapshot,filters={...state.filters};state.exporting=true;state.error='';transient.show('');render();try{const data=await request('invoke',{action:'export',filters,snapshot},c);if(!live('export',c))return;if(typeof data?.content!=='string')throw Error('审计导出格式无效');if(!live('export',c))return;const blob=new Blob([data.content],{type:'text/csv;charset=utf-8'});if(downloadBlob(blob,'security-audit.csv','export',c)&&live('export',c))transient.show(`文件已交给浏览器下载；包含当前快照的全部 ${data.count??'匹配'} 条记录。`)}catch(e){if(live('export',c)){state.result=null;closeDetail();state.error=message(e)}}finally{if(live('export',c)){state.exporting=false;render()}}}
 const archiveBytes=8*1024*1024,archiveEvents=10000,digestPattern=/^[0-9a-f]{64}$/;
 function archiveError(error){const text=message(error),labels={checkpoint_mismatch:'给定比较摘要与归档不匹配，核验未通过。',audit_archive_integrity_failed:'归档内容或摘要链不一致，核验未通过。',audit_archive_too_large_narrow_filters:'归档超过 10000 条事件或 8 MiB，请缩小审计筛选后重试。',audit_archive_limit_or_format:'归档格式或数量不符合要求（最多 10000 条、8 MiB）。',invalid_checkpoint_digest:'比较 SHA-256 必须为 64 位十六进制摘要。',invalid_audit_archive:'归档格式无效。',invalid_audit_archive_event:'归档事件格式无效。',invalid_audit_archive_scope:'归档范围无效。',audit_archive_scope_denied:'当前账号无权核验此归档范围。',audit_archive_scope_changed:'审计范围已改变，请重新查询并导出。'};return Object.entries(labels).find(([code])=>text.includes(code))?.[1]||text}
 function validateArchive(archive){if(!archive||typeof archive!=='object'||Array.isArray(archive)||archive.schema_version!==1||!Array.isArray(archive.entries)||!Number.isSafeInteger(archive.event_count)||archive.event_count<0)throw Error('归档格式无效。');if(archive.event_count>archiveEvents||archive.entries.length>archiveEvents)throw Error('归档最多允许 10000 条事件，请缩小审计筛选。');if(archive.entries.length!==archive.event_count)throw Error('归档事件数量与内容不一致。')}
 async function exportArchive(){if(!current()||!canExport||!state.result||state.busy||archiveState.exporting)return;archiveState.summary=null;archiveState.exportError='';if(state.result.total>archiveEvents){archiveState.exportError='归档最多允许 10000 条事件，请缩小审计筛选。';render();return}const c=start('archive-export'),filters={...state.filters},snapshot=state.result.snapshot;archiveState.exporting=true;render();try{const data=await request('invoke',{action:'export_archive',filters,snapshot},c);if(!live('archive-export',c))return;validateArchive(data?.archive);if(!digestPattern.test(data.digest)||data.count!==data.archive.event_count||data.proof!=='self_consistent'||data.checkpoint_custody!=='external_required')throw Error('归档导出回执格式无效。');const text=JSON.stringify(data.archive);if(!live('archive-export',c))return;const blob=new Blob([text],{type:'application/json;charset=utf-8'});if(blob.size>archiveBytes)throw Error('归档超过 8 MiB，请缩小审计筛选后重试。');if(downloadBlob(blob,'security-audit-archive.json','archive-export',c)&&live('archive-export',c)){archiveState.summary={digest:data.digest,count:data.count};transient.show('归档 JSON 已交给浏览器下载；请将 SHA-256 另行保管。')}}catch(e){if(live('archive-export',c)){archiveState.summary=null;archiveState.exportError=archiveError(e)}}finally{if(live('archive-export',c)){archiveState.exporting=false;render()}}}
 async function copyArchiveDigest(){if(!current()||!archiveState.summary)return;const digest=archiveState.summary.digest,c=start('archive-copy');try{if(typeof navigator.clipboard?.writeText!=='function')throw Error('浏览器未开放复制，请选中摘要手动复制。');if(!live('archive-copy',c))return;await navigator.clipboard.writeText(digest);if(live('archive-copy',c))transient.show('SHA-256 已复制，请另行保管。')}catch(e){if(live('archive-copy',c))transient.show(message(e),true)}}
 async function verifyArchive(){if(!current()||!canRead||!archiveState.file||archiveState.verifying)return;const c=start('archive-verify'),file=archiveState.file,expected=archiveState.expectedDigest.trim().toLowerCase();archiveState.result=null;archiveState.verifyError='';archiveState.verifying=true;render();try{if(file.size>archiveBytes)throw Error('文件超过 8 MiB，请选择更小的归档。');if(expected&&!digestPattern.test(expected))throw Error('比较 SHA-256 必须为 64 位十六进制摘要。');const text=await file.text();if(!live('archive-verify',c))return;let archive;try{archive=JSON.parse(text)}catch{throw Error('所选文件不是有效的 JSON。')}validateArchive(archive);if(!live('archive-verify',c))return;const data=await request('invoke',{action:'verify_archive',archive,...(expected?{expected_digest:expected}:{})},c);if(!live('archive-verify',c))return;if(!Number.isSafeInteger(data?.event_count)||data.event_count<0||data.event_count>archiveEvents||!digestPattern.test(data.digest)||!['self_consistent','supplied_digest_matched'].includes(data.proof)||data.checkpoint_custody!=='unverified'||data.imported!==false||data.event_count!==archive.event_count||(expected&&(data.digest!==expected||data.proof!=='supplied_digest_matched'))||(!expected&&data.proof!=='self_consistent'))throw Error('归档核验回执格式无效。');archiveState.result={event_count:data.event_count,digest:data.digest,proof:data.proof}}catch(e){if(live('archive-verify',c)){archiveState.result=null;archiveState.verifyError=archiveError(e)}}finally{if(live('archive-verify',c)){archiveState.verifying=false;render()}}}
 function archiveMarkup(){const a=archiveState;return `<section class="s-archive s-setting-group" aria-label="归档导出与核验"><h3>归档导出与核验</h3><p>导出沿用审计记录页已查询的筛选与快照，包含全部匹配记录。上限 10000 条事件、8 MiB；超界明确失败，不截断、不删除日志。</p><div class="s-archive-scope"><span>${esc(recordCount())} · ${state.result?'已取得查询快照':'请先查询审计记录'}</span>${btn('调整审计筛选','archive-filters')}</div><div class="s-doc-actions">${btn(a.exporting?'正在生成归档…':'导出当前筛选归档 JSON','archive-export',!canExport||!state.result||state.busy||a.exporting?'disabled':'','s-primary')}</div>${!canExport?'<p class="s-muted">归档导出需要显式审计导出权限。</p>':''}${a.exportError?'<p class="s-error" role="alert">'+esc(a.exportError)+'</p>':''}${a.summary?`<div class="s-archive-export"><p>已导出 ${esc(a.summary.count)} 条事件 · 本包摘要已生成。请将摘要与归档分开保管。</p><label>本次归档 SHA-256<input readonly aria-label="本次归档 SHA-256" value="${esc(a.summary.digest)}"></label>${btn('复制归档 SHA-256','archive-copy')}</div>`:''}<div class="s-archive-local"><h3>核验已有归档</h3><label>选择本地归档 JSON<span data-archive-file-slot></span></label><p class="s-muted">${a.file?esc(a.file.name)+' · '+esc(a.file.size)+' 字节':'尚未选择文件'}</p><label>另行提供的比较 SHA-256（可选）<input type="text" data-archive-digest aria-label="另行提供的比较 SHA-256（可选）" maxlength="64" autocomplete="off" spellcheck="false" value="${esc(a.expectedDigest)}" ${a.verifying?'disabled':''}></label><p class="s-muted">所选内容仅提交当前插件作一次核验，不调用外部云服务、不保存归档内容、不导入记录。比较摘要由你另行提供；留空仅检查本包自洽。</p>${btn(a.verifying?'正在核验…':'核验本地归档','archive-verify',!a.file||a.file.size>archiveBytes||a.verifying?'disabled':'','s-primary')}${a.verifyError?'<p class="s-error" role="alert">'+esc(a.verifyError)+'</p>':''}${a.result?`<div class="s-archive-verification" role="status"><strong>${a.result.proof==='supplied_digest_matched'?'与给定摘要匹配':'本包自洽'}</strong><p>${esc(a.result.event_count)} 条事件 · 未导入</p><code>${esc(a.result.digest)}</code><p>保管可信性未验证。与给定摘要匹配不证明摘要保管可信；仍需独立的外部保管依据。</p></div>`:''}</div></section>`}

 function apply(){if(!current())return;try{const filters={};for(const [key,value]of Object.entries(state.draft)){if(!value)continue;filters[key]=value}for(const key of ['from','to'])if(filters[key]){const d=new Date(filters[key]+(key==='from'?'T00:00:00':'T23:59:59.999'));if(!Number.isFinite(d.getTime()))throw Error('日期无效');filters[key]=d.toISOString()}if(filters.from&&filters.to&&filters.from>filters.to)throw Error('开始日期不能晚于结束日期');loadPage(filters)}catch(e){state.error=message(e);state.result=null;closeDetail();render()}}
 function showPanel(title,body){state.panel={title,body};state.pack=false;render()}
 function switchTab(tab){if(tab==='policies'&&!front){state.mode='policies';tab='materials'}if(!visibleTabs.some(([key])=>key===tab))return;state.tab=tab;state.panel=null;state.pack=false;transient.show('');render();loadForTab()}

 const planningFields={retention_days:['日志保留规划（天）','天'],capacity_mb:['审计容量规划（MB）','MB'],login_window_minutes:['登录失败窗口规划（分钟）','分钟'],login_attempts:['登录失败次数规划','次']};
 const reviewLabels={open:'待处理',follow_up:'待跟进',reviewed:'已复核'};
 function auxFeedback(key,label){const slot=state.aux[key];return `${slot.busy?'<p class="s-muted" role="status">正在读取'+label+'…</p>':''}${slot.error?'<div class="s-error" role="alert">'+esc(slot.error)+'</div>':''}`}
 async function readAux(key,payload,accept){if(!current()||!canRead)return false;const slot=state.aux[key],c=start('read:'+key);slot.data=null;slot.busy=true;slot.error='';slot.loaded=true;slot.page=payload.page||1;render();let ok=false;try{const data=await request('query',payload,c);if(!live('read:'+key,c))return false;accept(data);slot.data=data;slot.everLoaded=true;ok=true}catch(e){if(live('read:'+key,c)){slot.data=null;slot.error=message(e)}}finally{if(live('read:'+key,c)){slot.busy=false;render()}}return ok}
 const loadPolicies=()=>readAux('policies',{action:'policies'},data=>{if(data?.state!=='draft_only'||!Number.isInteger(data.revision)||!data.settings)throw Error('策略草稿返回格式无效');if(!state.policyDirty)state.policyDraft=Object.fromEntries(Object.keys(planningFields).map(key=>[key,data.settings[key]??'']))});
 const loadReviews=(page=1)=>{const event_id=state.selected?.event_id;if(!event_id)return Promise.resolve(false);return readAux('reviews',{action:'reviews',event_id,page,page_size:20},data=>{validateListPage(data,'复核记录');if(data.items.some(row=>row.event_id!==event_id))throw Error('复核记录返回格式无效')})};
 const loadChecks=(page=1)=>readAux('checks',{action:'checks',page,page_size:20},data=>validateListPage(data,'检查记录'));
 const loadMaterials=(page=1)=>readAux('materials',{action:'materials',page,page_size:20},data=>{validateListPage(data,'材料引用');if(!Array.isArray(data.templates))throw Error('材料记录返回格式无效');state.materialTemplates=data.templates.map(t=>({...t}));if(!state.materialDraft.kind&&data.templates[0])state.materialDraft.kind=data.templates[0].kind});
 function loadForTab(){if((state.tab==='policies'||state.tab==='materials'&&state.mode==='policies')&&!state.aux.policies.loaded&&!state.aux.policies.busy)loadPolicies();if(state.tab==='materials'){if(!state.aux.checks.loaded&&!state.aux.checks.busy)loadChecks();if(!state.aux.materials.loaded&&!state.aux.materials.busy)loadMaterials()}}
 async function writeAux(key,payload,accept,readBack,text){if(!current()||state.writing[key])return;const slot=state.aux[key],c=start('write:'+key);state.writing[key]=true;slot.error='';render();try{const data=await request('invoke',payload,c);if(!live('write:'+key,c))return;accept(data);const read=await readBack();if(live('write:'+key,c))transient.show(read?text:'已提交；读回失败，请重新读取记录。',!read)}catch(e){if(live('write:'+key,c)){slot.data=null;slot.error=message(e)}}finally{if(live('write:'+key,c)){state.writing[key]=false;render()}}}
 function savePolicy(){if(!canManage||!state.aux.policies.data||state.writing.policies)return;try{const settings={};for(const key of Object.keys(planningFields)){const value=state.policyDraft[key];if(value===''||value===null||value===undefined)settings[key]=null;else{const number=Number(value);if(!Number.isSafeInteger(number)||number<=0)throw Error(planningFields[key][0]+'必须是正整数或留空');settings[key]=number}}writeAux('policies',{action:'save_policy',expected_revision:state.aux.policies.data.revision,settings},data=>{if(data?.state!=='draft_only'||!Number.isInteger(data.revision))throw Error('策略提交回执无效');state.policyDirty=false},loadPolicies,'策略草稿已保存并读回；尚未生效。')}catch(e){state.aux.policies.error=message(e);render()}}
 function appendReview(){if(!canReview||!state.selected||state.writing.reviews)return;const note=state.reviewDraft.note.trim();if(!note){state.aux.reviews.error='请写清核对依据或下一步，不能只改状态。';render();return}state.reviewOperation??=globalThis.crypto?.randomUUID?.()||('review-'+Date.now()+'-'+Math.random().toString(36).slice(2));const event_id=state.selected.event_id;writeAux('reviews',{action:'append_review',event_id,operation_id:state.reviewOperation,note,status:state.reviewDraft.status},data=>{if(!data?.id||data.event_id!==event_id)throw Error('复核提交回执无效');state.reviewDraft={note:'',status:'open'};state.reviewOperation=null},loadReviews,'复核已追加并读回；原操作结果未修改。')}
 function runChecks(){if(!canManage)return;writeAux('checks',{action:'run_checks'},data=>{if(!data?.id||!data.checks)throw Error('检查执行回执无效')},loadChecks,'本插件检查回执已读回；客户现场项仍未验证。')}
 function addMaterial(){if(!canManage||state.writing.materials)return;const payload={action:'add_material'};for(const key of ['kind','version','reference','note']){payload[key]=state.materialDraft[key].trim();if(!payload[key]){state.aux.materials.error='请填写材料分类、版本、引用和说明。';render();return}}writeAux('materials',payload,data=>{if(!data?.id||data.state!=='unverified')throw Error('材料提交回执无效');state.materialDraft={kind:payload.kind,version:'',reference:'',note:''}},loadMaterials,'材料引用已追加并读回；仍为未验证。')}
 function planningControl(key){const slot=state.aux.policies,[label,unit]=planningFields[key],value=state.policyDraft[key]??'';if(!slot.everLoaded)return '<div class="s-fixed">规划草稿尚未读回；不应用原型示例值。</div>';if(!canManage){const stored=slot.data?.settings?.[key];return '<div class="s-fixed">'+(slot.data?(stored===null||stored===undefined?'未设置规划':esc(stored)+' '+unit+' · 规划草稿未生效'):'草稿未读回')+'</div>'}return `<label class="s-planning-label">${label}<input type="number" min="1" step="1" inputmode="numeric" data-policy-field="${key}" aria-label="${label}" value="${esc(value)}" ${slot.busy||state.writing.policies?'disabled':''}></label>`}
 function policyControl(field){if(field.id==='login_failure')return '<div class="s-planning-pair">'+planningControl('login_window_minutes')+planningControl('login_attempts')+'</div>';const key={retention_months:'retention_days',capacity:'capacity_mb'}[field.id];if(key)return planningControl(key);return '<div class="s-fixed">'+esc(verifiedPolicy[field.id]||'当前值未核实；本页未提供此项配置写入')+'</div>'}
 function policyFooter(){const slot=state.aux.policies;return auxFeedback('policies','策略草稿')+`<div class="s-inline-note"><span>草稿版本：${slot.data?esc(slot.data.revision):'未读回'}</span><p>保障基线：${esc(slot.data?.baseline?.version||'未读回')}。四项仅为规划草稿；不修改保障基线，不自动启用期限、容量或登录限制。</p></div><div class="s-bottom">${btn('重新读取草稿','policy-reload',slot.busy||state.writing.policies?'disabled':'')}${canManage?btn(state.writing.policies?'正在保存…':'保存草稿','policy-save',!slot.data||slot.busy||state.writing.policies?'disabled':'','s-primary'):'<span class="s-muted">保存需要显式审计管理权限。</span>'}</div>`}
 function policyPreview(){const slot=state.aux.policies;return '<p>仅预览四项规划字段，不激活策略或改变保障基线。</p><div class="s-table-wrap">'+table(['规划字段','已保存草稿','当前输入'],Object.entries(planningFields).map(([key,[label,unit]])=>[esc(label),!slot.data?'未读回':slot.data.settings?.[key]===null||slot.data.settings?.[key]===undefined?'未设置':esc(slot.data.settings[key])+' '+unit,state.policyDraft[key]===''||state.policyDraft[key]===null||state.policyDraft[key]===undefined?'未设置':esc(state.policyDraft[key])+' '+unit]))+'</div>'+note('草稿保存不构成生效或现场验收；实际阈值仍需批准与消费者验证。')}
 function reviewMarkup(){const slot=state.aux.reviews,rows=slot.data?.items;return note('复核只追加说明和处理状态，不删除日志、不把失败改成成功。原操作结果保持不变。')+auxFeedback('reviews','复核记录')+`<div class="s-doc-actions">${btn('重新读取复核','review-reload',slot.busy||state.writing.reviews?'disabled':'')}</div>${auxPager('reviews','top')}<div class="s-review-list">${rows?rows.length?'<ul class="s-timeline">'+rows.map(row=>'<li>'+esc(fmt(row.created_at))+' · '+esc(row.actor?.account_id||'操作者未记录')+' · '+esc(reviewLabels[row.status]||'状态未确认')+'<p>'+esc(row.note)+'</p></li>').join('')+'</ul>':'<p class="s-muted">尚无复核记录。</p>':!slot.busy&&!slot.error?'<p class="s-muted">复核记录尚未读取。</p>':''}</div>${auxPager('reviews','bottom')}${canReview?`<div class="s-audit-review-form"><label>复核意见<textarea data-review-field="note" aria-label="复核意见" rows="3" placeholder="写清核对了什么、下一步及证据位置" ${state.writing.reviews?'disabled':''}>${esc(state.reviewDraft.note)}</textarea></label><label>处理状态<select data-review-field="status" aria-label="处理状态" ${state.writing.reviews?'disabled':''}>${Object.entries(reviewLabels).map(([value,label])=>'<option value="'+value+'" '+(state.reviewDraft.status===value?'selected':'')+'>'+label+'</option>').join('')}</select></label>${btn(state.writing.reviews?'正在追加…':'追加复核记录','review-add',state.writing.reviews?'disabled':'','s-primary')}</div>`:'<p class="s-muted">追加复核需要显式审计复核权限。</p>'}`}
 function checksMarkup(){const slot=state.aux.checks,labels={storage:'本插件存储提交',baseline_definition:'保障基线定义',baseline_version:'保障基线版本',runtime_enforcement:'运行控制生效',customer_network:'客户网络',customer_retention:'客户日志保留',notification_delivery:'通知送达',backup_restore:'备份恢复'};return box('本插件检查记录',note('本次只实测本插件存储提交；基线定义、基线版本、平台运行控制及客户现场项仍未验证。')+auxFeedback('checks','检查回执')+`<div class="s-doc-actions">${btn('重新读取检查','checks-reload',slot.busy||state.writing.checks?'disabled':'')}${canManage?btn(state.writing.checks?'正在检查…':'执行本插件检查','checks-run',slot.busy||state.writing.checks?'disabled':'','s-primary'):''}</div>${auxPager('checks','top')}<div class="s-check-runs">${slot.data?slot.data.items.length?slot.data.items.map(run=>`<div class="s-check-run"><h3>${esc(run.id)}</h3><p class="s-muted">${run.environment==='local_development'?'本地开发环境':esc(run.environment||'环境未记录')} · 插件 ${esc(run.plugin_version&&run.plugin_version!=='unverified'?run.plugin_version:'版本未验证')} · ${esc(fmt(run.created_at))} · ${esc(run.actor?.account_id||'操作者未记录')}</p><div class="s-table-wrap">${table(['检查内容','本次结果'],Object.entries(run.checks||{}).map(([key,value])=>[esc(labels[key]||key),status(key==='storage'?value==='passed'?'本机通过':value==='failed'?'失败':'未验证':'未验证',key==='storage'&&value==='passed'?'ok':key==='storage'&&value==='failed'?'bad':'wait')]))}</div></div>`).join(''):'<p class="s-muted">尚无本插件检查回执。</p>':''}</div>${auxPager('checks','bottom')}`,'','s-live-section')}
 function materialReferences(){const slot=state.aux.materials,templates=slot.data?.templates||state.materialTemplates,draft=state.materialDraft,label=kind=>templates.find(t=>t.kind===kind)?.label||kind;return box('材料引用记录',note('只追加版本与材料引用；引用未验证，不自动认定合规、认证或客户现场通过。')+auxFeedback('materials','材料引用')+`<div class="s-doc-actions">${btn('重新读取材料','materials-reload',slot.busy||state.writing.materials?'disabled':'')}</div>${auxPager('materials','top')}<div class="s-material-references s-table-wrap">${slot.data?slot.data.items.length?table(['材料 / 版本','引用 / 说明','状态 / 操作者'],slot.data.items.map(row=>[esc(label(row.kind))+'<p>'+esc(row.version)+'</p>',esc(row.reference)+'<p>'+esc(row.note)+'</p>',status('未验证')+'<p>'+esc(row.actor?.account_id||'操作者未记录')+' · '+esc(fmt(row.created_at))+'</p>'])):'<p class="s-muted">尚无已追加材料引用。</p>':''}</div>${auxPager('materials','bottom')}${canManage&&templates.length?`<div class="s-material-form"><label>材料分类<select data-material-field="kind" aria-label="材料分类" ${state.writing.materials?'disabled':''}>${templates.map(t=>'<option value="'+esc(t.kind)+'" '+(draft.kind===t.kind?'selected':'')+'>'+esc(t.label)+'</option>').join('')}</select></label><label>材料版本<input type="text" data-material-field="version" aria-label="材料版本" value="${esc(draft.version)}" ${state.writing.materials?'disabled':''}></label><label>材料引用<input type="text" data-material-field="reference" aria-label="材料引用" value="${esc(draft.reference)}" ${state.writing.materials?'disabled':''}></label><label>材料说明<textarea rows="2" data-material-field="note" aria-label="材料说明" ${state.writing.materials?'disabled':''}>${esc(draft.note)}</textarea></label>${btn(state.writing.materials?'正在追加…':'新增材料引用','material-add',state.writing.materials||slot.busy||!slot.data?'disabled':'','s-primary')}</div>`:!canManage?'<p class="s-muted">新增引用需要显式审计管理权限。</p>':''}`,'','s-live-section')}
 const recordCount=()=>state.result?`${state.result.total} 条匹配记录`:'尚未取得记录';
 const field=(key,label,type='text')=>`<label>${esc(label)}<input name="${key}" data-filter="${key}" type="${type}" maxlength="160" value="${esc(state.draft[key]||'')}"></label>`;
 function markup(){if(!canRead)return '<p class="s-error" role="alert">当前账号没有审计读取权限。</p>';const key=state.tab;const page=key==='overview'?overview():key==='audit'?audit():key==='sources'?sources():key==='archive'?archiveMarkup():materials();return `${headingProvided?'':`<div class="s-header"><div><h1>${front?'安全与审计':'审计记录'}</h1><p class="s-muted">查看已接收事实；审计接收故障不阻断业务，源站运行状态另行核验。</p></div></div>`}<div class="s-tabs" role="tablist" aria-label="审计管理页面">${visibleTabs.map(([tab,label])=>`<button type="button" role="tab" id="${id}-${tab}-tab" aria-controls="${id}-${tab}" aria-selected="${key===tab}" tabindex="${key===tab?0:-1}" data-tab="${tab}">${label}</button>`).join('')}</div><div class="s-page-body"><div class="s-context"><span>当前租户：${esc(options.identity?.tenant_id||'未核实')}</span><span>账号：${esc(options.identity?.account_id||'未核实')}</span><span>仅展示已授权记录</span></div><section role="tabpanel" id="${id}-${key}" aria-labelledby="${id}-${key}-tab">${page}</section>${state.panel?box(state.panel.title,state.panel.body,btn('收起','close-panel','',''),'s-detail'):''}</div>`}
 function sources(){const rows=state.result?.items||[],times=rows.map(row=>row.received_at).filter(value=>value&&Number.isFinite(new Date(value).getTime())).sort((a,b)=>new Date(b)-new Date(a));return box('接收侧观测',`<p>以下来自当前筛选快照与当前页；不能用于推断全部来源的投递完整性。</p><div class="s-doc-actions">${btn('刷新观测','refresh','','s-primary')}${btn('查看事件记录','archive-filters')}</div>${state.error?`<p class="s-error" role="alert">${esc(state.error)}</p>`:''}<div class="s-table-wrap">${table(['观测项','实际结果'],[['当前查询',state.busy?'正在读取':state.error?'读取失败':state.result?'已读回当前筛选快照':'尚未读取'],['当前页最近接收',times.length?esc(fmt(times[0])):'当前页没有可用接收时间'],['当前页 / 筛选匹配',`${rows.length} 条 / ${state.result?esc(state.result.total):'未读取'} 条`],['来源实例','未提供可信来源实例标识，无法区分来源站点'],['源端运行 / 积压 / 补传','未知；尚无可信公开观测'],['业务影响','审计旁路不阻断业务；源站运行状态未核验']])}</div>${note('发生时间与接收时间分别保存。没有收到新记录不等于没有业务事件，也不能证明来源停机。未提供公开补传能力时不显示重试按钮。')}`)}

 function overview(){const rows=[['账号与权限','每次请求重新检查当前账号与租户；完整部署链仍待核验。','现场待验','identity'],['租户与个人数据隔离','审计服务按可信范围过滤；其他消费者须分别验证。','部分验证','isolation'],['重要操作审计',`查询状态：${state.error?'读取失败':state.busy?'读取中':recordCount()}。登录与审计读取已接入。`,'部分覆盖','audit'],['日志留存与完整性','归档导出与核验已接入；期限、容量及外部保管证据仍待落实。','待建设','retention'],['备份与恢复','复用备份能力；本部署恢复演练证据未绑定。','待演练','backup']];return `<div class="s-grid"><div class="s-stack">${box('安全措施落实情况',rows.map(([title,text,label,key])=>`<div class="s-row"><div><h3>${title}</h3><p>${esc(text)}</p></div><div class="s-right">${status(label)}${btn(key==='audit'?'查看记录':'依据','evidence',`data-key="${key}"`)}</div></div>`).join(''),'<span class="s-muted">从措施看到证据</span>','s-box-compact')}${box('数据在哪里，往哪里去','<div class="s-flow"><div class="s-node"><h3>用户与开发工具</h3><p>可信身份 · 明确授权</p></div><span class="s-arrow">→</span><div class="s-node"><h3>平台与插件</h3><p>资料 · 数据 · 审计</p></div><span class="s-arrow">→</span><div class="s-node"><h3>外部模型与服务</h3><p>发送范围待核实</p></div></div>'+note('私有部署不代表所有数据都不出网。模型、外部服务和远程维护需分别明确。'),btn('展开说明','data-flow'))}</div><div class="s-stack">${box('需要处理','<div class="s-highlight"><h3>统一审计覆盖还不完整</h3><p>继续接入授权变更、敏感数据操作和治理操作。</p></div><ul class="s-list"><li><h3>明确外部模型的数据范围</h3><p>客户确认 · 产品与开发工具分别核对</p></li><li><h3>确认日志期限和存储容量</h3><p>客户与实施方 · 依据适用制度</p></li><li><h3>完成恢复与撤权演练</h3><p>实施方 · 使用临时材料</p></li></ul>'+(front?'':btn('查看要求与证据对照 →','matrix')),status('未闭环'))}${box('管理责任','<ul class="s-list"><li><h3>系统管理</h3><p>运行、升级和备份 · 客户责任人未绑定</p></li><li><h3>安全管理</h3><p>授权与策略 · 客户责任人未绑定</p></li><li><h3>审计检查</h3><p>本租户只读检查，导出单独授权</p></li></ul><p class="s-muted">职责名称不会自动授予权限。</p>',front?'':btn('查看','responsibility'))}</div></div>`}
 function policies(){const data=policySets[state.policy];return `<div class="s-split"><div class="s-policy-nav" aria-label="策略类别">${Object.keys(policySets).map(name=>`<button type="button" data-policy="${esc(name)}" aria-pressed="${state.policy===name}" class="${state.policy===name?'active':''}">${name}</button>`).join('')}</div>${box(state.policy,`<div class="s-policy-intro"><p>${esc(data.intro)}</p><div class="s-policy-meta"><span>范围：本租户</span><span>责任：${esc(data.owner)}</span>${status('具体责任人与生效参数待核实')}</div></div><div class="s-policy-tools">${btn('预览变更与影响','policy-preview')}${btn('变更记录','policy-history')}</div>${data.groups.map(([title,fields])=>`<div class="s-setting-group"><h3>${title}</h3>${fields.map(f=>`<div class="s-setting-row"><div><label>${f.label}</label><p>${f.help}</p></div>${policyControl(f)}</div>`).join('')}</div>`).join('')}<details class="s-policy-advanced" data-ui-key="policy-rules-${esc(state.policy)}"><summary>生效、验证与恢复规则</summary><p>当前只保存规划草稿，不改变已确认的保障基线或实际执行参数。保存与生效分别留证；原型示例阈值没有生效。回退不得恢复已撤销的权限或凭据。</p></details>${policyFooter()}${''}`,status(canManage?'规划草稿 · 未生效':'只读核对'))}</div>`}
 function audit(){const rows=state.result?.items||[];return `<div class="s-audit-banner"><div><h2>已接收的审计记录</h2><p>按当前权限查看操作结果和已有证据；没有收到记录不代表没有发生操作。</p></div>${front?'':`<button type="button" data-action="export" ${!canExport||!state.result||state.busy||state.exporting?'disabled':''} title="${canExport?'导出全部匹配记录':'需要单独授予审计导出权限'}">${state.exporting?'正在生成…':'导出审计记录'}</button>`}</div>${front?'<p class="s-muted">前台仅供查阅，导出及管理请使用后台。</p>':!canExport?'<p class="s-muted">当前只读权限不包含审计导出。</p>':''}<form class="s-audit-filters"><div class="s-toolbar"><input name="q" data-filter="q" aria-label="搜索审计记录" placeholder="账号、工具、对象或事件编号…" maxlength="160" value="${esc(state.draft.q||'')}"><select name="category" data-filter="category" aria-label="事件分类">${categories.map(([value,label])=>`<option value="${value}" ${state.draft.category===value?'selected':''}>${label}</option>`).join('')}</select><select name="outcome" data-filter="outcome" aria-label="操作结果"><option value="">全部结果</option>${Object.entries(outcomes).map(([value,label])=>`<option value="${value}" ${state.draft.outcome===value?'selected':''}>${label}</option>`).join('')}</select><button type="button" data-action="more" aria-expanded="${state.more}">更多筛选</button><button type="submit" class="s-primary">查询</button></div><div ${state.more?'':'hidden'} class="s-audit-filter-grid">${field('from','开始日期','date')}${field('to','结束日期','date')}${field('tool','使用工具编号')}${field('conversation','关联会话编号')}${field('account_id','账号编号')}${field('operation_id','业务操作编号')}<label>处理状态筛选<select disabled><option>按事件详情查看复核</option></select></label>${btn('清除筛选','clear')}</div></form><div class="s-audit-quick" aria-label="快速筛选">${[['','全部记录'],['denied','被拒绝'],['unknown','结果未确认']].map(([key,label])=>`<button type="button" data-quick="${key}" class="${(state.filters.outcome||'')===key?'active':''}">${label}</button>`).join('')}<button disabled title="复核状态筛选接口尚未提供">待跟进</button><span class="s-muted">${recordCount()}</span>${btn('刷新记录','refresh','','')}</div>${state.error?`<div class="s-error" role="alert">${esc(state.error)} ${btn('重新读取','refresh')}</div>`:''}<div class="s-pagination-slot" data-pager="top"></div><div class="s-record-layout"><div class="s-record-list"><div class="s-box s-table-wrap" aria-busy="${state.busy}"><table class="s-audit-table"><thead><tr><th>发生时间 / 事件</th><th>人员与工具</th><th>操作与对象</th><th>结果 / 处理</th><th>操作</th></tr></thead><tbody>${rows.map(row=>`<tr class="${state.selected?.event_id===row.event_id?'s-audit-selected':''}"><td>${esc(fmt(row.occurred_at))}<p class="s-muted">${esc(row.event_id)}</p><p class="s-muted">来源实例未提供</p></td><td>${esc(row.actor_kind==='platform_system'?'系统处理':row.account_id||'匿名尝试')}<p class="s-muted">${esc(row.tool||'工具未记录')} / ${esc(row.client_id||'客户端未记录')}</p></td><td>${esc(actionLabel(row.action))}<p class="s-muted">${esc(row.object_id||'对象未记录')}</p></td><td>${status(outcomes[row.outcome]||'结果未确认',row.outcome==='success'?'ok':row.outcome==='failed'?'bad':'wait')}${row.proof_source==='provider_transaction_recovered'?'<p class="s-muted">事后核验</p>':''}<p class="s-muted">${row.outcome==='unknown'?'需核对最终结果':'详情中查看复核'}</p></td><td>${btn('查看过程','detail',`data-event="${esc(row.event_id)}"`)}</td></tr>`).join('')}</tbody></table>${state.busy?'<p class="s-body s-muted" role="status">正在读取审计记录…</p>':!state.error&&state.result?.total===0?'<p class="s-body s-muted">没有符合筛选条件的记录。</p>':''}</div><div class="s-pagination-slot" data-pager="bottom"></div></div>${detailMarkup()||'<aside class="s-detail-placeholder">选择记录查看发生与接收时间、关联过程和复核。</aside>'}</div><div class="s-footer"><span>固定查询快照；新记录和补投在刷新后显示</span>${btn('记录范围与完整性','scope')}</div>${note('只展示安全元信息。没有完成回执的结果保持未确认；查询和导出也留痕。')}`}
 function materials(){let body='';if(state.mode==='policies')body=policies();if(state.mode==='overview')body=overview();if(state.mode==='plans')body=`<div class="s-materials">${plans.map(plan=>box(plan.name,`<p>${plan.scope}</p><p class="s-muted">拟责任：${plan.owner} · ${plan.time}</p><div class="s-doc-actions">${btn('展开检查清单','plan',`data-key="${plan.id}"`)}<span>${plan.items.length} 项 · 无已绑定记录</span></div>`,status('未执行'))).join('')}</div>`;if(state.mode==='issues')body=box('问题整改','<p>问题记录服务尚未接入，无法读取本部署实际问题；不能据此认定没有问题。</p><p class="s-muted">正式记录应保留原问题、责任人、时点、整改证据及复验。客户网络、外发范围、归档恢复需分别核实。</p>');if(state.mode==='documents')body=`<div class="s-materials">${documents.map(doc=>`<div class="s-box s-document"><div class="s-doc-text"><h3>${doc[1]}</h3><p>${doc[2]}</p>${status('材料结构 · 实际证据未绑定')}<p class="s-muted">未出具正式交付件</p><div class="s-doc-actions">${btn('内容与缺项','document',`data-key="${doc[0]}"`)}</div></div></div>`).join('')}</div>`;if(state.mode==='matrix')body=`<div class="s-box s-table-wrap">${table(['安全要求','拟责任方','怎么检查','证据与缺口'],matrix.map(row=>row.map(esc)))}</div>`;return `<div class="s-toolbar"><div class="s-grow"><h2>检查与材料</h2><p class="s-muted">检查有依据，整改有复验，交付有版本。</p></div>${btn('预览交付包','pack','','s-primary')}</div>${note('检查模板与材料结构；尚未绑定本部署检查证据、责任人与客户确认。')}<div class="s-material-nav">${[['plans','检查计划'],['issues','问题整改'],['documents','证据材料'],['matrix','要求对照'],['policies','规划草稿'],['overview','原安全说明']].map(([key,label])=>`<button type="button" data-mode="${key}" class="${state.mode===key?'active':''}" aria-pressed="${state.mode===key}">${label}</button>`).join('')}</div>${body}${state.mode==='plans'?checksMarkup():state.mode==='documents'?materialReferences():''}${state.pack?box('交付包 · 准备情况',`<div class="s-detail-grid"><div><span>部署 / 版本</span>实际部署及受测版本尚未绑定</div><div><span>报告性质</span>材料准备摘要，非正式测评</div></div><div class="s-table-wrap">${table(['纳入','材料','当前阶段'],documents.map(doc=>[`<input type="checkbox" data-pack="${doc[0]}" aria-label="纳入${doc[1]}" ${state.selection.has(doc[0])?'checked':''}>`,esc(doc[1]),'结构已列 · 证据未绑定']))}</div><p>仍缺实际版本、检查证据、整改复验、适用要求与客户确认。</p><button type="button" data-action="summary" ${state.selection.size?'':'disabled'}>生成所选材料摘要</button>`):''}`}
 function detailMarkup(){const row=state.selected;if(!row&&!state.detailBusy&&!state.detailError)return '';let body=state.detailBusy?'<p role="status">正在读取详情与关联过程…</p>':'';if(state.detailError)body+=`<div class="s-error" role="alert">${esc(state.detailError)}</div>`;if(row){const cells=[['来源实例','未提供可信实例标识；不链接本台同名对象'],['时间 / 可信身份',`${fmt(row.occurred_at)} / ${row.tenant_id||'匿名未归属'} / ${row.actor_kind==='platform_system'?'系统处理':row.account_id||'匿名尝试'}`],['工具 / 客户端 / 会话',`${row.tool||'未记录'} / ${row.client_id||'未记录'} / ${row.conversation||'未记录'}`],['对象 / 插件',`${row.object_id||'未记录'} / ${row.plugin||'未记录'}`],...(row.subject_account_id?[['被操作账号',row.subject_account_id]]:[]),['前后版本',`${row.before_version||'未记录'} → ${row.after_version||'未记录'}`],['请求 / 业务操作编号',`${row.request_id||'未记录'} / ${row.operation_id||'未记录'}`],['接收时间 / 原因码',`${fmt(row.received_at)} / ${row.reason_code||'无原因码'}`],...(row.proof_source==='provider_transaction_recovered'?[['证明来源 / 核验时间',`插件事务事实 · 事后核验 / ${row.verified_at?fmt(row.verified_at):'核验时间未记录'}`]]:[])];body+=`<div class="s-audit-detail-head">${status(outcomes[row.outcome]||'结果未确认')}<span>原操作结果不可修改</span>${row.conversation?btn('查看同一会话','same-conversation'):''}</div><div class="s-audit-detail-grid">${cells.map(([label,value])=>`<div><span>${label}</span>${esc(value)}</div>`).join('')}</div><div class="s-audit-detail-tabs">${[['process','关联过程'],['review','复核与处理'],['evidence','记录依据']].map(([key,label])=>`<button type="button" data-detail-tab="${key}" class="${state.detailTab===key?'active':''}">${label}</button>`).join('')}</div>`;if(state.detailTab==='process')body+=`<ul class="s-timeline">${(state.related?.items||[row]).map(r=>`<li><span>${esc(fmt(r.occurred_at))}</span>　<strong>${esc(actionLabel(r.action))}</strong><p>${esc(r.phase==='started'?'开始':outcomes[r.outcome]||'结果未确认')} · ${esc(r.event_id)}</p></li>`).join('')}</ul>${state.related?.total>20?btn(`查看全部 ${state.related.total} 条关联记录`,'same-operation','',''):''}<p class="s-muted">仅显示已记录且获权的环节；缺少环节不补造。开始事件不代表成功。</p>${/^file\.(download_|open_)/.test(row.action||'')?'<p class="s-muted">这是服务器的发送记录，不能据此确认对方已经收到或保存文件。</p>':''}`;else if(state.detailTab==='review')body+=reviewMarkup();else body+=`<div class="s-detail-grid"><div><span>接收序号</span>${esc(row.seq)}</div><div><span>来源</span>${row.proof_source==='provider_transaction_recovered'?'插件事务事实 · 事后核验':'当前服务端结构化记录'}</div><div><span>完整性与归档</span>日志与归档页可独立核验归档；本条在线记录未绑定外部保管证明</div><div><span>保留内容</span>必要元信息；无业务原件或凭据</div></div>`}return box('事件详情'+(row?' · '+row.event_id:''),body,btn('收起详情','close-detail','',''),'s-detail')}
 function input(event){if(!current())return;const target=event.target;if(target===archiveFileInput){if(event.type!=='change')return;abort('archive-verify');archiveState.verifying=false;archiveState.result=null;archiveState.file=target.files?.[0]||null;archiveState.verifyError=archiveState.file?.size>archiveBytes?'文件超过 8 MiB，请选择更小的归档。':'';render();return}if(Object.hasOwn(target.dataset,'archiveDigest')){abort('archive-verify');archiveState.verifying=false;archiveState.result=null;archiveState.expectedDigest=target.value;const old=pane.querySelector('.s-archive-verification');old?.remove();return}if(target.dataset.policyField){state.policyDraft[target.dataset.policyField]=target.value;state.policyDirty=true}if(target.dataset.reviewField){if(state.reviewDraft[target.dataset.reviewField]!==target.value)state.reviewOperation=null;state.reviewDraft[target.dataset.reviewField]=target.value}if(target.dataset.materialField)state.materialDraft[target.dataset.materialField]=target.value;if(target.dataset.filter)state.draft[target.dataset.filter]=target.value;if(target.dataset.pack){if(target.checked)state.selection.add(target.dataset.pack);else state.selection.delete(target.dataset.pack);const summary=pane.querySelector('[data-action="summary"]');if(summary)summary.disabled=!state.selection.size}}
 function click(event){if(!current())return;const b=event.target.closest('button');if(!b||!pane.contains(b)||b.disabled)return;if(b.dataset.tab){switchTab(b.dataset.tab);return}if(b.dataset.policy){state.policy=b.dataset.policy;state.panel=null;render();return}if(b.dataset.mode){state.mode=b.dataset.mode;state.panel=null;state.pack=false;render();loadForTab();return}if(Object.hasOwn(b.dataset,'quick')){state.draft.outcome=b.dataset.quick;loadPage({...state.filters,outcome:b.dataset.quick});return}if(b.dataset.detailTab){state.detailTab=b.dataset.detailTab;render();if(state.detailTab==='review'&&!state.aux.reviews.loaded&&!state.aux.reviews.busy)loadReviews();return}
 const action=b.dataset.action;switch(action){case 'archive-export':exportArchive();break;case 'archive-copy':copyArchiveDigest();break;case 'archive-verify':verifyArchive();break;case 'archive-filters':switchTab('audit');break;case 'policy-reload':loadPolicies();break;case 'policy-save':savePolicy();break;case 'review-reload':loadReviews(state.aux.reviews.page);break;case 'review-add':appendReview();break;case 'checks-reload':loadChecks(state.aux.checks.page);break;case 'checks-run':runChecks();break;case 'materials-reload':loadMaterials(state.aux.materials.page);break;case 'material-add':addMaterial();break;case 'materials':switchTab('materials');break;case 'more':state.more=!state.more;const grid=pane.querySelector('.s-audit-filter-grid');grid.hidden=!state.more;b.setAttribute('aria-expanded',String(state.more));break;case 'clear':state.draft={};loadPage({});break;case 'refresh':loadPage(state.filters);break;case 'export':exportCsv();break;case 'detail':detail(b.dataset.event);break;case 'close-detail':closeDetail();render();break;case 'same-conversation':{const conversation=state.selected?.conversation;if(conversation){state.draft={conversation};state.more=true;loadPage({conversation})}break}case 'same-operation':{const operation_id=state.selected?.operation_id;if(operation_id){state.draft={operation_id};state.more=true;loadPage({operation_id})}break}case 'close-panel':state.panel=null;render();break;
 case 'scope':showPanel('记录范围与完整性','<p>当前结构化记录覆盖登录、失败、退出和审计查询/详情/导出；历史日志、其他业务及归档未合并到此清单。记录接收序号用于稳定分页，发生时间与接收时间分别保存。</p><p>日志与归档页提供有界归档导出及独立核验；外部摘要保管、保留期限与现场控制仍未验证。本页不提供删除或导入操作。</p>');break;
 case 'evidence':if(b.dataset.key==='audit'){switchTab('audit');break}showPanel(({identity:'账号与权限',isolation:'租户与个人数据隔离',retention:'日志留存与完整性',backup:'备份与恢复'})[b.dataset.key]+' · 依据与缺项',note('当前页面不替代部署检查；尚未核实的实际入口、环境版本、责任人与结果需要逐项绑定证据。'));break;
 case 'data-flow':showPanel('数据处理与外部模型','<p>产品调用、开发工具、外部OCR及网络接口需分别列明数据种类、去向、保存和关闭方式。本页没有取得可信部署清单，外部发送范围仍待核实。</p>');break;
 case 'matrix':state.mode='matrix';switchTab('materials');break;case 'responsibility':state.policy='人员与权限';switchTab('policies');break;
 case 'policy-preview':showPanel('变更与影响 · '+state.policy,policyPreview());break;
 case 'policy-history':showPanel('变更记录 · '+state.policy,'<p>策略历史版本清单尚未提供，不能据此认定历史没有变更。当前草稿版本：'+esc(state.aux.policies.data?.revision??'未读回')+'；草稿尚未生效。</p>');break;
 case 'plan':{const plan=plans.find(p=>p.id===b.dataset.key);if(plan)showPanel(plan.name+' · '+plan.id,'<p>检查模板，尚未执行。拟责任方待客户确认。</p><div class="s-table-wrap">'+table(['检查内容','实际结果'],plan.items.map(item=>[esc(item),'未检查']))+'</div><p>需留证据：'+esc(plan.evidence)+'</p>'+note('此项是客户检查计划模板，不能用本插件本机检查替代。实际本机回执在检查计划下方列示；客户计划仍须绑定现场证据。'));break}
 case 'document':{const doc=documents.find(d=>d[0]===b.dataset.key);if(doc)showPanel(doc[1]+' · 内容与缺项','<p>'+esc(doc[2])+'</p><ul><li>实际部署、受测版本、适用范围未绑定</li><li>真实责任人、日期、检查回执和附件待补</li><li>失败与未验证项必须随材料披露</li><li>客户确认、第三方检测和签署不得自动推定</li></ul>');break}
 case 'pack':state.pack=true;state.panel=null;render();break;case 'summary':transient.show(`已选择${state.selection.size}类材料；实际版本和证据尚未绑定，不构成正式交付包。`);break;
 }}
 const submit=event=>{if(event.target.matches('.s-audit-filters')){event.preventDefault();apply()}};
 const keydown=event=>{const tab=event.target.closest('[data-tab]');if(!tab||!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const keys=visibleTabs.map(([key])=>key),at=keys.indexOf(state.tab),next=event.key==='Home'?0:event.key==='End'?keys.length-1:(at+(event.key==='ArrowRight'?1:-1)+keys.length)%keys.length;switchTab(keys[next]);pane.querySelector('[data-tab="'+keys[next]+'"]')?.focus()};pane.addEventListener('keydown',keydown);pane.addEventListener('input',input);pane.addEventListener('change',input);pane.addEventListener('click',click);pane.addEventListener('submit',submit);
 if(typeof options.onContextChange==='function')unsubscribe=options.onContextChange(invalidate);
 if(current()){stylesheet.addEventListener('load',onStyleLoad);stylesheet.addEventListener('error',onStyleError);root.prepend(stylesheet,styleError)}
 render();if(canRead&&current())loadPage({});
 return {destroy(){if(dead)return;dead=true;clean();transient.destroy();if(typeof unsubscribe==='function')unsubscribe();pane.removeEventListener('keydown',keydown);pane.removeEventListener('input',input);pane.removeEventListener('change',input);pane.removeEventListener('click',click);pane.removeEventListener('submit',submit);root.remove()},beforeLeave(){return true},invalidate};
}
