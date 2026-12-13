import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import pwaManifest from './public/pwa/manifest.json'
import { buildDevelopmentPluginUi } from './scripts/development-plugin-ui.mjs'

// https://vite.dev/config/
const buildId = globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
const assetBase = `/web-builds/${buildId}/`
const developmentUi = buildDevelopmentPluginUi()
const buildManifestPlugin: Plugin = {
  name: 'dsh-build-manifest',
  apply: 'build',
  generateBundle(_options, bundle) {
    for (const [fileName, source] of developmentUi.files) this.emitFile({type:'asset',fileName,source})
    const entry = Object.values(bundle).find(item => item.type === 'chunk' && item.isEntry)
    if (!entry || entry.type !== 'chunk') throw new Error('无法生成前端构建清单：入口包未找到')
    this.emitFile({
      type: 'asset',
      fileName: 'build-manifest.json',
      source: JSON.stringify({ schemaVersion: 1, buildId, entryAsset: entry.fileName, assetBase, compatibility: { api: 1, drafts: 1 }, loginVerification: 1 }),
    })
    // Vite rewrites the index's public URLs but does not rewrite URLs inside
    // copied JSON. Keep install icons bound to the same immutable build too.
    this.emitFile({
      type: 'asset', fileName: 'pwa/manifest.json',
      source: JSON.stringify({ ...pwaManifest, icons: pwaManifest.icons.map(icon => {
        if (!icon.src.startsWith('/pwa/')) throw new Error('PWA图标必须来自当前构建')
        return { ...icon, src: `${assetBase}${icon.src.slice(1)}` }
      }) }),
    })
  },
}

export default defineConfig(({ command }) => ({
  base: command === 'build' ? assetBase : '/',
  define: { __DSH_BUILD_ID__: JSON.stringify(buildId), __DSH_SOURCE_DEV_UI__: JSON.stringify(developmentUi.replacements) },
  plugins: [react(), buildManifestPlugin],
  build: { manifest: true },
  resolve: { dedupe: ['react', 'react-dom'] },
  server: {
    host: true, // 0.0.0.0：允许 Tailscale/局域网远程访问（出差远程查看）
    allowedHosts: [],
    fs: {
      allow: ['../..'], // 允许访问项目根（plugins/memory/dist 等插件界面模块，按挂载规范动态 import）
    },
    // 开发环境：/api 请求转发到 Python 后端
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        configure(proxy) {
          // A completed POST body can still have an unfinished query response.
          // Forward response cancellation so the backend receives disconnect.
          proxy.on('proxyReq', (upstream, _request, response) => {
            const cancel = () => { if (!response.writableEnded) upstream.destroy() }
            response.once('close', cancel)
            upstream.once('close', () => response.off('close', cancel))
          })
        },
      },
    },
  },
}))
