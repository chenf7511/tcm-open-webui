"""Destructive coverage runs ONLY against a disposable SQLite database.

Run in the QA image: python /tmp/customer_permanent_delete_smoke.py
No existing customer database, uploads, or vector store is used.
"""

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4


async def verify(root):
    from fastapi import FastAPI
    import httpx
    from sqlalchemy import delete, event, func, select, update
    from open_webui.internal.db import Base, async_engine, engine, get_async_db
    from open_webui.models.hospital import Feedback, Resident, ResidentEvent, WORKSPACE_GROUP, WORKSPACE_OWNER
    from open_webui.routers import hospital
    from open_webui.utils import customer_purge as purge
    from open_webui.models.customer_care import CareDocument, CareState, CareTask
    from open_webui.models.customer_purge import PurgeFileJob, PurgeReceipt
    from open_webui.models.chats import Chat, ChatFile
    from open_webui.models.chat_messages import ChatMessage
    from open_webui.models.files import File
    from open_webui.models.folders import Folder
    from open_webui.models.groups import Group
    from open_webui.models.knowledge import Knowledge, KnowledgeFile
    from open_webui.models.shared_chats import SharedChat
    from open_webui.models.feedbacks import Feedback as ChatFeedback
    from open_webui.models import messages  # channel_file.message_id FK target
    from open_webui.storage.provider import Storage, UPLOAD_DIR

    assert str(engine.url).endswith(str(root / 'test.db'))
    assert Path(UPLOAD_DIR).resolve().is_relative_to(root.resolve())
    # Enforce FKs in both the deletion and seed connections.
    for eng in (engine, async_engine.sync_engine):
        @event.listens_for(eng, 'connect')
        def foreign_keys(connection, _):
            connection.execute('PRAGMA foreign_keys=ON')
    Base.metadata.create_all(engine)
    now = int(time.time())
    actor = SimpleNamespace(id='synthetic-doctor', name='合成验证账号')
    app = FastAPI()
    app.state.redis = None
    app.include_router(hospital.router, prefix='/api/v1/hospital')
    app.dependency_overrides[hospital.member] = lambda: actor

    class Vectors:
        fail = False
        deleted = []

        async def delete(self, collection_name):
            if self.fail:
                raise RuntimeError('synthetic transient failure')
            self.deleted.append(collection_name)

    vectors = Vectors()
    sys.modules['open_webui.retrieval.vector.async_client'] = SimpleNamespace(ASYNC_VECTOR_DB_CLIENT=vectors)
    async with get_async_db() as db:
        db.add(Group(id=WORKSPACE_GROUP, name='Synthetic group'))
        await db.commit()

    async def seed(*, deleted=True, group=WORKSPACE_GROUP, attachments=False):
        rid, cid, folder_id, doc_id = [str(uuid4()) for _ in range(4)]
        row = Resident(id=rid, group_id=group, number=uuid4().hex[:12].upper(), name='合成删除验证',
                       folder_id=folder_id, chat_id=cid, summary='合成摘要', revision=2,
                       updated_at=now, updated_by=actor.id, deleted_at=now if deleted else None)
        async with get_async_db() as db:
            db.add(Folder(id=folder_id, user_id=WORKSPACE_OWNER, name='Synthetic folder', data={}, meta={}))
            db.add(Chat(id=cid, user_id=WORKSPACE_OWNER, folder_id=folder_id, chat={}, meta={}, archived=deleted))
            await db.flush()
            db.add(row)
            await db.flush()
            db.add(CareDocument(id=doc_id, resident_id=rid, kind='wellness', input_digest=doc_id,
                                source={}, body='合成方案', status='ready', author_id=actor.id,
                                author_name=actor.name, created_at=now, updated_at=now))
            await db.flush()
            db.add(CareState(resident_id=rid, intake={'synthetic': True}, revision=1, active_plan_id=doc_id))
            db.add(CareTask(id=str(uuid4()), resident_id=rid, plan_id=doc_id, question='合成跟进', due_at=now,
                            status='pending', revision=1, author_id=actor.id, author_name=actor.name,
                            created_at=now, updated_at=now))
            db.add(Feedback(id=str(uuid4()), resident_id=rid, body='合成反馈', author_id=actor.id,
                            author_name=actor.name, created_at=now))
            db.add(ResidentEvent(id=str(uuid4()), resident_id=rid, action='delete', actor_id=actor.id,
                                 actor_name=actor.name, reason='Synthetic fixture', revision=2, created_at=now))
            db.add(ChatMessage(id=str(uuid4()), chat_id=cid, role='user', content='合成原文'))
            db.add(SharedChat(id=str(uuid4()), chat_id=cid, user_id=actor.id, chat={'synthetic': True}))
            db.add(ChatFeedback(id=str(uuid4()), user_id=actor.id, type='rating', meta={'chat_id': cid},
                                snapshot={'chat': {'id': cid, 'history': 'Synthetic snapshot'}}, data={}))
            await db.commit()
        return row

    async def snapshot(client):
        response = await client.get('/api/v1/hospital/recycle-bin')
        return response.raise_for_status().json()

    def payload(row, **overrides):
        return dict(revision=row.revision, number=row.number, confirmed=True, request_id=str(uuid4()), **overrides)

    async def remove(client, row, body):
        return await client.request('DELETE', f'/api/v1/hospital/residents/{row.id}/purge', json=body)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://synthetic') as client:
        active = await seed(deleted=False)
        foreign = await seed(group='other-group')
        row = await seed()
        assert (await remove(client, active, payload(active))).status_code == 409
        assert (await remove(client, foreign, payload(foreign))).status_code == 404
        stale = payload(row); stale['revision'] -= 1
        response = await remove(client, row, stale)
        assert response.status_code == 409, response.text
        wrong = payload(row); wrong['number'] = 'wrong'
        assert (await remove(client, row, wrong)).status_code == 422
        unconfirmed = payload(row); unconfirmed['confirmed'] = False
        assert (await remove(client, row, unconfirmed)).status_code == 422
        print('PASS authorization scope, active guard, revision, number and explicit confirmation')

        # One exclusive file, one shared chat file, one knowledge file, one JSON-only reference.
        fids = [str(uuid4()) for _ in range(5)]
        async with get_async_db() as db:
            for fid in fids:
                path = Path(UPLOAD_DIR) / (fid + '.txt')
                path.write_text('Synthetic attachment')
                db.add(File(id=fid, user_id=WORKSPACE_OWNER, filename=path.name, path=str(path), data={'content': 'Synthetic parsed text'}))
            await db.flush()
            for fid in fids[:4]:
                db.add(ChatFile(id=str(uuid4()), user_id=actor.id, chat_id=row.chat_id, file_id=fid, created_at=now, updated_at=now))
            (await db.scalar(select(SharedChat).where(SharedChat.chat_id == row.chat_id))).chat = {'files': [{'id': fids[4]}]}
            db.add(ChatFile(id=str(uuid4()), user_id=actor.id, chat_id=active.chat_id, file_id=fids[1], created_at=now, updated_at=now))
            kb_id = str(uuid4())
            db.add(Knowledge(id=kb_id, user_id=actor.id, name='Synthetic KB', description='Synthetic', created_at=now, updated_at=now))
            await db.flush()
            db.add(KnowledgeFile(id=str(uuid4()), user_id=actor.id, knowledge_id=kb_id, file_id=fids[2], created_at=now, updated_at=now))
            (await db.get(Chat, active.chat_id)).chat = {'files': [{'id': fids[3]}]}
            await db.commit()
        body = payload(row)
        results = await asyncio.gather(remove(client, row, body), remove(client, row, body))
        assert all(r.status_code == 200 and r.json()['purged_count'] == 1 for r in results), [r.text for r in results]
        assert (await remove(client, active, body)).status_code == 409, 'Cannot reuse receipt on another target'
        async with get_async_db() as db:
            for model, column in ((Resident, Resident.id), (CareState, CareState.resident_id), (CareTask, CareTask.resident_id),
                                  (CareDocument, CareDocument.resident_id), (Feedback, Feedback.resident_id), (ResidentEvent, ResidentEvent.resident_id)):
                assert await db.scalar(select(func.count()).select_from(model).where(column == row.id)) == 0, model.__name__
            for model, column in ((Chat, Chat.id), (ChatFile, ChatFile.chat_id), (ChatMessage, ChatMessage.chat_id), (SharedChat, SharedChat.chat_id)):
                assert await db.scalar(select(func.count()).select_from(model).where(column == row.chat_id)) == 0, model.__name__
            assert await db.get(Folder, row.folder_id) is None
            assert await db.scalar(select(func.count()).select_from(ChatFeedback).where(ChatFeedback.meta['chat_id'].as_string() == row.chat_id)) == 0
            receipt = await db.get(PurgeReceipt, body['request_id'])
            assert receipt.record_ids == [row.id] and not hasattr(receipt, 'name')
            assert await db.get(File, fids[0]) is None
            assert await db.get(File, fids[4]) is None
            assert all([await db.get(File, fid) for fid in fids[1:4]])
        assert not (Path(UPLOAD_DIR) / (fids[0] + '.txt')).exists()
        assert not (Path(UPLOAD_DIR) / (fids[4] + '.txt')).exists()
        assert all((Path(UPLOAD_DIR) / (fid + '.txt')).exists() for fid in fids[1:4])
        print('PASS atomic associated-data purge, idempotent concurrent retry, shared-file preservation, physical cleanup')

        pending = await seed()
        retry_fid = str(uuid4())
        retry_path = Path(UPLOAD_DIR) / (retry_fid + '.txt'); retry_path.write_text('Synthetic retry file')
        async with get_async_db() as db:
            db.add(File(id=retry_fid, user_id=WORKSPACE_OWNER, filename=retry_path.name, path=str(retry_path)))
            await db.flush()
            db.add(ChatFile(id=str(uuid4()), user_id=actor.id, chat_id=pending.chat_id, file_id=retry_fid, created_at=now, updated_at=now))
            await db.commit()
        vectors.fail = True
        response = await remove(client, pending, payload(pending))
        assert response.status_code == 200 and response.json()['files_pending'] == 1, response.text
        async with get_async_db() as db:
            assert await db.get(Resident, pending.id) is None
            assert await db.get(PurgeFileJob, retry_fid)
            await db.execute(update(PurgeFileJob).where(PurgeFileJob.id == retry_fid).values(next_attempt_at=0))
            await db.commit()
        vectors.fail = False
        await purge.process_file_cleanup()
        assert not retry_path.exists()
        print('PASS durable failed attachment cleanup and later retry')

        # Simulate a model response arriving after the whole case was purged.
        from open_webui.utils.customer_care import generate_document
        generating = await seed(deleted=False)
        async with get_async_db() as db:
            document = await db.scalar(select(CareDocument).where(CareDocument.resident_id == generating.id))
            document.status = 'generating'
            document_id = document.id
            await db.commit()
        started, release = asyncio.Event(), asyncio.Event()

        async def completion(*args, **kwargs):
            started.set()
            await release.wait()
            return {'choices': [{'message': {'content': 'Synthetic delayed full result'}, 'finish_reason': 'stop'}]}

        previous_modules = {name: sys.modules.get(name) for name in ('open_webui.utils.chat', 'open_webui.utils.models')}
        sys.modules['open_webui.utils.chat'] = SimpleNamespace(generate_chat_completion=completion)
        sys.modules['open_webui.utils.models'] = SimpleNamespace(get_all_models=None)
        try:
            task = asyncio.create_task(generate_document(SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(MODELS={'synthetic': True}))), document_id, actor))
            await asyncio.wait_for(started.wait(), timeout=5)
            recycled = await client.request('DELETE', f'/api/v1/hospital/residents/{generating.id}', json={
                'revision': generating.revision, 'number': generating.number,
            })
            assert recycled.status_code == 200, recycled.text
            generating.revision = recycled.json()['resident']['revision']
            assert (await remove(client, generating, payload(generating))).status_code == 200
            release.set()
            await task
            async with get_async_db() as db:
                assert await db.scalar(select(func.count()).select_from(CareDocument).where(CareDocument.resident_id == generating.id)) == 0
        finally:
            release.set()
            for name, original in previous_modules.items():
                if original is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = original
        print('PASS late generation cannot recreate deleted documents or attempts')

        # Refuse unexpected native folder content atomically.
        occupied = await seed()
        extra_id = str(uuid4())
        async with get_async_db() as db:
            db.add(Chat(id=extra_id, user_id=WORKSPACE_OWNER, folder_id=occupied.folder_id, chat={}, meta={}))
            await db.commit()
        assert (await remove(client, occupied, payload(occupied))).status_code == 409
        async with get_async_db() as db:
            assert await db.get(Resident, occupied.id)
            await db.execute(delete(Chat).where(Chat.id == extra_id)); await db.commit()

        # The snapshot binds the entire list, including entries after the old 100-row limit.
        for _ in range(101):
            await seed()
        before = await snapshot(client)
        assert before['count'] == 102
        changed = await seed()
        bulk = {'snapshot': before['snapshot'], 'confirmation': '清空回收站', 'request_id': str(uuid4())}
        conflict = await client.post('/api/v1/hospital/recycle-bin/empty', json=bulk)
        assert conflict.status_code == 409
        assert (await snapshot(client))['count'] == 103, 'Conflict must leave every record intact'
        current = await snapshot(client)
        restored = await client.post(f'/api/v1/hospital/residents/{changed.id}/restore', json={
            'revision': changed.revision, 'number': changed.number,
        })
        assert restored.status_code == 200, restored.text
        bulk.update(snapshot=current['snapshot'], request_id=str(uuid4()))
        assert (await client.post('/api/v1/hospital/recycle-bin/empty', json=bulk)).status_code == 409
        current = await snapshot(client)
        bulk.update(snapshot=current['snapshot'], request_id=str(uuid4()))
        cleared = await client.post('/api/v1/hospital/recycle-bin/empty', json=bulk)
        assert cleared.status_code == 200 and cleared.json()['purged_count'] == current['count'], cleared.text
        assert (await snapshot(client))['count'] == 0
        assert (await client.post('/api/v1/hospital/recycle-bin/empty', json=bulk)).json()['purged_count'] == current['count']
        async with get_async_db() as db:
            assert await db.get(Resident, active.id) and await db.get(Resident, foreign.id)
            assert await db.get(Resident, changed.id), 'A restored record must survive bulk deletion'
            assert await db.scalar(select(func.count()).select_from(PurgeFileJob)) == 0
        print('PASS exact-list bulk purge above 100 entries, conflict rollback, retry and active/foreign preservation')
    await async_engine.dispose()
    engine.dispose()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='customer-purge-synthetic-') as directory:
        root = Path(directory)
        os.environ.update(DATA_DIR=str(root), DATABASE_URL='sqlite:///' + str(root / 'test.db'),
                          ENABLE_DB_MIGRATIONS='false', HOSPITAL_WORKSPACE_GROUP_ID='synthetic-group',
                          HOSPITAL_WORKSPACE_OWNER_ID='synthetic-vault', HOSPITAL_WORKSPACE_MODEL='synthetic', STORAGE_PROVIDER='local',
                          DATABASE_POOL_SIZE='5', WEBUI_SECRET_KEY='synthetic-not-a-real-secret')
        asyncio.run(verify(root))
    print('PASS disposable test database removed; existing QA customer data was never opened')
