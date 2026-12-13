"""Generation-bound testing facade over the original finite execution root."""
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ..conversation_testing import TestingService
CORDIS_OWNER='platform-testing'
DEPENDENCIES=('platform.execution.dialogue.v1','platform.rules.task.v1','platform.identity.directory.v1')
DESCRIPTORS=(ServiceDescriptor('platform.testing.dialogue.v1','testing','platform.testing','request'),)
def create(options):
    from ..testing_targets import TestingTargetRunner
    host_for=options['_deployment_options']['_trusted_background_supply']['host_loader']
    return {'testing':TestingService(execution=options['services']['execution'],rules=options['services']['task_rules'],target_runner=TestingTargetRunner(host_for))}
