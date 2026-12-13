"""Finite execution root; only trusted composition supplies its private engine."""
from dsh_plugin_runtime.public_services import ServiceDescriptor,validate_rule_dto
from dsh_plugin_runtime.host import  require_principal
from dsh_plugin_runtime.execution_scope import current_execution_cancel

RULE_MANIFEST_OWNER='platform-task-policy'
RULE_DESCRIPTORS=(ServiceDescriptor('platform.rules.task.v1','task_rules','platform.rules','request'),)
CORDIS_OWNER='platform-execution'
DESCRIPTORS=(ServiceDescriptor('platform.execution.dialogue.v1','execution','platform.execution','request'),)
DEPENDENCIES=('platform.rules.task.v1','platform.models.complete.v1')

class _Rules:
    def __init__(self,owner):self._owner=owner;self._policy=None
    def decide(self,action,request,principal,*,facts=None,cancel_event=None):
        body=validate_rule_dto({'schema_version':1,'action':action,'request':request,'facts':facts or {}})
        out=self._owner.call('query',body,require_principal(principal),cancel_event=cancel_event or current_execution_cancel())
        result=validate_rule_dto(out,response=True,expected_action=action)['result']
        if set(result)=={'error_code'}:
            allowed={'invalid_task_rule_request','invalid_test_rule_request','invalid_test_draft','invalid_background_request','invalid_task_rule_action','task_out_of_scope'}
            if result['error_code']not in allowed:raise RuntimeError('invalid_task_rule_result')
            raise ValueError(result['error_code'])
        return result
    def policy(self,principal):
        # Only immutable public templates/limits are retained within this facade
        # generation. Identity, facts, schedules and authorization are never cached.
        if self._policy is None:
            value=self.decide('policy',{},principal)
            if (set(value)!={'task_prompt','testing_prompt','testing_allowed_tools','report_fields','max_events','max_answer'}
                or any(not isinstance(value[k],str)or len(value[k])>16000 for k in ('task_prompt','testing_prompt'))
                or type(value['testing_allowed_tools'])is not list or any(not isinstance(v,str)for v in value['testing_allowed_tools'])
                or type(value['report_fields'])is not list or any(not isinstance(v,str)for v in value['report_fields'])
                or type(value['max_events'])is not int or not 1<=value['max_events']<=200
                or type(value['max_answer'])is not int or not 1<=value['max_answer']<=64000):raise RuntimeError('invalid_task_rule_result')
            self._policy=value
        from copy import deepcopy
        return deepcopy(self._policy)

def bind_rules(owner,host_provider):return {'task_rules':_Rules(owner)}

def create(options):
    from ..conversation_session import ConversationExecution
    execution=ConversationExecution(options['_deployment_options'],options['services']['task_rules'])
    # Publish only after the original engine owner is actually supplied.
    execution._app()
    return {'execution':execution}
