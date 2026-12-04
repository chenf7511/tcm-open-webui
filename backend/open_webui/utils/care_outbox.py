"""At-least-once reload notifications; the database remains authoritative."""
import time
from uuid import uuid4
from sqlalchemy import select, delete
from open_webui.internal.db import get_async_db
from open_webui.models.care_outbox import CareOutbox


def add_event(db, chat_id, event_type='chat:reload'):
    db.add(CareOutbox(id=str(uuid4()), chat_id=chat_id, event_type=event_type,
        created_at=int(time.time()), attempts=0))


async def deliver_events():
    from open_webui.socket.main import sio
    async with get_async_db() as db:
        rows = (await db.scalars(select(CareOutbox).where(CareOutbox.delivered_at.is_(None))
            .order_by(CareOutbox.created_at).limit(20))).all()
        for row in rows:
            row.attempts += 1
            try:
                await sio.emit('events', {'chat_id': row.chat_id, 'data': {'type': row.event_type}},
                    room='chat:' + row.chat_id)
                row.delivered_at = int(time.time())
            except Exception:
                break
        await db.execute(delete(CareOutbox).where(CareOutbox.delivered_at < int(time.time()) - 86400))
        await db.commit()
