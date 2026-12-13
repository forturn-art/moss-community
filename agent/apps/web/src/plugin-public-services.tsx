import { useEffect, useState } from 'react'

type Binding = { interface: string; version: string; key: string; provider: string | null; scope: string; kind: string; config_owner: string; status: string; reason: string }
type Report = { plugin_id: string; registered_version: string; loaded_version: string | null; state: string; mode: string; declared: { provides?: string[]; consumes?: string[] }; bindings: Binding[]; error: string | null; health_verified: boolean }
type Request = (url: string, init?: RequestInit) => Promise<Report>
const STATUS: Record<string, string> = { bound: '已绑定', compatibility: '兼容接入', unavailable: '不可用', stopped: '未启动' }
const SCOPE: Record<string, string> = { platform: '平台', tenant: '租户', request: '可信请求', package: '包内', plugin: '插件依赖' }
const OWNER: Record<string, string> = { self: '本插件租户配置', none: '无需运行参数', 'platform.models': '平台模型配置', memory: '记忆配置', backup: '备份配置', reimburse: '报销配置', credentials: '凭据管理', 'web-search': '网页搜索配置' }
export const SERVICE_REASON: Record<string, string> = {
  unknown_service: '声明的接口未登记，请核对接口名称。',
  service_version_mismatch: '调用方与提供方接口版本不匹配。',
  binding_only_not_health_check: '已装配；调用时仍检查身份、配置和服务结果。',
  package_capability_not_remote_service: '包内公共能力，不是远程服务。',
  model_configuration_required: '模型配置尚未就绪。', cancelable_dependency_required: '提供方尚未提供可取消的服务，请核对接口接入。',
  provider_not_assembled: '提供者尚未装配。', plugin_not_running: '插件未运行，不能据此判断服务可用。',
  service_transport_unsupported: '当前进程桥尚不支持此接口，不能装配。', duplicate_service_provider: '同一接口声明了多个提供者，需要修正插件依赖。',
  plugin_dependency_bound: '已绑定声明的插件依赖。', plugin_dependency_unavailable: '插件依赖尚未就绪。',
}
const ERROR: Record<string, string> = { service_transport_unsupported: '当前进程桥不支持声明接口', unknown_service: '声明了未登记接口', service_version_mismatch: '接口版本不匹配', duplicate_service_provider: '接口提供者重复', plugin_start_failed: '插件启动失败', startup_budget_exhausted: '启动重试已耗尽', dependency_unavailable: '插件依赖不可用' }

export function PluginPublicServices({ pluginId, hosted, request, onConfigure }: { pluginId: string; hosted: boolean; request: Request; onConfigure?: () => void }) {
  const [data, setData] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    let active = true
    setData(null); setError(''); setLoading(hosted)
    if (hosted) request(`/api/v1/plugins/${encodeURIComponent(pluginId)}/services`, { signal: controller.signal })
      .then(value => { if (active) setData(value) })
      .catch(reason => { if (active) setError(reason instanceof Error ? reason.message : '接口装配读取失败') })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false; controller.abort() }
  }, [pluginId, hosted, request, retry])
  if (!hosted) return <div className="card"><h3>公开接口与依赖</h3><p className="muted">此对象尚未托管到插件宿主，暂无公共服务装配记录。</p></div>
  if (loading) return <div className="card" role="status">正在读取接口装配…</div>
  if (error) return <div className="asset-notice asset-error" role="alert">{error} <button className="btn sm" onClick={() => setRetry(value => value + 1)}>重试</button></div>
  if (!data) return null
  return <div style={{ display: 'grid', gap: 16, minWidth: 0 }}>
    <div className="card">
      <div className="asset-toolbar"><h3>公开接口与依赖</h3>{onConfigure && <button className="btn sm" onClick={onConfigure}>配置当前插件</button>}</div>
      <p className="muted">声明与接口版本只读。参数沿现有后台配置管理，保存后由调用方按当前身份读取；已绑定不代表业务验收通过。</p>
      <dl className="asset-facts">
        <div><dt>登记版本</dt><dd>{data.registered_version}</dd></div>
        <div><dt>实际加载</dt><dd>{data.loaded_version || '未启动'}</dd></div>
        <div><dt>接入方式</dt><dd>{data.mode === 'compatibility' ? '兼容接入' : '接口声明'}</dd></div>
        <div><dt>提供接口</dt><dd style={{ overflowWrap: 'anywhere' }}>{data.declared.provides?.join('、') || '未声明'}</dd></div>
      </dl>
      {(data.mode === 'compatibility' || data.bindings.some(row => row.status === 'compatibility')) && <p className="muted">兼容接入保留已有调用入口，不表示已完成声明迁移，也不表示插件已调用该服务。</p>}
      {data.error && <p className="asset-notice asset-error" role="alert">{ERROR[data.error] || '装配失败，请核对插件声明与运行记录。'}</p>}
    </div>
    {data.bindings.length === 0 ? <div className="card"><p className="muted">没有公共服务消费声明。插件自身接口和插件依赖仍按原清单管理。</p></div> : data.bindings.map(row => <div className="card" key={row.interface}>
      <div className="asset-toolbar"><strong style={{ overflowWrap: 'anywhere', minWidth: 0 }}>{row.interface}</strong><span className={`badge ${row.status === 'bound' ? 'formal' : ''}`}>{STATUS[row.status] || '仅声明'}</span></div>
      <dl className="asset-facts">
        <div><dt>提供者</dt><dd style={{ overflowWrap: 'anywhere' }}>{row.provider || '尚未登记'}</dd></div>
        <div><dt>接口版本</dt><dd>v{row.version}</dd></div>
        <div><dt>配置归属</dt><dd>{OWNER[row.config_owner] || row.config_owner}</dd></div>
        <div><dt>服务范围</dt><dd>{SCOPE[row.scope] || row.scope}</dd></div>
      </dl>
      <p className="muted">{SERVICE_REASON[row.reason] || '核对服务登记与当前运行状态。'}</p>
    </div>)}
  </div>
}
