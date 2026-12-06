from contextvars import ContextVar
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass(frozen=True)
class CareQueueExecution:
    request_id: str
    resident_id: str
    chat_id: str
    fence: int


execution = ContextVar('care_queue_execution', default=None)


def bound_request_id(chat_id,resident_id):
    current=execution.get()
    if isinstance(current,CareQueueExecution) and (current.chat_id,current.resident_id)==(chat_id,resident_id):
        return current.request_id
    return None


@contextmanager
def execution_scope(value):
    token=execution.set(value)
    try:
        yield
    finally:
        execution.reset(token)


async def guard_execution(db, chat_id):
    current=execution.get()
    if current is None or current.chat_id != chat_id:
        return
    from sqlalchemy import select
    from fastapi import HTTPException
    from open_webui.models.care_queue import CareChatLane
    from open_webui.models.hospital import Resident
    resident=await db.get(Resident,current.resident_id)
    lane=await db.scalar(select(CareChatLane).where(CareChatLane.resident_id==current.resident_id).with_for_update())
    if resident is None or resident.deleted_at is not None or lane is None or lane.active_request_id != current.request_id or lane.fence != current.fence:
        raise HTTPException(409,'该次生成的执行权已失效，旧结果不会写回档案')
