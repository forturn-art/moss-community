"""Authenticated facade over an existing private Cordis control transport."""
import hashlib
import json
import logging
from pathlib import Path
import re
import threading
from datetime import datetime
from uuid import UUID
from .host import Principal, require_principal
from .native_node_labels import OFFICIAL_NODE_LABELS, PROGRAM_NODE_LABELS
from .assembly_display import role_for, provider_text

STATES = frozenset({'PENDING', 'LOADING', 'ACTIVE', 'FAILED', 'UNLOADING', 'DISPOSED'})
_UNKNOWN_CONTROL_ERRORS = frozenset({'cordis_runtime_unavailable','cordis_protocol_invalid',
    'reload_result_unknown','retirement_result_unknown','native_timeout','native_cancel_incomplete'})
TECHNICAL_LAYERS = frozenset({
    'native_core', 'platform_security', 'public_capability',
    'professional_business', 'development_operations',
})

# Stable platform control failures; this is not a plugin business-code list.
# Keep the client and HTTP classification on the same explicit public contract.
CORDIS_CONTROL_ERROR_STATUS = {
    **dict.fromkeys(('configuration_revision_conflict','runtime_changed_since_preview',
                    'preview_missing_or_expired','preview_blocked','in_flight_requests','catalog_revision_conflict',
                    'plugin_retired','plugin_not_retired','active_dependents','retirement_withdrawal_incomplete',
                    'submission_mismatch','submission_unresolved','submission_withdrawn'),409),
    'submission_not_found':404,
    **dict.fromkeys(('invalid_operation','invalid_group_name','parent_id_required',
                    'invalid_service_scope','service_not_in_group','group_cycle',
                    'invalid_managed_parent','disabled_entry_cannot_reload','invalid_cascade','cascade_requires_disable',
                    'approved_manifest_catalog_invalid','trusted_catalog_binding_required','catalog_unchanged',
                    'catalog_in_process_update_unsupported','catalog_withdrawal_requires_explicit_retirement',
                    'approved_catalog_order_changed','retirement_requires_plugin_entry'),422),
    'entry_not_product_managed':403,
    **dict.fromkeys(('cordis_runtime_unavailable','cordis_protocol_invalid',
                    'reload_result_unknown','reload_already_dispatched',
                    'reload_observation_capacity','reload_candidate_invalid',
                    'native_cancel_incomplete','native_timeout','native_reader_reentry',
                    'governance_audit_unavailable','governance_audit_result_unknown','retirement_result_unknown'),503),
}


def _public_explanation(value):
    if not isinstance(value, dict):return {}
    result = {key:value[key] for key in ('problem','input','output','dependencies','model_usage','limits','source')
              if isinstance(value.get(key), str)}
    steps = value.get('steps')
    if isinstance(steps, list) and all(isinstance(step, str) for step in steps):
        result['steps'] = list(steps)
    return result


def _log_catalog_apply_failure(error):
    """Best effort facts only, including failures before Node dispatch."""
    try:
        allowed={str(Path(__file__).with_name(name)):name for name in
            ('native_runtime.py','native_process.py','cordis_executor.py')}
        locations=[]
        frame=error.__traceback__
        for _ in range(64):
            if frame is None:break
            module=allowed.get(frame.tb_frame.f_code.co_filename)
            if module and 1<=frame.tb_lineno<=1000000:
                locations.append({'module':module,'line':frame.tb_lineno})
                if len(locations)==4:break
            frame=frame.tb_next
        error_type='ValueError' if type(error) is ValueError else 'unknown'
        logging.getLogger(__name__).warning('native_catalog_python_fail %s',json.dumps({
            'schema_version':1,'operation':'catalog_apply','error_type':error_type,
            'locations':locations},sort_keys=True))
    except Exception:
        pass


class CordisControlError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)

class CordisGovernanceClient:
    def __init__(self, transport, manifests=None, *, manifest_resolver=None, audit=None, catalog_preview=None, catalog_apply=None,
                 platform_selection_preview=None, platform_selection_apply=None, platform_selection_read=None,
                 retirement_preview=None, retirement_apply=None, submission_withdraw=None, submission_lock=None):
        if not callable(transport):
            raise ValueError('private_cordis_transport_required')
        self.transport = transport
        self.manifests = manifests or {}
        self.manifest_resolver=manifest_resolver
        if audit is not None and not callable(audit):raise ValueError('trusted_governance_audit_required')
        self.audit=audit
        self._catalog_preview=catalog_preview
        self._catalog_apply=catalog_apply
        self._retirement_preview=retirement_preview
        self._retirement_apply=retirement_apply
        self._submission_withdraw=submission_withdraw
        self._submission_lock=submission_lock or threading.RLock()
        for callback in (platform_selection_preview, platform_selection_apply, platform_selection_read):
            if callback is not None and not callable(callback):
                raise ValueError('trusted_platform_selection_callback_required')
        self._platform_selection_preview=platform_selection_preview
        self._platform_selection_apply=platform_selection_apply
        self._platform_selection_read=platform_selection_read

    def _platform_selection_control(self, body, principal, operation):
        self.owner_key(principal)
        callback = {'preview': self._platform_selection_preview, 'apply': self._platform_selection_apply,
                    'read': self._platform_selection_read}[operation]
        if not callable(callback):
            raise CordisControlError('platform_selection_unavailable')
        if type(body) is not dict:
            raise CordisControlError('platform_selection_request_invalid')
        try:
            copied = json.loads(json.dumps(body, allow_nan=False))
        except (ValueError, TypeError, RecursionError):
            raise CordisControlError('platform_selection_request_invalid') from None
        event = {'operation': 'platform_selection_' + operation,
                 'request_sha256': hashlib.sha256(json.dumps(copied, sort_keys=True, separators=(',', ':')).encode()).hexdigest()}
        self._audit(principal, event)
        result = callback(copied, principal)
        self._audit(principal, {**event, 'completed': True}, dispatched=True)
        return result

    def preview_platform_selection(self, body, principal):
        return self._platform_selection_control(body, principal, 'preview')

    def read_platform_selection(self, principal):
        return self._platform_selection_control({}, principal, 'read')

    def apply_platform_selection(self, body, principal):
        return self._platform_selection_control(body, principal, 'apply')

    @staticmethod
    def owner_key(principal):
        if not isinstance(principal, Principal):
            raise PermissionError('trusted_principal_required')
        require_principal(principal, ('platform:admin',))
        identity = json.dumps([principal.tenant_id, principal.account_id], separators=(',', ':')).encode()
        return hashlib.sha256(identity).hexdigest()

    def _audit(self, principal, event, *, dispatched=False):
        if self.audit is None:return
        try:self.audit(principal,event)
        except Exception:
            raise CordisControlError('governance_audit_result_unknown' if dispatched else 'governance_audit_unavailable') from None

    def request(self, method, params):
        try:
            result = self.transport(method, params)
        except CordisControlError:
            raise
        except Exception as exc:
            from .native_process import NativeSDKError
            if (isinstance(exc, NativeSDKError) and isinstance(exc.code, str)
                    and exc.code in CORDIS_CONTROL_ERROR_STATUS):
                raise CordisControlError(exc.code) from None
            raise CordisControlError('cordis_runtime_unavailable') from None
        if not isinstance(result, dict):
            raise CordisControlError('cordis_protocol_invalid')
        return result

    @staticmethod
    def invalid():
        raise CordisControlError('cordis_protocol_invalid')

    @staticmethod
    def text(value):
        return isinstance(value, str) and bool(value.strip())

    @staticmethod
    def revision(value):
        return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None

    @staticmethod
    def timestamp(value):
        if not isinstance(value, str):
            return False
        try:
            return datetime.fromisoformat(value.replace('Z', '+00:00')).tzinfo is not None
        except ValueError:
            return False

    @classmethod
    def observation(cls, value):
        return (isinstance(value, dict)
                and value.get('status') in {'fresh', 'no_instance', 'disconnected', 'stale', 'unknown'}
                and 'reason' in value
                and (value['reason'] is None or isinstance(value['reason'], str)))

    @classmethod
    def validate_snapshot(cls, result):
        if (not isinstance(result, dict) or type(result.get('schema_version')) is not int
                or result['schema_version'] != 1 or not isinstance(result.get('nodes'), list)
                or not cls.revision(result.get('config_revision'))
                or not cls.text(result.get('runtime_id'))
                or not cls.timestamp(result.get('observed_at'))
                or not cls.observation(result.get('observation'))):
            cls.invalid()
        identifiers = set()
        for node in result['nodes']:
            if not isinstance(node, dict) or not cls.text(node.get('entry_id')):
                cls.invalid()
            if node['entry_id'] in identifiers:
                cls.invalid()
            identifiers.add(node['entry_id'])
            if 'retired' in node and type(node['retired']) is not bool:
                cls.invalid()
            if (not cls.observation(node.get('observation')) or 'instance' not in node
                    or not cls.text(node.get('label')) or node.get('node_type') not in {'group', 'plugin'}
                    or not cls.text(node.get('module_name')) or 'parent_id' not in node
                    or (node['parent_id'] is not None and not cls.text(node['parent_id']))
                    or type(node.get('desired_enabled')) is not bool
                    or type(node.get('effective_enabled')) is not bool):
                cls.invalid()
            if ('execution_instance_id' in node and node['execution_instance_id'] is not None
                    and not cls.text(node['execution_instance_id'])):
                cls.invalid()
            instance = node['instance']
            if instance is not None:
                # Enum ordering is native Cordis 4.1.0, including DISPOSED before UNLOADING.
                native_states = ('PENDING', 'LOADING', 'ACTIVE', 'FAILED', 'DISPOSED', 'UNLOADING')
                if (not isinstance(instance, dict) or not cls.text(instance.get('instance_id'))
                        or type(instance.get('generation')) is not int or instance['generation'] < 1
                        or type(instance.get('raw_state')) is not int
                        or instance['raw_state'] not in range(6)
                        or instance.get('state') != native_states[instance['raw_state']]
                        or instance.get('cordis_version') != '4.1.0'
                        or result['observation']['status'] != 'fresh'
                        or node['observation']['status'] != 'fresh'):
                    cls.invalid()
            elif node['observation']['status'] == 'fresh':
                cls.invalid()
            availability, access = node.get('availability'), node.get('access')
            if (not isinstance(availability, dict)
                    or availability.get('status') not in {'unchecked', 'available', 'unavailable'}
                    or 'reason' not in availability or 'checked_at' not in availability
                    or (availability['reason'] is not None and not isinstance(availability['reason'], str))
                    or (availability['checked_at'] is not None and not cls.timestamp(availability['checked_at']))
                    or not isinstance(access, dict) or access.get('status') not in {'unchecked', 'allowed', 'denied'}
                    or 'mounted' not in access or (access['mounted'] is not None and type(access['mounted']) is not bool)):
                cls.invalid()
            for key in ('dependencies', 'provides', 'isolation'):
                rows = node.get(key)
                if not isinstance(rows, list):
                    cls.invalid()
                for row in rows:
                    if (not isinstance(row, dict) or not cls.text(row.get('service')) or 'scope' not in row
                            or (row['scope'] is not None and not cls.text(row['scope']))):
                        cls.invalid()
                    if key == 'dependencies' and (type(row.get('required')) is not bool
                            or row.get('status') not in {'bound', 'missing', 'unchecked'}
                            or any(field not in row or (row[field] is not None and not cls.text(row[field]))
                                   for field in ('provider_entry_id', 'provider_instance_id'))):
                        cls.invalid()
        return result

    def snapshot(self, principal):
        self.owner_key(principal)
        return self.project_snapshot(self.request('governance.snapshot', {}))

    def project_snapshot(self, result):
        snapshot = self.validate_snapshot(result)
        nodes = []
        for node in snapshot['nodes']:
            manifest = (self.manifest_resolver(node.get('registration_id')) if self.manifest_resolver
                        else self.manifests.get(node.get('registration_id')))
            metadata = getattr(manifest, 'metadata', None)
            layer = metadata.get('technical_layer') if isinstance(metadata, dict) else None
            if manifest is None and not node.get('registration_id'):
                # The bridge derives this boundary from the actual Loader tree,
                # independently of labels and product governance categories.
                if (node.get('read_only_reason') == 'official_profile_read_only'
                        and node.get('module_name') != 'local-extension'):
                    layer = 'native_core'
                elif node.get('read_only_reason') == 'product_root_protected':
                    layer = 'platform_security'
            projected = {key:value for key,value in node.items()
                         if key not in {'label_source','description_source','explanation','explanation_source'}}
            projected.update(label='', description='', technical_label=node['label'],
                technical_layer=layer if isinstance(layer, str) and layer in TECHNICAL_LAYERS else None)
            native_origin = (node['node_type'] == 'plugin' and manifest is None and not node.get('registration_id')
                and node.get('read_only_reason') == 'official_profile_read_only'
                and node.get('module_name') != 'local-extension')
            projected.update(assembly_role=role_for(node, native=native_origin, layer=layer),
                             native_origin=native_origin)
            if (not node.get('registration_id') and
                    (node.get('read_only_reason') == 'product_root_protected' or
                     (node.get('node_type') == 'group' and node.get('read_only_reason') is None))):
                projected.update(label=node['label'], label_source={'kind':'runtime_configuration'})
            if isinstance(metadata, dict) and isinstance(metadata.get('name'), str) and metadata['name'].strip():
                projected.update(label=metadata['name'], technical_label=node['label'],
                    description=metadata.get('description') if isinstance(metadata.get('description'), str) else '',
                    description_source={'kind':'registered_manifest', 'plugin_id':node['registration_id'],
                        'version':str(metadata.get('version') or ''),
                        'manifest_sha256':hashlib.sha256(json.dumps(metadata,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()})
                projected['label_source'] = dict(projected['description_source'])
                detail = _public_explanation(metadata.get('explanation'))
                if detail:projected.update(explanation=detail, explanation_source=dict(projected['description_source']))
            # Exact reviewed identity plus the bridge's trusted official boundary.
            explanation = OFFICIAL_NODE_LABELS.get(node['module_name'])
            if node['module_name'] == 'local-extension':
                explanation = PROGRAM_NODE_LABELS.get(node['entry_id'])
            if (explanation and manifest is None and not node.get('registration_id')
                    and node.get('read_only_reason') == 'official_profile_read_only'):
                projected.update(label=explanation['label'], description=explanation['description'],
                                 technical_label=node['label'], description_source=dict(explanation['source']))
                projected['label_source'] = dict(projected['description_source'])
                detail = _public_explanation(explanation.get('explanation'))
                if detail:
                    projected['explanation'] = detail
                    source = explanation.get('explanation_source')
                    if isinstance(source, dict):
                        source = {key:source[key] for key in
                            ('kind','package','version','field','source_sha256','manifest_sha256')
                            if isinstance(source.get(key), str)}
                        if source:projected['explanation_source'] = source
            service = provider_text(node)
            if service and (not projected['label'] or not projected['description']):
                source = {'kind': 'verified_platform_registration', 'plugin_id': node['registration_id']}
                if not projected['label']:
                    projected.update(label=service[0], label_source=source)
                if not projected['description']:
                    projected.update(description=service[1], description_source=source)
            nodes.append(projected)
        return {**snapshot, 'nodes': nodes, 'retirement_withdrawal_supported': self._retirement_preview is not None}

    def catalog_preview(self,body,principal):
        self.owner_key(principal)
        if not callable(self._catalog_preview):raise CordisControlError('trusted_catalog_binding_required')
        try:result=self._catalog_preview(body,principal)
        except ValueError as error:
            code=str(error) if str(error) in CORDIS_CONTROL_ERROR_STATUS else 'reload_candidate_invalid'
            raise CordisControlError(code) from None
        self._audit(principal,{'operation':'reload','entry_id':'catalog:'+body['target_catalog_sha256'],
            'preview_id':result['preview_id'],'revision':result['config_revision'],
            'targets':result['affected'],'outcome':'preview','reason':''})
        return result

    def catalog_apply(self,body,principal):
        with self._submission_lock:
            self._submission_fence(body,principal)
            return self._catalog_apply_audited(body,principal)

    def _catalog_apply_audited(self,body,principal):
        self.owner_key(principal)
        if not callable(self._catalog_apply):raise CordisControlError('trusted_catalog_binding_required')
        event={'operation':'apply','entry_id':'catalog','preview_id':body['preview_id'],
            'revision':body['expected_revision'],'targets':[],'outcome':'intent','reason':''}
        self._audit(principal,event)
        try:result=self._catalog_apply(body['preview_id'],principal,expected_revision=body['expected_revision'])
        except ValueError as error:
            _log_catalog_apply_failure(error)
            code=str(error) if str(error) in CORDIS_CONTROL_ERROR_STATUS else 'cordis_runtime_unavailable'
            self._audit(principal,{**event,'outcome':'unknown' if code in _UNKNOWN_CONTROL_ERRORS else 'failed','reason':code},dispatched=True)
            raise CordisControlError(code) from None
        self._audit(principal,{**event,'outcome':'success' if result['application']=='applied' else 'failed',
            'reason':'' if result['application']=='applied' else 'configuration_application_failed'},dispatched=True)
        return result

    def preview(self, body, principal):
        owner=self.owner_key(principal)
        if body['operation']=='retire_and_withdraw':
            if self._retirement_preview is None:raise CordisControlError('trusted_catalog_binding_required')
            result=self._retirement_preview(body,principal)
        else:
            result=self.request('governance.preview', {'request':body,'owner_key':owner})
        try:
            UUID(result.get('preview_id'))
        except (ValueError, TypeError, AttributeError):
            self.invalid()
        if (not self.revision(result.get('expected_revision'))
                or result['expected_revision'] != body['expected_revision']
                or not self.text(result.get('runtime_id')) or result.get('operation') != body['operation']
                or not self.timestamp(result.get('expires_at'))):
            self.invalid()
        for field in ('changes', 'affected_consumers', 'reload', 'blocking_reasons'):
            if not isinstance(result.get(field), list):
                self.invalid()
        for row in result['changes']:
            if (not isinstance(row, dict) or row.get('operation') != body['operation']
                    or any(field not in row or (row[field] is not None and not self.text(row[field]))
                           for field in ('entry_id', 'parent_id'))):
                self.invalid()
        for row in result['affected_consumers']:
            if (not isinstance(row, dict) or not self.text(row.get('entry_id')) or 'state' not in row
                    or (row['state'] is not None and row['state'] not in STATES)):
                self.invalid()
        if any(not self.text(value) for field in ('reload', 'blocking_reasons') for value in result[field]):
            self.invalid()
        # The compound preview still represents a retirement in the lifecycle audit.
        audit_operation = 'retire' if body['operation'] == 'retire_and_withdraw' else body['operation']
        self._audit(principal,{'operation':audit_operation,'entry_id':body.get('entry_id') or '',
            'preview_id':result['preview_id'],'revision':result['expected_revision'],
            'targets':list(result['reload']),'outcome':'preview','reason':''})
        return result

    def apply(self, body, principal):
        with self._submission_lock:
            self._submission_fence(body,principal)
            return self._apply_audited(body,principal)

    def _apply_audited(self, body, principal):
        owner=self.owner_key(principal)
        # No second preview cache: the durable preview row owns target metadata;
        # intent/result correlate by the already owner-bound opaque preview id.
        event={'operation':'apply','entry_id':'','preview_id':body.get('preview_id'),
               'revision':body.get('expected_revision'),'targets':[],'outcome':'intent','reason':''}
        self._audit(principal,event)
        try:
            result=self._apply(body,owner,principal)
        except CordisControlError as error:
            unknown=error.code in _UNKNOWN_CONTROL_ERRORS
            reason=error.code if error.code in CORDIS_CONTROL_ERROR_STATUS else 'cordis_runtime_unavailable'
            self._audit(principal,{**event,'outcome':'unknown' if unknown else 'failed','reason':reason},dispatched=True)
            raise
        outcome={'applied':'success','failed':'failed','unknown':'unknown'}[result['application']]
        reason=result.get('reason')
        reason=reason if isinstance(reason,str) and reason in CORDIS_CONTROL_ERROR_STATUS else ('' if reason is None else 'configuration_application_failed')
        self._audit(principal,{**event,'outcome':outcome,'reason':reason},dispatched=True)
        return result

    def _submission_fence(self,body,principal):
        self.owner_key(principal)
        reader=getattr(self.audit,'submission_withdrawn',None)
        if callable(reader):
            try:blocked=reader(principal,body.get('preview_id'))
            except Exception:raise CordisControlError('governance_audit_unavailable') from None
            if blocked:raise CordisControlError('submission_withdrawn')

    @staticmethod
    def _submission_public(row):
        if (not isinstance(row,dict) or row.get('schema_version')!=1 or not isinstance(row.get('preview_id'),str)
                or row.get('status') not in {'applied','unknown','withdrawn'}
                or row.get('historical_outcome') not in {'success','failed','unknown'}):
            raise CordisControlError('cordis_protocol_invalid')
        return {key:row[key] for key in ('schema_version','preview_id','status','historical_outcome')}

    def submission_status(self,body,principal):
        self.owner_key(principal)
        reader=getattr(self.audit,'read_submission',None)
        if not callable(reader):raise CordisControlError('submission_unresolved')
        try:return self._submission_public(reader(principal,body))
        except CordisControlError:raise
        except ValueError as error:
            code=str(error) if str(error) in {'submission_not_found','submission_mismatch'} else 'governance_audit_unavailable'
            raise CordisControlError(code) from None
        except Exception:raise CordisControlError('governance_audit_unavailable') from None

    def withdraw_submission(self,body,principal):
        self.owner_key(principal)
        if not callable(self._submission_withdraw):raise CordisControlError('submission_unresolved')
        with self._submission_lock:
            return self._submission_public(self._submission_withdraw(body,principal))

    def _apply(self, body, owner, principal):
        result=self._retirement_apply(body,principal) if self._retirement_apply is not None else None
        if result is None:
            result=self.request('governance.apply', {'request':body,'owner_key':owner})
        if (result.get('application') not in {'applied', 'failed', 'unknown'}
                or type(result.get('changed')) is not bool or not self.revision(result.get('config_revision'))):
            self.invalid()
        snapshot = self.validate_snapshot(result.get('snapshot'))
        if (snapshot['config_revision'] != result['config_revision']
                or (result['application'] == 'applied' and snapshot['observation']['status'] != 'fresh')):
            self.invalid()
        return {**result, 'snapshot': self.project_snapshot(snapshot)}
