import { lazy, type ComponentType } from 'react'

/** Click preloading and React rendering share the same module request. */
export function lazyPage<T extends ComponentType<any>>(load: () => Promise<{default:T}>) {
  let pending: Promise<{default:T}> | undefined
  const preload = () => pending ||= load().catch(error => { pending = undefined; throw error })
  return { Component: lazy(preload), preload }
}
