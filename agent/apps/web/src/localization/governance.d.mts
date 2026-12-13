import type {LocalizationClient} from './index.mjs';
import type {MessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs';
export type GovernanceDisplay=string|Error|MessageDescriptor;
export const GOVERNANCE_BASE:Readonly<Record<string,string>>;
export const registerGovernance:import('./dictionary.mjs').RegisterPlatformMessages;
export function governanceMessage(key:string,params?:Record<string,string|number>):MessageDescriptor;
export function governanceError(key:string,params?:Record<string,string|number>,message?:string):Error&{code:string;message_descriptor:MessageDescriptor};
export function governanceFailure(value:unknown,key:string):GovernanceDisplay;
export function resolveGovernanceMessage(localization:Pick<LocalizationClient,'t'>,value:unknown):string;
