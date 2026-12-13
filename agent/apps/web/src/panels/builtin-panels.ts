/**
 * 内置面板注册（maintenance S1）
 *
 * 把改造前写死在 document-workspace.tsx 里的两类 tab 注册成普通面板：
 *   - 'hosted-professional'：原 @work 专业对话工作区
 *   - 'file-preview'：原 FileRef 文件预览（含 DocumentPreview / SheetPreview）
 *
 * 注册后壳不再有业务分支；后续工具插件（sidebar_preview / sidebar_files /
 * sidebar_browser）以同样方式注册自己的 panelType，壳零改动。
 *
 * 注意：本文件只做「装配」，不复制预览算法。预览渲染仍复用
 * document-workspace.tsx 导出的 DocumentPreview，等 S3 迁移到插件 ui/。
 */
import { registerPanel } from './panel-registry'
import {panelMessage} from '../localization/panel-message'

/** 文件引用形状；与改造前 FileRef 完全一致，保证 localStorage 旧数据可读。 */
export type FileRef = { id: string; name: string; lifecycle?: string; version?: number }

/**
 * 占位挂载：这两类内置面板由 document-workspace 的 React 分支直接渲染，
 * 不走命令式 mount。保留 mount 是为了满足注册表契约（壳据此统一判定可用性）。
 * S3 迁移后，sidebar_preview 等插件面板才使用真正的命令式 mount。
 */
function reactRenderedPanel(): undefined {
  return undefined
}

let installed = false

/**
 * 安装内置面板。幂等：多次调用只注册一次。
 * 返回卸载函数，供测试或热重载使用。
 */
export function installBuiltinPanels(): () => void {
  if (installed) return () => { /* 已安装，重复调用无副作用 */ }
  installed = true
  const disposers = [
    registerPanel({
      id: 'hosted-professional',
      title: '工作',
      title_descriptor:panelMessage('builtin.work'),
      icon: 'briefcase',
      source_plugin_id: 'platform-shell',
      // 专业对话面板由 React 直接渲染（见 WorkspaceBody），此处 mount 留空占位，
      // 保证注册表完整性；壳按 panelType 分支到 React 渲染器。
      mount: reactRenderedPanel as never,
      ref_schema: {
        type: 'object',
        properties: {
          profile_id: { type: 'string' },
          provider: { type: 'string' },
        },
        additionalProperties: true,
      },
      capabilities: ['plugin.invoke', 'projection.read'],
    }),
    registerPanel({
      id: 'file-preview',
      title: '文档',
      title_descriptor:panelMessage('builtin.document'),
      icon: 'file',
      source_plugin_id: 'file',
      // 文件预览同样由 React 分支渲染（复用 DocumentPreview/SheetPreview）。
      mount: reactRenderedPanel as never,
      ref_schema: {
        type: 'object',
        properties: {
          // file_id 是底座权威标识；name/version 用于显示与版本切换
          file_id: { type: 'string' },
          name: { type: 'string' },
          version: { type: 'number', optional: true },
          lifecycle: { type: 'string', optional: true },
        },
        additionalProperties: true,
      },
      capabilities: ['file.read', 'file.preview'],
    }),
  ]
  return () => {
    for (const dispose of disposers) dispose()
    installed = false
  }
}
