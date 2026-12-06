"""Bounded durable snapshots of shared-archive text while generation is unfinished."""
import copy
import logging
import time

from open_webui.utils.care_queue_scope import CareQueueExecution, execution

log = logging.getLogger(__name__)
INCOMPLETE_KIND = 'prior_incomplete_ai_text_not_full_plan_or_patient_fact'


def queued_request_id(chat_id):
    scope = execution.get()
    return scope.request_id if isinstance(scope, CareQueueExecution) and scope.chat_id == chat_id else None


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


def cancelled_reply_patch(chat_id, message, output, usage=None):
    """A queued user stop must remain visibly incomplete after the protocol ends."""
    patch = {'done': True, 'output': output}
    if usage:
        patch['usage'] = {**usage, 'incomplete': True}
    request_id = queued_request_id(chat_id)
    if request_id:
        patch.update(interrupted_reply_patch(message or {}, request_id, output))
        # The final cancelled output can be longer than the last checkpoint.
        # Let native persistence derive its text from that output, not stale prose.
        patch.pop('content', None)
    return patch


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
    bound = queued_request_id(chat_id) is not None
    return StreamCheckpoint(write if bound else None, clock)
