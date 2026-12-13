/** One host per tab; plugins receive only a lifetime-bound public facade. */
import {getAccount,getToken} from '../auth';
import {createLocalizationHost} from './host.mjs';
import {bindLocalizationPresentation} from './presentation';
import {installNotificationLocalization} from '../notification-feedback';
export const localizationHost=createLocalizationHost({
 readSession(){const token=getToken(),account=getAccount();return {token,identity:token&&account?.tenant_id&&account?.id?JSON.stringify([token,account.tenant_id,account.id]):''}},
 fetch:(input,options)=>window.fetch(input,options),eventTarget:window,document,
});
bindLocalizationPresentation(localizationHost.client);
installNotificationLocalization(localizationHost.client);
