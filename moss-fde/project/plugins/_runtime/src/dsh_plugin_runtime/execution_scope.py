"""Trusted invocation scope: descendants may shorten, never renew a parent."""
from contextlib import contextmanager
from contextvars import ContextVar
import math
import time

_scopes=ContextVar('trusted_execution_scopes',default=())


def declared_execution_timeout(metadata):
    execution=metadata.get('hosting',{}).get('execution',{})
    value=execution.get('timeout_seconds',120)
    if value is None:
        if execution.get('mode')!='process':raise ValueError('invalid_execution_timeout')
        return None
    if type(value) not in (int,float) or not math.isfinite(value) or not 0<value<=300:
        raise ValueError('invalid_execution_timeout')
    return float(value)


def declared_action_timeouts(metadata):
    execution=metadata.get('hosting',{}).get('execution',{})
    if not {'action_timeouts','default_action'} & execution.keys():return frozenset(),None,None
    if execution.get('mode')!='process':raise ValueError('invalid_action_timeouts_mode')
    actions=metadata.get('actions',[])
    if not isinstance(actions,list) or any(not isinstance(a,str) or not a for a in actions):
        raise ValueError('invalid_execution_actions')
    actions=frozenset(actions)
    limits=execution.get('action_timeouts',{})
    if not isinstance(limits,dict):raise ValueError('invalid_action_timeouts')
    for action,value in limits.items():
        if action not in actions or type(value) not in (int,float) or not math.isfinite(value) or not 0<value<=300:
            raise ValueError('invalid_action_timeouts')
    default=execution.get('default_action')
    if 'default_action' in execution and (not isinstance(default,str) or default not in actions):
        raise ValueError('invalid_default_action')
    return actions,tuple(sorted((key,float(value)) for key,value in limits.items())),default


def select_action_timeout(timeout,actions,limits,default,operation,payload):
    if limits is None or operation not in {'query','invoke'}:return timeout
    action=payload.get('action',default)
    if action is None and 'action' not in payload:return timeout
    if not isinstance(action,str) or action not in actions:raise ValueError('undeclared_action')
    limit=dict(limits).get(action)
    return timeout if limit is None else limit if timeout is None else min(timeout,limit)


def current_execution_deadline():
    return min((min(deadline+budget.excluded-excluded,budget.deadline) if budget is not None else deadline
                for deadline,budget,event,excluded in _scopes.get()),default=math.inf)


def current_execution_cancel():
    events=tuple(event for _,_,event,_ in _scopes.get() if event is not None)
    if not events:return None
    class Cancellation:
        def is_set(self):return any(event.is_set() for event in events)
    return Cancellation()


@contextmanager
def execution_scope(*,deadline=None,cancel_event=None,execution_budget=None):
    """No deadline grants nothing: every enclosing deadline remains binding."""
    if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):
        raise ValueError('invalid_execution_deadline')
    if cancel_event is not None and not callable(getattr(cancel_event,'is_set',None)):
        raise ValueError('invalid_cancel_event')
    if execution_budget is not None:
        from .execution_budget import ExecutionBudget
        if not isinstance(execution_budget,ExecutionBudget):raise ValueError('invalid_execution_budget')
    token=_scopes.set((*_scopes.get(),(math.inf if deadline is None else deadline,execution_budget,cancel_event,execution_budget.excluded if execution_budget is not None else 0)))
    try:
        require_execution_active()
        yield
    finally:_scopes.reset(token)


def remaining_seconds():
    deadline=current_execution_deadline()
    require_execution_active()
    return None if math.isinf(deadline) else deadline-time.monotonic()


def require_execution_active():
    from .host import HostError
    cancel=current_execution_cancel()
    if cancel is not None and cancel.is_set():raise HostError('request_cancelled')
    if time.monotonic()>=current_execution_deadline():raise HostError('request_timeout')
