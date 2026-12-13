import {useEffect, useRef, useState} from 'react'
import {getAccount, getToken} from './auth'

const owner = () => JSON.stringify([getAccount()?.tenant_id, getAccount()?.id, getToken()])
export const VOICE_DISABLED = '语音识别未开启或不可用，请在对话管理的插件加载中检查。'

/** Same availability and mount records as the existing conversation settings. */
export function useVoiceAvailability() {
  const [enabled, setEnabled] = useState(false)
  const [binding,setBinding]=useState('')
  const key=useRef('')
  const current = useRef(false)
  const serial = useRef(0)
  const alive = useRef(true)
  const refresh = async () => {
    const generation = ++serial.current
    const identity = owner()
    let next = false
    let nextKey = ''
    try {
      const headers = {Authorization: `Bearer ${getToken()}`}
      const responses = await Promise.all([
        fetch('/api/v1/me/chat-assets', {headers}),
        fetch('/api/v1/me/asset-mounts', {headers}),
      ])
      if (responses.some(r => !r.ok)) throw new Error('voice_availability_unavailable')
      const [catalog, choices] = await Promise.all(responses.map(r => r.json()))
      if (!Array.isArray(catalog.available) || !Array.isArray(choices.mounted)) throw new Error('voice_availability_invalid')
      const selected = catalog.available.filter((a: {plugin?:string;asset_type:string;asset_id:string}) =>
        a.plugin === 'asr' && a.asset_type === 'resource' && choices.mounted.some(
          (m: {asset_type:string;asset_id:string}) => m.asset_type === a.asset_type && m.asset_id === a.asset_id))
      next=selected.length===1
      nextKey=next?JSON.stringify(choices.mounted.filter((m:{asset_type:string;asset_id:string})=>m.asset_type==='resource'&&m.asset_id===selected[0].asset_id)) : ''
    } catch { next = false }
    if (!alive.current || identity !== owner() || generation !== serial.current) return false
    current.current = next
    key.current=nextKey
    setBinding(nextKey)
    setEnabled(next)
    return next
  }
  useEffect(() => {
    alive.current = true
    const update = () => { void refresh() }
    update()
    window.addEventListener('conversation-shortcuts-changed', update)
    window.addEventListener('focus', update)
    window.addEventListener('storage', update)
    return () => {alive.current = false; ++serial.current; current.current = false
      window.removeEventListener('conversation-shortcuts-changed', update)
      window.removeEventListener('focus', update)
      window.removeEventListener('storage', update)}
  }, [])
  return {enabled, current, refresh, key, binding}
}
