"""Bounded durable snapshots of shared-archive text while generation is unfinished."""
import copy
import logging
import time

from open_webui.utils.care_queue_scope import CareQueueExecution, execution

log = logging.getLogger(__name__)
INCOMPLETE_KIND = 'prior_incomplete_ai_text_not_full_plan_or_patient_fact'


def incomplete(message):
    meta = message.get('meta') or {}
    generation = meta.get('care_generation') or {}
    return (message.get('done') is False or bool(message.get('error'))
        or generation.get('status') == 'interrupted'
        or any(isinstance(item, dict) and item.get('type') == 'message'
               and item.get('status') in ('in_progress', 'incomplete', 'failed', 'cancelled')
               for item in message.get('output') or []))


def interrupted_reply_patch(message, request_id, output):
    """Finishing a stopped protocol frame must not certify its partial prose."""
    meta = copy.deepcopy(message.get('meta') or {})
    meta['care_generation'] = {'status': 'interrupted', 'queue_request_id': request_id}
    return {'done': True, 'content': message.get('content', ''), 'output': output, 'meta': meta,
        'error': message.get('error') or {'content': '本次生成已中断，以下为未完成内容，不是完整方案。'}}


class StreamCheckpoint:
    def __init__(self, write=None, clock=time.monotonic):
        self.write = write; self.clock = clock; self.last_attempt = None; self.saved = None

    async def maybe(self, output):
        if self.write is None or not any(isinstance(item, dict) and item.get('type') == 'message'
            and any(isinstance(part, dict) and part.get('type') == 'output_text' and part.get('text')
                    for part in item.get('content', [])) for item in output):
            return False
        now = self.clock()
        if self.last_attempt is not None and now - self.last_attempt < 1:
            return False
        if output == self.saved:
            return False
        self.last_attempt = now
        snapshot = copy.deepcopy(output)
        try:
            if not await self.write(snapshot):
                raise RuntimeError('snapshot_not_committed')
        except Exception as error:
            log.error('Care unfinished response checkpoint failed error_type=%s', type(error).__name__)
            return False
        self.saved = snapshot
        return True


def queued_checkpoint(chat_id, write, *, clock=time.monotonic):
    scope = execution.get()
    bound = isinstance(scope, CareQueueExecution) and scope.chat_id == chat_id
    return StreamCheckpoint(write if bound else None, clock)
