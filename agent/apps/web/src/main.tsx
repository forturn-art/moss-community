import { StrictMode, Suspense, lazy, useEffect, useState } from 'react'
import { RetryablePage as PageLoadBoundary } from './retryable-page'
import { createRoot } from 'react-dom/client'
import { DialogProvider } from './dialog.tsx'
import { getToken } from './auth.ts'
import { installApiFetch } from './api-fetch.ts'
import { installFrontendErrorReporting, reportFrontendError } from './frontend-errors'
import './index.css'
import './entry-home.css'
import { installUiInteraction } from '../../../plugins/_runtime/src/dsh_plugin_runtime/ui/client.js'
import {UiLocalizationProvider} from '../../../packages/dsh-ui/localization.tsx'
import {localizationPresentation} from './localization/presentation'
// 主应用（登录页 + 主壳）体积远大于首屏外壳，按需加载后再挂载，
// 使首屏静态入口只保留引导所需的最小集合。
const App = lazy(() => import('./App.tsx'))
// 登录后主界面样式体积远大于登录页，随主壳按需加载，避免压占首屏预算。
// 为避免登录后短暂无样式：登录成功时立即预载，不再依赖轮询时序。
const MainShellStyles = lazy(() => import('./main-shell.css').then(() => ({ default: () => null })))
const MAIN_SHELL_STYLES_EVENT = 'dsh:main-shell-styles'
function DeferredShellStyles() {
  const [enabled, setEnabled] = useState(() => Boolean(getToken()))
  useEffect(() => {
    if (enabled) return
    // 同标签页内 storage 事件不触发，由登录成功处派发自定义事件精确触发。
    const enable = () => setEnabled(true)
    window.addEventListener(MAIN_SHELL_STYLES_EVENT, enable)
    window.addEventListener('storage', enable)
    return () => {
      window.removeEventListener(MAIN_SHELL_STYLES_EVENT, enable)
      window.removeEventListener('storage', enable)
    }
  }, [enabled])
  return enabled ? <MainShellStyles /> : null
}

installUiInteraction(document)
// Shared reading styles apply to every mode, without enlarging the static entry bundle.
const ReadingStyles = lazy(() => import('./reading-preferences.css').then(() => ({ default: () => null })))

// 全局 fetch 包装：仅向「同源 + 受支持 API 路径」补令牌（清单第 1 项）。
// 旧实现仅凭 url.includes('/api/') 判断，第三方地址命中也会带上站内令牌。
const nativeFetch = window.fetch.bind(window)
installFrontendErrorReporting(nativeFetch, getToken)
window.fetch = installApiFetch(nativeFetch, getToken, window.location.origin,
  (area, code) => reportFrontendError({kind: 'api', area, code}))


createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Suspense fallback={null}><ReadingStyles /><DeferredShellStyles /></Suspense>
    <UiLocalizationProvider source={localizationPresentation}><DialogProvider>
      <PageLoadBoundary><App /></PageLoadBoundary>
    </DialogProvider></UiLocalizationProvider>
  </StrictMode>,
)
