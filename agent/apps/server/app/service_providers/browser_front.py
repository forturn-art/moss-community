"""Typed compatibility facade on the fixed browser manifest owner."""
from dsh_plugin_runtime.browser_skill import BrowserSkillError, current_browser_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor

MANIFEST_OWNER = 'platform-browser'
DESCRIPTORS = (ServiceDescriptor('platform.browser.v1','browser_skill','platform.browser','request','web-search'),)

PUBLIC_FAILURES = frozenset(('search_results_unavailable', 'empty_page', 'page_unavailable', 'invalid_query', 'invalid_url', 'runtime_not_prepared', 'browser_timeout', 'browser_proxy_failed', 'browser_tls_failed', 'browser_unavailable', 'browser_busy', 'unsupported_browser_version', 'invalid_browser_response', 'response_too_large'))

class BrowserFront:
    supports_cancellation = True
    def __init__(self, owner, host_provider): self._owner, self._host = owner, host_provider
    def health(self):
        try: html = self._host().services['browser_html'].health()
        except Exception: html = None
        if not isinstance(html, dict): html = {'state': 'failed'}
        try: owner = self._owner.health()
        except Exception: owner = None
        cleanup = html.get('cleanup_required') is True or (isinstance(owner, dict) and owner.get('cleanup_required') is True)
        if not isinstance(owner, dict) or owner.get('state') != 'ready' or cleanup:
            return {**html, 'state': 'failed', 'cleanup_required': cleanup}
        return {**html, 'cleanup_required': cleanup}
    def _result(self, result):
        if isinstance(result, dict) and (result.get('ok') is False or 'error' in result):
            if (getattr(getattr(self._owner, 'context', None), 'plugin_id', None) == MANIFEST_OWNER
                    and set(result) == {'ok', 'error'} and result['ok'] is False
                    and type(result['error']) is str and result['error'] in PUBLIC_FAILURES):
                raise BrowserSkillError(result['error'])
            raise BrowserSkillError('browser_unavailable')
        return result
    def search(self, tenant, account, browser, query, *, max_results=5, cancel=None):
        result = self._owner.call('query',{'action':'search','browser_id':browser,'query':query,'max_results':max_results},current_browser_principal(tenant,account),cancel_event=cancel)
        return self._result(result)
    def read_page(self, tenant, account, browser, url, *, cancel=None):
        result = self._owner.call('query',{'action':'read_page','browser_id':browser,'url':url},current_browser_principal(tenant,account),cancel_event=cancel)
        return self._result(result)

def bind(owner, host_provider): return {'browser_skill':BrowserFront(owner,host_provider)}
