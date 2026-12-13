import {useSyncExternalStore} from 'react'
import {localizationHost} from './browser'
import {createPresentationMessages} from './presentation-metadata.mjs'
import {localizationIdentity,usePluginTextResources} from './usePluginTextResources'

const messages=createPresentationMessages({client:localizationHost.client,
 getNamespaceGeneration:localizationHost.getNamespaceGeneration,readIdentity:localizationIdentity})
const subscribe=(notify:()=>void)=>localizationHost.client.subscribeLocale(notify)
const snapshot=()=>localizationHost.client.getTextRevision()
/** Owners come from the authorized catalog. DTO identity stays with its fetch. */
export function usePresentationMessages(owners:Iterable<string>,enabled=true) {
 usePluginTextResources(owners,enabled)
 useSyncExternalStore(subscribe,snapshot,snapshot)
 return messages
}
