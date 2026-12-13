"""Cordis owns a safe HTML dispatch; a missing browser remains explicitly unconfigured."""
from dsh_plugin_runtime.public_services import ServiceDescriptor
from dsh_plugin_runtime.browser_skill import BrowserSkillService, BrowserSkillError

CORDIS_OWNER = 'platform-browser-html'
DESCRIPTORS = (ServiceDescriptor("platform.browser.html.v1", "browser_html", "platform.browser", "request", "platform.browser"),)

class UnconfiguredHTML:
    supports_cancellation = True
    def start(self): pass
    def close(self): pass
    def provider_activity(self): return 0
    def health(self):
        return {'state':'unconfigured','cleanup_required':False,'provider':'browserskill','browser_connection':'checked_per_call'}
    def render_html(self, tenant, account, url, *, deadline, cancel=None):
        raise BrowserSkillError('runtime_not_prepared')
    def render_bound_html(self, tenant, account, browser, url, *, deadline, cancel=None):
        raise BrowserSkillError('runtime_not_prepared')

def create(options):
    browser = options.get('browser_skill')
    if browser is None: return {'browser_html':UnconfiguredHTML()}
    if type(browser) is not BrowserSkillService: raise ValueError('invalid_browser_root_supply')
    return {'browser_html':browser.for_owner()}
