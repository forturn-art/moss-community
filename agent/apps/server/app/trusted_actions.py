"""Consume-only native host actions; opaque proof never enters JSON or config."""
from dsh_plugin_runtime.host_authorization import HostCallAuthorization


def action_for(payload):
    action = payload.get('action') if isinstance(payload, dict) else None
    if action == 'dataset_delete':
        return 'dataset.delete'
    if action == 'dataset_confirm_set':
        return 'dataset.confirm_set'
    if action == 'dataset_confirm':
        return 'dataset.confirm'
    if action == 'legacy_file_share':
        request=payload.get('request')
        fields={'share':{'action','file_id','recipient_ids'},'copy':{'action','file_id'},'revoke':{'action','file_id'}}
        if (not isinstance(request,dict) or request.get('action') not in fields
                or set(request)!=fields[request['action']] or not isinstance(request['file_id'],str)):
            raise PermissionError('trusted_action_rejected')
        return 'legacy.file.'+request['action']
    if action == 'set_folder_shared':
        return 'folder.share'
    if action == 'set_file_shared':
        return 'file.share'
    request = payload.get('request', {}) if isinstance(payload, dict) else {}
    method = request.get('action') if isinstance(request, dict) else None
    prefixes = {'office': ('office.', {'begin','append','seal','publish','cancel','review'}),
                'preprocess': ('preprocess.', {'create','attach','advance','pause','hide'}),
                'upload': ('upload.', {'begin','append','seal','publish','cancel','save','restore'}),
                'file_mutation': ('file.', {'rename','delete'}),
                'sharing': ('resource.', {'share','accept_copy','revoke'})}
    if action in prefixes and method in prefixes[action][1]:
        return prefixes[action][0]+method
    raise PermissionError('trusted_action_rejected')


class NativeTrustedActions:
    """Only consume crosses the plugin boundary; root owns the issuer."""
    def consume(self, capability, action, payload, principal, instance):
        if (type(capability) is not HostCallAuthorization
                or action_for(payload) != action
                or getattr(getattr(instance, 'context', None), 'plugin_id', None) != 'resource-library'):
            raise PermissionError('trusted_action_rejected')
        capability.require('invoke', {'operation':'library', **payload}, principal)


def trusted_call(host, plugin_id, action, payload, principal, *, cancel_event=None, deadline=None):
    from .native_library_actions import actions_for
    if plugin_id != 'resource-library' or action_for(payload) != action:
        raise PermissionError('trusted_action_rejected')
    return actions_for(host).call(payload, principal, cancel_event=cancel_event, deadline=deadline)
