"""Trusted, read-only language projection over existing platform-owned stores.

Never injected as a plugin service. No anonymous Principal, plugin execution,
configuration writes, cache or second configuration database is introduced.
"""
import hashlib
import json
import logging
from time import monotonic

from dsh_plugin_runtime.configuration_projections import parse_configuration_projections
from .localization import LocalePolicy, project_locale_context, project_locale_snapshot, validate_policy
from .plugin_settings import PluginSettingsService
from .configuration_policy import read_instance_policy

_CONTRACT = 'localization.policy.v1'
_FIELDS = ('default_locale', 'available_locales')
_LOG = logging.getLogger(__name__)
_REGISTRATION_BUDGET_S = 4.0


def _revision(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


class LocaleContextService:
    def __init__(self, *, get_host, resources, tenant_settings_store, get_preference_store):
        self.get_host = get_host
        self.resources = resources
        self.tenant_settings_store = tenant_settings_store
        self.get_preference_store = get_preference_store

    def _instance(self, provider, manifest):
        return read_instance_policy(self.resources, provider, manifest.metadata)

    def _tenant(self, provider, manifest, tenant_id):
        service = PluginSettingsService(self.tenant_settings_store,
            manifest_for=lambda pid: manifest if pid == provider else None)
        state = service.get_state(provider, tenant_id)
        if state is None:
            raise ValueError('policy_invalid')
        config = state['config']
        default, available = config['default_locale'], config['available_locales']
        # Existing configuration scalar/array types cannot store null. This
        # private representation never escapes to the own-account preference API.
        policy = LocalePolicy(None if default == '' else default,
            None if available == [] else tuple(available), str(state['revision']))
        validate_policy(policy, tenant=True)
        return policy

    @staticmethod
    def _binding(snapshot):
        row = snapshot['registrations'][0]
        return [snapshot['runtime_id'], row['generation'], row['execution_instance_id'], row['sources']['loaded']]

    def get(self, account):
        return self._read(account, project_locale_context)

    def freeze(self, account):
        if account is None:
            raise PermissionError('trusted_current_account_required')
        return self._read(account, project_locale_snapshot)

    def _read(self, account, project):
        authenticated = account is not None
        if authenticated and (type(account) is not dict or any(
                not isinstance(account.get(key), str) or not account[key] or len(account[key]) > 256
                for key in ('tenant_id', 'account_id'))):
            raise PermissionError('trusted_current_account_required')
        preference, pref_revision = None, '0'
        reason = 'preference_unavailable'
        try:
            if authenticated:
                saved = self.get_preference_store().get(account['tenant_id'], account['account_id'])
                preference, pref_revision = saved['locale'], saved['revision']
            reason = 'provider_unavailable'
            host = self.get_host()
            providers = [pid for pid, manifest in tuple(host.manifests.items())
                         if any(row.contract == _CONTRACT for row in parse_configuration_projections(manifest.metadata))]
            if len(providers) != 1:
                return project(None, preference=preference, preference_revision=pref_revision,
                    authenticated=authenticated, status='disabled' if not providers else 'degraded',
                    fallback_reason='provider_absent' if not providers else 'provider_conflict')
            provider = providers[0]
            registration_deadline = monotonic() + _REGISTRATION_BUDGET_S
            before = host.registration_snapshot([provider], timeout_s=_REGISTRATION_BUDGET_S)
            row = before['registrations'][0]
            if row['invocation_ready'] is not True:
                disabled = row['presence'] == 'absent' or (row['presence'] == 'present' and
                    (row['desired_enabled'] is False or row['effective_enabled'] is False or row['retired'] is True))
                return project(None, preference=preference, preference_revision=pref_revision,
                    authenticated=authenticated, status='disabled' if disabled else 'degraded',
                    fallback_reason='provider_absent' if row['presence'] == 'absent' else
                        'provider_disabled' if disabled else 'provider_conflict' if row['presence'] == 'conflict' else 'provider_unavailable')
            if row['sources']['loaded'] is None:
                raise ValueError('provider_unavailable')
            manifest = host.current_manifest(provider)
            if not any(item.contract == _CONTRACT for item in parse_configuration_projections(manifest.metadata)):
                raise ValueError('provider_unavailable')
            reason = 'policy_invalid'
            instance = self._instance(provider, manifest)
            tenant = self._tenant(provider, manifest, account['tenant_id']) if authenticated else None
            # Re-read revisions/values from their original authorities. A policy
            # save or lifecycle switch during projection cannot publish old data.
            if instance != self._instance(provider, manifest) or (authenticated and
                    tenant != self._tenant(provider, manifest, account['tenant_id'])):
                raise ValueError('policy_changed')
            reason = 'provider_unavailable'
            remaining = registration_deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError('locale_registration_deadline')
            after = host.registration_snapshot([provider], timeout_s=remaining)
            if after['registrations'][0]['invocation_ready'] is not True or self._binding(before) != self._binding(after):
                raise ValueError('provider_changed')
            return project(instance, tenant=tenant, preference=preference,
                preference_revision=pref_revision, authenticated=authenticated,
                provider_generation=_revision(self._binding(after)))
        except Exception as error:
            # Optional display supply fails safely. Authentication happens before
            # this adapter; no exception text, data, paths or raw config is logged.
            _LOG.warning('locale_context_degraded reason=%s error_type=%s', reason, type(error).__name__)
            return project(None, preference=preference, preference_revision=pref_revision,
                authenticated=authenticated, status='degraded', fallback_reason=reason)
