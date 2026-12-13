"""Account-authorized bindings to the single program-owned native SDK process.

Native persistence records execution events; canonical product messages remain
the product history authority. This layer neither runs an Agent Loop nor imports
or replays legacy messages on each prompt.
"""
import hashlib
import json
import re


class _NativeSourceFacts:
    """Bounded public SDK facts; product journal sequence numbers never enter here."""
    def __init__(self, session_id):
        self.session_id = session_id
        self.turn = self.start = self.end = None
        self.invalid = False

    @staticmethod
    def _integer(value):
        return type(value) is int and 0 <= value <= 9007199254740991

    def observe(self, event):
        if event.get('type') != 'native_event':
            return
        turn = event.get('turn')
        if turn is None:
            return
        if not self._integer(turn):
            self.invalid = True
            return
        if self.turn is None:
            self.turn = turn
        elif turn != self.turn:
            self.invalid = True
        seq = event.get('seq')
        if self._integer(seq):
            if event.get('event_type') == 'turn/start':
                if self.start is not None and self.start != seq:
                    self.invalid = True
                self.start = seq
            elif event.get('event_type') == 'turn/end':
                if self.end is not None and self.end != seq:
                    self.invalid = True
                self.end = seq

    def receipt(self, result):
        turn = None if self.invalid else self.turn
        sequence = ({'first_seq': self.start, 'last_seq': self.end}
                    if turn is not None and self.start is not None and self.end is not None
                    and self.start <= self.end else None)
        reason = ('ambiguous_or_invalid_turn' if self.invalid else 'missing_turn' if turn is None
                  else 'session_mismatch' if result.get('session_id') != self.session_id
                  else 'not_completed' if result.get('status') != 'completed' or result.get('ok') is not True
                  or not isinstance(result.get('output'), str) or not result['output'].strip() else None)
        return {'session_id': self.session_id, 'turn': turn, 'event_range': sequence,
                'completed': reason is None, 'reason': reason}


class NativeSessionService:
    def __init__(self, process, *, authorize, authorize_trial=None):
        if not callable(authorize) or not callable(getattr(process,'run',None)):
            raise ValueError('trusted_native_session_wiring_required')
        self.process=process
        self.authorize=authorize
        if authorize_trial is not None and not callable(authorize_trial):
            raise ValueError('trusted_native_trial_wiring_required')
        self.authorize_trial=authorize_trial

    @staticmethod
    def session_id(tenant,account,conversation_id):
        if any(not isinstance(value,str) or not value.strip() or len(value)>200
               for value in (tenant,account,conversation_id)):
            raise ValueError('explicit_native_session_identity_required')
        identity=json.dumps([tenant,account,conversation_id],ensure_ascii=True,separators=(',',':')).encode()
        return 'product-'+hashlib.sha256(identity).hexdigest()

    @staticmethod
    def trial_session_id(tenant, account, trial_id):
        if not isinstance(trial_id, str) or re.fullmatch(r'[0-9a-f]{32}', trial_id) is None:
            raise ValueError('explicit_native_trial_identity_required')
        # Reuse validation, but keep durable trial audit logs outside formal sessions.
        return 'trial-' + NativeSessionService.session_id(tenant, account, trial_id).removeprefix('product-')

    def fork(self, *, tenant, account, conversation_id, child_id, source):
        """Initialize one trusted branch; ordinary prompts still only send new input."""
        parent = self.session_id(tenant, account, conversation_id)
        child = self.session_id(tenant, account, child_id)
        def allowed():
            if self.authorize(tenant, account, conversation_id) is not True:
                raise PermissionError('native_session_not_found')
        allowed()
        boundary = source.get('event_range') if isinstance(source, dict) else None
        if (parent == child or not isinstance(source, dict) or source.get('session_id') != parent
                or not (source.get('completed') is True or source.get('inherited') is True)
                or not _NativeSourceFacts._integer(source.get('turn'))
                or not isinstance(boundary, dict)
                or not all(_NativeSourceFacts._integer(boundary.get(k)) for k in ('first_seq', 'last_seq'))
                or boundary['first_seq'] > boundary['last_seq']):
            raise ValueError('native_branch_boundary_unavailable')
        result = self.process.request('session/fork', {
            'source_session_id': parent, 'session_id': child, 'turn': source['turn'],
            'first_seq': boundary['first_seq'], 'last_seq': boundary['last_seq']})
        allowed()
        if (not isinstance(result, dict) or result.get('session_id') != child
                or result.get('source_session_id') != parent
                or result.get('boundary_seq') != boundary['last_seq'] or result.get('persisted') is not True):
            raise ValueError('native_branch_persistence_unconfirmed')
        return result

    def state(self, *, tenant, account, conversation_id):
        session_id = self.session_id(tenant, account, conversation_id)
        def allowed():
            if self.authorize(tenant, account, conversation_id) is not True:
                raise PermissionError('native_session_not_found')
        allowed()
        value = self.process.state(session_id)
        allowed()
        return value

    def run(self, *, tenant,account,conversation_id,messages,tools,execute,
            model_stream,timeout_s,max_rounds,on_event=None,cancel_event=None,
            model_capacity=None, execution_limits=None, model_capabilities=None, interaction=None, execution_budget=None, trial_id=None, command=None):
        trial = trial_id is not None
        if trial and conversation_id is not None:
            raise ValueError('native_trial_cannot_bind_conversation')
        session_id = (self.trial_session_id(tenant, account, trial_id) if trial
                      else self.session_id(tenant,account,conversation_id))

        def allowed():
            authorized = (callable(self.authorize_trial) and self.authorize_trial(tenant, account) is True
                          if trial else self.authorize(tenant,account,conversation_id) is True)
            if not authorized:
                raise PermissionError('native_session_not_found')

        allowed()
        if trial and cancel_event is not None and cancel_event.is_set():
            raise ValueError('native_trial_cancelled')
        if interaction is not None and not callable(interaction):
            raise ValueError('native_interaction_callback_required')
        if (not isinstance(messages,list) or not messages or not isinstance(messages[-1],dict)
                or messages[-1].get('role')!='user' or not isinstance(messages[-1].get('content'),(str,list))
                or (not messages[-1]['content'] and command is None)):
            raise ValueError('native_user_message_required')
        content=messages[-1]['content']
        if isinstance(content,list):
            # Inline image admission stays on the native public attachment service.
            # Reject unsupported sources before session creation or a process call.
            import re
            image=False
            for block in content:
                if not isinstance(block,dict): raise ValueError('native_user_message_required')
                if block.get('type')=='text' and set(block)=={'type','text'} and isinstance(block['text'],str): continue
                image=True
                url=block.get('image_url',{}).get('url') if isinstance(block.get('image_url'),dict) else None
                if (block.get('type')!='image_url' or set(block)-{'type','image_url'} or not isinstance(url,str)
                    or not re.fullmatch(r'data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/]+={0,2}',url)
                    or not isinstance(execution_limits,dict) or execution_limits.get('allow_images') is not True):
                    raise ValueError('native_user_message_required')
            if not image and isinstance(execution_limits,dict) and execution_limits.get('allow_text') is False:
                raise ValueError('native_user_message_required')
        system=[]
        for message in messages:
            if isinstance(message,dict) and message.get('role')=='system':
                if not isinstance(message.get('content'),str):
                    raise ValueError('native_system_message_invalid')
                system.append(message['content'])
        persisted=self.process.request('session/exists',{'session_id':session_id})
        if not isinstance(persisted,dict) or type(persisted.get('exists')) is not bool:
            raise ValueError('native_persistence_unconfirmed')
        if trial and persisted['exists']:
            raise PermissionError('native_trial_session_reuse_forbidden')

        def stream(body,remaining_s,on_chunk,*,native_purpose='ordinary'):
            if native_purpose not in ('ordinary','compaction'):
                raise ValueError('native_protocol_invalid')
            allowed()
            def publish(chunk):
                allowed()
                on_chunk(chunk)
            return (model_stream(body,remaining_s,publish,native_purpose='compaction')
                    if native_purpose=='compaction' else model_stream(body,remaining_s,publish))

        def call(name,args):
            allowed()
            return execute(name,args)

        def interact(payload, remaining_s, request_cancel):
            allowed()
            result = interaction(payload, remaining_s, request_cancel, authorize=allowed)
            allowed()
            return result

        source = _NativeSourceFacts(session_id)

        def event(value):
            allowed()
            source.observe(value)
            if on_event:on_event({**value,'schema_version':1,'session_id':session_id})

        try:
            result = self.process.run(session_id=session_id,restore=persisted['exists'],
                text=messages[-1]['content'],system='\n\n'.join(system),tools=tools,
                execute=call,model_stream=stream,timeout_s=timeout_s,max_rounds=max_rounds,
                on_event=event,cancel_event=cancel_event,
                **({} if model_capacity is None else {'model_capacity':model_capacity}),
                **({} if execution_limits is None else {'execution_limits':execution_limits}),
                **({} if model_capabilities is None else {'model_capabilities':model_capabilities}),
                **({} if interaction is None else {'interaction':interact}),
                **({} if execution_budget is None else {'execution_budget':execution_budget}),
                **({} if command is None else {'command':command}))

            allowed()
            return {**result, 'native_source': source.receipt(result)}
        finally:
            if trial:
                # SDK disposal drains and releases the live handle; durable audit remains.
                try:
                    closed = self.process.request('session/close', {'session_id': session_id})
                    if not isinstance(closed, dict) or closed.get('closed') is not True:
                        raise ValueError('native_trial_cleanup_unconfirmed')
                except Exception:
                    raise RuntimeError('native_trial_cleanup_failed') from None
