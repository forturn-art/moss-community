import {useEffect, useState} from 'react'
import {jfetch} from './view-request'
import {useShellMessages} from './localization/useShellMessages'

export function ModelSetupNotice({mobile, inSettings, canManage, onConfigure}: {
  mobile: boolean
  inSettings: boolean
  canManage: boolean
  onConfigure: () => void
}) {
  const text = useShellMessages()
  const [status, setStatus] = useState<'loading' | 'ready' | 'required' | 'unknown'>('loading')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    setStatus('loading')
    jfetch('/api/v1/settings/model/available?setup_status=true&device=' + (mobile ? 'mobile' : 'desktop'),
      {signal: controller.signal, cache: 'no-store'}).then(value => {
      if (!controller.signal.aborted) setStatus(value?.setup_status === 'ready' || value?.setup_status === 'required'
        ? value.setup_status : 'unknown')
    }).catch(() => { if (!controller.signal.aborted) setStatus('unknown') })
    return () => controller.abort()
  }, [attempt, mobile])
  if (status === 'loading' || status === 'ready') return null
  return <div className="asset-notice" role="status">
    {status === 'unknown' ? text('setup.readFailed') : text(canManage
      ? mobile ? 'setup.desktop' : 'setup.admin' : 'setup.member')}
    {' '}{canManage && !mobile && !inSettings &&
      <button type="button" className="btn sm" onClick={onConfigure}>{text('setup.configure')}</button>}
    {' '}{(status === 'unknown' || !canManage || mobile || inSettings) &&
      <button type="button" className="btn sm" onClick={() => setAttempt(value => value + 1)}>{text('setup.retry')}</button>}
  </div>
}
