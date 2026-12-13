"""DSH shared plugin lifecycle, independent from application source."""
from .host import PluginHost, HostContext, HostError, Manifest
from .processes import ProcessSupervisor, ProcessError
from .client_context import TrustedClientContext, get_client_context

from .outputs import published_outputs, OutputError

__version__ = '0.3.7+localization.r6'
__all__ = ['published_outputs', 'OutputError', 'PluginHost', 'HostContext', 'HostError', 'Manifest', 'ProcessSupervisor', 'ProcessError', 'TrustedClientContext', 'get_client_context']
