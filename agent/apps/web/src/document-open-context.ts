import {createContext, useContext} from 'react'

export type WorkspaceFile = {id:string; name:string; lifecycle?:string; version?:number}
export const DocumentActions = createContext<{
  open:(file:WorkspaceFile)=>void
  openWorkbench:()=>void
  openUrl?:(url:string)=>void
} | null>(null)
export const useDocumentActions = () => useContext(DocumentActions)
export const useDocumentOpen = () => useDocumentActions()?.open ?? null
