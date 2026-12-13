"""Generation-bound tasks facade over the original finite execution root."""
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ..plugin_tasks import PluginTaskService
CORDIS_OWNER='platform-tasks'
DEPENDENCIES=('platform.execution.dialogue.v1','platform.rules.task.v1')
DESCRIPTORS=(ServiceDescriptor('platform.tasks.dialogue.v1','tasks','platform.tasks','request'),)
def create(options):
    return {'tasks':PluginTaskService(execution=options['services']['execution'],rules=options['services']['task_rules'])}
