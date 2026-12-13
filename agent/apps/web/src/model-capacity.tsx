import {ModelManagementEntry} from './conversation-runtime-config'
/** Retired built-in editor; use the declared public management UI. */
export function ModelCapacityPanel(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}
