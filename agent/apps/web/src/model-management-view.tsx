import {ModelManagementEntry} from './conversation-runtime-config'
/** Retired built-in editor; use the declared public management UI. */
export function ModelCardsPanel(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}
/** Retired built-in editor; use the declared public management UI. */
export function ModelEntryEditor(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}
/** Retired built-in editor; use the declared public management UI. */
export function SpecialModelsPanel(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}
/** Retired built-in editor; use the declared public management UI. */
export function ModelRulesPanel(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}
