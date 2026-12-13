// 权限点中文标签（单一权威源，与后端 auth.PERMISSION_CATALOG / 后台账号管理 PERM_GROUPS 一致）。
export const PERM_LABELS: Record<string, string> = {
  'platform:admin': '平台级管理',
  'tenant:manage': '管理租户（建/续/删）',
  'account:manage': '跨租户管理账号',
  'group:manage': '跨租户管理权限组',
  'tenant:admin': '管理本租户',
  'account:manage_tenant': '管理本租户账号',
  'group:manage_tenant': '管理本租户权限组',
  'org:manage': '管理组织 / 权限组',
  'capability:edit': '修改能力 / 提交待发布',
  'publish': '正式发布能力 / 资源',
  'resource:query': '查询资源',
  'resource:manage': '管理资源',
  'task:run': '创建 / 运行任务',
  'task:manage': '管理任务',
  'file:share': '共享文件',
  'data:export': '生成 / 修改办公文件（含数据导出）',
  'backup:tenant': '备份与恢复本客户业务数据（需显式授予）',
  'file:manage': '管理个人空间',
  'memory:read': '查看记忆',
  'memory:contribute': '贡献集体记忆',
  'cross_tenant:read': '跨租户只读',
  'audit:read': '查看审计日志',
  'audit:export': '导出审计日志（需显式授予）',
  'audit:manage': '管理安全草稿、检查与材料（需显式授予）',
  'audit:review': '追加审计复核（需显式授予）',
}

// The shell also runs before the administration catalog can be fetched.
export const EXPLICIT_PERMISSIONS = new Set(['backup:tenant','audit:export','audit:manage','audit:review'])

export function isKnownPermission(key: string): boolean {
  return Object.prototype.hasOwnProperty.call(PERM_LABELS,key)
}

export function permissionMessageKey(key: string): string {
  return 'permission.key.' + key.replace(/:/g,'.')
}

export function permLabel(key: string): string {
  return isKnownPermission(key) ? PERM_LABELS[key] : key
}
