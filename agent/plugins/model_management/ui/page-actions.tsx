import type {ReactNode} from 'react'
import {createPortal} from 'react-dom'

/** Local page toolbar target; omitted target preserves standalone panel actions. */
export function PageActions({target,active=true,children}:{target?:HTMLElement|null;active?:boolean;children:ReactNode}){
 return target===undefined?<>{children}</>:active&&target?createPortal(children,target):null
}
