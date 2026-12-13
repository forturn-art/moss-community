"""One bounded retry of uncommitted native tool JSON; bridge validation stays strict."""
from copy import deepcopy

from .host_model_service import HostModelError


class NativeModelRecovery:
    """Owned by one user run, never shared between runs or model selections."""
    def __init__(self):
        self.used = False

    def stream(self, body, call, on_chunk, *, remaining, cancelled, failed_attempt):
        request = deepcopy(body)
        while True:
            if cancelled():
                raise HostModelError('cancelled')
            available = remaining()
            if available <= 0:
                raise HostModelError('model_timeout')
            pending = []
            forwarded = False

            def emit(chunk):
                nonlocal forwarded
                # Text keeps its usual streaming behavior. Once any frame is
                # committed to the SDK, this attempt can never be replayed.
                pending.append(deepcopy(chunk))
                if forwarded or chunk.get('type') == 'text-delta':
                    forwarded = True
                    for frame in pending:
                        on_chunk(frame)
                    pending.clear()

            try:
                result = call(request, emit, available)
            except HostModelError as error:
                retryable = (str(error) == 'invalid_model_output'
                    and error.bridge_code == 'INVALID_MODEL_OUTPUT'
                    and error.bridge_param == 'output.tool_call.arguments.json_syntax.tool_calls')
                if (not retryable or self.used or forwarded or cancelled() or remaining() < 5):
                    raise
                self.used = True
                failed_attempt()  # Preserve the first failed/unknown usage.
                request = deepcopy(body)
                request['messages'] = list(request.get('messages') or []) + [{
                    'role':'system',
                    'content':'上一模型响应的工具参数不是合法JSON，已拒绝且未执行任何该响应的工具。请重新生成本次响应：工具参数须为严格JSON对象，只使用本轮可用工具；不得重做已成功执行的历史操作。'}]
                continue
            for frame in pending:
                on_chunk(frame)
            return result
