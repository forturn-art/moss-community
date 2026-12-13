import { Component, Suspense, type ReactNode } from 'react'
import {useUiMessages} from '../../../packages/dsh-ui/localization.tsx'
import {reportPageError} from './frontend-errors'

/** Loading presentation only; callers keep their existing Suspense/retry behavior. */
export function PageLoadingState() {
  const t=useUiMessages()
  return <section role="status" aria-live="polite" style={{flex:1,minHeight:'min(60dvh,480px)',display:'grid',placeItems:'center',padding:24,color:'var(--ink-2)'}}>
    <div className="auth-restore-heading"><span className="spinner" aria-hidden="true"/><span>{t('page.loading')}</span></div>
  </section>
}

// The same capture primitive serves the root and individual page content.
// Explicit recovery remains with the caller; a failed document is never replayed.
export class RetryablePage extends Component<{
  children: ReactNode
  onRetry?: () => string | null
  onBack?: () => void
}, {failed: boolean; retryError: string}> {
  state = {failed: false, retryError: ''}
  static getDerivedStateFromError() { return {failed: true} }
  componentDidCatch(error: Error) { reportPageError(error) }
  render() {
    if (this.state.failed) return <PageLoadFailure onRetry={()=>this.props.onRetry?this.setState({retryError:this.props.onRetry()||''}):window.location.reload()} preserveDrafts={!!this.props.onRetry} onBack={this.props.onBack} retryError={this.state.retryError}/>
    return <Suspense fallback={<PageLoadingState/>}>{this.props.children}</Suspense>
  }
}

function PageLoadFailure({onRetry,preserveDrafts,onBack,retryError}:{onRetry:()=>void;preserveDrafts:boolean;onBack?:()=>void;retryError:string}){
  const t=useUiMessages()
  return <section className="card" role="alert">
    <p>{t('page.failed')}</p>
    <button type="button" className="btn primary" onClick={onRetry}>{t(preserveDrafts?'page.preserveReload':'action.reload')}</button>
    {onBack&&<button type="button" className="btn" onClick={onBack}>{t('action.backChat')}</button>}
    {retryError&&<p role="status">{retryError}</p>}
  </section>
}
