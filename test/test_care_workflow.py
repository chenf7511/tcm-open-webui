"""Real SQLite workflow selection, immutable document snapshots and final payload proof."""
import ast
from copy import deepcopy
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from contextlib import asynccontextmanager, nullcontext

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base
from open_webui.utils.care_workflow import freeze, load, clinical_source, for_document

ROOT = Path(__file__).resolve().parents[1]


class WorkflowDatabase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        base = declarative_base()
        ns = {'Base': base, **{key: getattr(sa, key) for key in (
            'JSON', 'BigInteger', 'Boolean', 'Column', 'ForeignKey', 'Integer', 'Text', 'UniqueConstraint')}}
        for relative, names in [('customer_care.py', {'CareState', 'CareDocument', 'CareTask'}),
                                ('care_expert.py', {'CareExpertRequest', 'CareExpertVersion'})]:
            path = ROOT / 'backend/open_webui/models' / relative
            nodes = [n for n in ast.parse(path.read_text(encoding='utf-8')).body
                     if isinstance(n, ast.ClassDef) and n.name in names]
            exec(compile(ast.Module(nodes, type_ignores=[]), str(path), 'exec'), ns)
        self.models = SimpleNamespace(**{k: ns[k] for k in (
            'CareState', 'CareDocument', 'CareTask', 'CareExpertRequest', 'CareExpertVersion')})
        residents = sa.Table('hospital_resident', base.metadata, sa.Column('id', sa.Text, primary_key=True))
        self.engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with self.engine.begin() as connection:
            await connection.run_sync(base.metadata.create_all)
            await connection.execute(residents.insert(), [{'id': 'own'}, {'id': 'other'}])
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        def module(name, fields):
            m = ModuleType(name);m.__dict__.update({k: ns[k] for k in fields});return m
        self.patches = patch.dict(sys.modules, {
            'open_webui.models.customer_care': module('open_webui.models.customer_care',
                ['CareState', 'CareDocument', 'CareTask']),
            'open_webui.models.care_expert': module('open_webui.models.care_expert',
                ['CareExpertRequest', 'CareExpertVersion'])})
        self.patches.start()
        self.original = '仅采用记录，不采用药物。\n保留原话 {{user}} <script>例子</script> 😀'
        async with self.sessions() as db:
            db.add(self.models.CareState(resident_id='own', intake={}, revision=1, active_plan_id='plan'))
            for identifier, resident in [('plan', 'own'), ('foreign', 'other')]:
                db.add(self.models.CareDocument(id=identifier, resident_id=resident, kind='wellness',
                    input_digest=identifier, source={}, status='ready', body='原生成完整稿含未采用项目',
                    adopted_body=self.original if resident == 'own' else 'FOREIGN', adopted_at=2,
                    adopted_by='同名操作者', adopted_by_user_id='doctor-id', author_id='draft-author',
                    author_name='同名操作者', created_at=1, updated_at=2))
            for n in range(62):
                db.add(self.models.CareTask(id=f'task-{n:03}', resident_id='own', plan_id='plan',
                    question='仅记录执行原文', due_at=n, status=('pending', 'completed', 'cancelled')[n % 3],
                    response=None if n % 3 == 0 else {'body': '已记录一次，尚无疗效证据。\n'*600,
                        'author': '同名操作者', 'actor_id': 'nurse-id', 'recorded_at': 3,
                        'recording_event': 'response_saved', 'causal_claim': 'not_established'},
                    author_id='doctor-id', author_name='同名操作者', created_at=1, updated_at=2, revision=1))
            for identifier, resident in [('own-review', 'own'), ('other-review', 'other')]:
                db.add(self.models.CareExpertRequest(id=identifier, hospital_id='hospital', resident_id=resident,
                    target_id='target', reviewer_id='reviewer', requester_id='doctor-id', requester_name='同名操作者',
                    question='合成测试', snapshot={}, snapshot_digest='digest', status='delivered', created_at=1, updated_at=2))
                for version in (1, 2):
                    db.add(self.models.CareExpertVersion(id=identifier+str(version), request_id=identifier,
                        version=version, body='意见原文另行保留', body_digest='original-body-digest', author_id='expert-id',
                        created_at=1, delivered_at=2 if version == 1 else None, comparison='matched', compared_by='doctor-id',
                        clinical_use='selected', clinical_note='只使用记录部分，其余待讨论。', clinical_actor='doctor-id'))
            await db.commit()

    async def asyncTearDown(self):
        self.patches.stop()
        await self.engine.dispose()

    async def read(self):
        async with self.sessions() as db:return await load(db, 'own')

    async def test_exact_partial_adoption_full_response_and_actual_actor_without_foreign_or_undelivered(self):
        snapshot = await self.read()
        self.assertEqual(snapshot['adopted_plan']['body'], self.original)
        self.assertNotIn('原生成完整稿', json.dumps(snapshot, ensure_ascii=False))
        self.assertEqual(len(snapshot['followups']), 62)
        response = next(t['response'] for t in snapshot['followups'] if t['response'])
        self.assertEqual(response['body'], '已记录一次，尚无疗效证据。\n'*600)
        self.assertEqual(response['actor_id'], 'nurse-id')
        self.assertEqual(response['causal_claim'], 'not_established')
        self.assertEqual(len(snapshot['expert_reviews']), 1)
        self.assertEqual(snapshot['expert_reviews'][0]['clinical_note'], '只使用记录部分，其余待讨论。')
        self.assertNotIn('FOREIGN', json.dumps(snapshot))
        self.assertEqual(snapshot, await self.read())  # no wall-clock churn

    async def test_frozen_document_survives_new_plan_response_and_expert_use_changes(self):
        before = await self.read()
        async with self.sessions() as db:
            db.add(self.models.CareDocument(id='report', resident_id='own', kind='wellness', input_digest='report',
                source={'_display_workflow': before}, body='原始模型稿', status='ready',
                author_id='doctor-id', author_name='同名操作者', created_at=3, updated_at=3))
            plan = await db.get(self.models.CareDocument, 'plan');plan.adopted_body='新的明确采用正文'
            task = await db.get(self.models.CareTask, 'task-001');task.response={'body': '新的报告原文'}
            opinion = await db.get(self.models.CareExpertVersion, 'own-review1');opinion.clinical_note='新的使用范围'
            await db.commit()
        after = await self.read()
        self.assertNotEqual(after['sha256'], before['sha256'])
        async with self.sessions() as db:
            saved = await db.get(self.models.CareDocument, 'report')
            self.assertEqual(saved.source['_display_workflow'], before)
            self.assertEqual(saved.body, '原始模型稿')

    async def test_foreign_active_plan_reference_rejected(self):
        async with self.sessions() as db:
            state = await db.get(self.models.CareState, 'own');state.active_plan_id='foreign';await db.commit()
        with self.assertRaisesRegex(ValueError, 'Invalid adopted'):
            await self.read()

    async def test_empty_archive_stays_empty_without_inferred_execution(self):
        async with self.sessions() as db: snapshot = await load(db, 'missing')
        self.assertIsNone(snapshot['adopted_plan']);self.assertEqual(snapshot['followups'], [])
        self.assertEqual(snapshot['expert_reviews'], [])

    async def test_unadopted_or_wrong_kind_plan_rejected_and_dangling_reference_stays_empty(self):
        for values in ({'kind': 'intake'}, {'adopted_at': None}, {'adopted_body': None}):
            with self.subTest(values=values):
                async with self.sessions() as db:
                    plan = await db.get(self.models.CareDocument, 'plan')
                    plan.kind='wellness';plan.adopted_at=2;plan.adopted_body=self.original
                    for key, value in values.items():setattr(plan, key, value)
                    await db.commit()
                with self.assertRaisesRegex(ValueError, 'Invalid adopted'):
                    await self.read()
        async with self.sessions() as db:
            state = await db.get(self.models.CareState, 'own');state.active_plan_id='missing'
            await db.commit()
        self.assertIsNone((await self.read())['adopted_plan'])

    async def test_all_followups_are_scoped_and_sorted_with_delivered_expert_versions_only(self):
        async with self.sessions() as db:
            db.add(self.models.CareTask(id='foreign-task', resident_id='other', plan_id='foreign',
                question='FOREIGN TASK', due_at=0, status='pending', response=None,
                author_id='foreign', author_name='foreign', created_at=1, updated_at=999, revision=1))
            task = await db.get(self.models.CareTask, 'task-000');task.updated_at=3
            version = await db.get(self.models.CareExpertVersion, 'own-review2');version.delivered_at=4
            await db.commit()
        snapshot = await self.read()
        self.assertEqual([t['id'] for t in snapshot['followups']],
            ['task-000'] + [f'task-{n:03}' for n in range(61, 0, -1)])
        self.assertEqual([v['version'] for v in snapshot['expert_reviews']], [2, 1])
        self.assertNotIn('FOREIGN TASK', json.dumps(snapshot))

    async def test_retired_jobs_never_regenerate_or_backfill_history(self):
        # Run the real worker entry point and document SQL; replace transport/auth only.
        import asyncio, logging
        from fastapi import HTTPException
        from starlette.requests import Request
        path = ROOT/'backend/open_webui/utils/care_queue.py'
        nodes = [n for n in ast.parse(path.read_text(encoding='utf8')).body
                 if isinstance(n, ast.AsyncFunctionDef) and n.name == 'execute']
        care_path = ROOT/'backend/open_webui/utils/customer_care.py'
        functions = [n for n in ast.parse(care_path.read_text(encoding='utf8')).body
                     if isinstance(n, ast.FunctionDef) and n.name in ('digest', 'material_fingerprint')]
        import hashlib
        clinical = {'json': json, 'hashlib': hashlib}
        exec(compile(ast.Module(functions, type_ignores=[]), str(care_path), 'exec'), clinical)
        resident_model = object()
        resident = SimpleNamespace(id='own', chat_id='chat', group_id='hospital', deleted_at=None)
        sessions = self.sessions
        @asynccontextmanager
        async def database():
            async with sessions() as session:
                class Database:
                    def __getattr__(inner, name):return getattr(session, name)
                    async def get(inner, model, identifier):
                        return resident if model is resident_model else await session.get(model, identifier)
                yield Database()
        def module(name, **fields):
            item=ModuleType(name);item.__dict__.update(fields);return item
        finish, notify, emit = AsyncMock(), AsyncMock(), AsyncMock()
        namespace={'asyncio':asyncio, 'log':logging.getLogger(__name__), 'Request':Request,
            'HTTPException':HTTPException, 'get_async_db':database, 'Resident':resident_model,
            'select':sa.select, 'authorized_workspace':AsyncMock(return_value=object()),
            'CareQueueExecution':lambda *args: object(), 'hospital_scope':lambda *args:nullcontext(),
            'execution_scope':lambda *args:nullcontext(), 'finish':finish, 'notify':notify}
        exec(compile(ast.Module(nodes,type_ignores=[]),str(path),'exec'),namespace)
        user=SimpleNamespace(id='doctor-id', name='同名操作者', role='user')
        snapshot=AsyncMock()
        async def generate(request, document_id, actor):
            async with sessions() as db:
                document=await db.get(self.models.CareDocument,document_id)
                self.assertEqual(document.source['_display_workflow'],await load(db,'own'))
                document.body='fresh model draft';document.status='ready';await db.commit()
        generation=AsyncMock(side_effect=generate)
        with patch.dict(sys.modules,{
            'open_webui.models.users':module('open_webui.models.users',Users=SimpleNamespace(get_user_by_id=AsyncMock(return_value=user))),
            'open_webui.models.auths':module('open_webui.models.auths',Auths=SimpleNamespace(get_auth_by_id=AsyncMock(return_value=SimpleNamespace(active=True,session_stamp='session')))),
            'open_webui.models.chats':module('open_webui.models.chats',Chats=SimpleNamespace(get_chat_by_id=AsyncMock(return_value=object()))),
            'open_webui.utils.subagents':module('open_webui.utils.subagents',_build_request=AsyncMock(return_value=SimpleNamespace(state=SimpleNamespace()))),
            'open_webui.utils.session_records':module('open_webui.utils.session_records',has_pending_tool_approval=lambda value:False),
            'open_webui.main':module('open_webui.main',chat_completion=AsyncMock()),
            'open_webui.utils.customer_care':module('open_webui.utils.customer_care',generate_document=generation,
                source_snapshot=snapshot, material_fingerprint=clinical['material_fingerprint']),
            'open_webui.utils.care_queue_scope':module('open_webui.utils.care_queue_scope',guard_execution=AsyncMock()),
            'open_webui.socket.main':module('open_webui.socket.main',sio=SimpleNamespace(emit=emit))}):
            historical=freeze({'id':'previous-plan','body':'先前采用范围'},[],[])
            for mode in ('fresh','frozen-reuse','legacy-reuse','invalid-current'):
                with self.subTest(mode=mode):
                    source={'fixture_mode':mode};snapshot.return_value=deepcopy(source)
                    fingerprint=clinical['material_fingerprint'](source)
                    async with sessions() as db:
                        db.add(self.models.CareDocument(id=mode,resident_id='own',kind='wellness',
                            input_digest=mode,source={},status='generating',body='',author_id=user.id,
                            author_name=user.name,created_at=5,updated_at=5))
                        if mode in ('frozen-reuse','legacy-reuse'):
                            db.add(self.models.CareDocument(id=mode+'-prior',resident_id='own',kind='wellness',
                                input_digest=mode+'-prior',source={'material_digest':fingerprint,
                                    **({'_display_workflow':historical} if mode=='frozen-reuse' else {})},
                                status='ready',body='original model draft',author_id=user.id,
                                author_name=user.name,created_at=4,updated_at=4))
                        await db.commit()
                    job={'id':'job-'+mode,'actor_id':user.id,'session_stamp':'session','hospital_id':'hospital',
                         'resident_id':'own','fence':1,'kind':'document','payload':{'document_id':mode}}
                    await namespace['execute'](SimpleNamespace(),job)
                    finish.assert_awaited_with(job,'failed','旧后台生成任务已停用，请在会话中重新发起')
                    async with sessions() as db:
                        saved=await db.get(self.models.CareDocument,mode)
                        self.assertEqual(saved.source,{})
                        self.assertEqual(saved.body,'')
                        if mode in ('frozen-reuse','legacy-reuse'):
                            prior=await db.get(self.models.CareDocument,mode+'-prior')
                            self.assertEqual(prior.body,'original model draft')
                            self.assertEqual(prior.source.get('_display_workflow'),historical if mode=='frozen-reuse' else None)
            generation.assert_not_awaited()

    async def test_archive_read_checks_access_before_loading_workflow_and_returns_exact_snapshot(self):
        import time
        from fastapi import HTTPException
        path=ROOT/'backend/open_webui/routers/customer_care.py'
        node=next(n for n in ast.parse(path.read_text(encoding='utf8')).body
                  if isinstance(n,ast.AsyncFunctionDef) and n.name=='read_care')
        node.decorator_list=[];node.args.defaults=[ast.Constant(None)]
        ast.fix_missing_locations(node)
        db=SimpleNamespace(execute=AsyncMock(),commit=AsyncMock(),
            scalars=AsyncMock(return_value=SimpleNamespace(all=lambda:[])),
            scalar=AsyncMock(return_value=None),get=AsyncMock(return_value=None))
        @asynccontextmanager
        async def database():yield db
        access=AsyncMock(side_effect=HTTPException(404,'not accessible'))
        records=AsyncMock(return_value=await self.read())
        state=AsyncMock(return_value=SimpleNamespace(active_plan_id=None,revision=1,intake={}))
        chat=sa.table('chat_message',*[sa.column(k) for k in ('id','chat_id','role')])
        namespace={'get_async_db':database,'get_resident':access,'state_for':state,
            'CareDocument':self.models.CareDocument,'CareTask':self.models.CareTask,'ChatMessage':chat.c,
            'select':sa.select,'update':sa.update,'time':time,'workflow_records':records,
            'source_snapshot':AsyncMock(return_value={'client':{},'conversation_digest':'original'}),
            'material_fingerprint':lambda source:'original','catalogue':lambda:{},
            'collection_card':lambda progress:{},'intake_progress_id':lambda identifier:'progress',
            'followup_candidates':AsyncMock(return_value=[]),'document_card':lambda row:None,
            'task_card':lambda row:None}
        exec(compile(ast.Module([node],type_ignores=[]),str(path),'exec'),namespace)
        user=SimpleNamespace(id='doctor-id')
        with self.assertRaises(HTTPException):await namespace['read_care']('own',user)
        records.assert_not_awaited();state.assert_not_awaited();db.execute.assert_not_awaited()
        access.side_effect=None;access.return_value=SimpleNamespace(chat_id='chat',summary='',revision=1)
        result=await namespace['read_care']('own',user)
        records.assert_awaited_once_with(db,'own')
        self.assertEqual(result['workflow_state'],records.return_value)

    async def test_reused_body_keeps_original_evidence_and_old_reports_are_not_backfilled(self):
        before=await self.read()
        reused=SimpleNamespace(source={'_display_workflow':before})
        async with self.sessions() as db:
            plan=await db.get(self.models.CareDocument,'plan');plan.adopted_body='新的范围';await db.commit()
            self.assertNotEqual((await for_document(db,'own'))['sha256'],before['sha256'])
            snapshot=await for_document(db,'own',reused)
            self.assertEqual(snapshot,before)
            snapshot['adopted_plan']['body']='修改视图不改存储'
            self.assertEqual(reused.source['_display_workflow'],before)
            self.assertIsNone(await for_document(db,'own',SimpleNamespace(source={})))

    async def test_streamed_plan_preserves_exact_prose_and_frozen_evidence_without_inference(self):
        from open_webui.utils import care_streaming as stream
        from open_webui.utils.care_queue_scope import CareQueueExecution, execution_scope
        from uuid import uuid4
        import hashlib
        path=ROOT/'backend/open_webui/utils/customer_care.py'
        nodes=[n for n in ast.parse(path.read_text(encoding='utf8')).body
               if isinstance(n,ast.FunctionDef) and n.name in {'digest','material_fingerprint'}]
        clinical={'json':json,'hashlib':hashlib}
        exec(compile(ast.Module(nodes,type_ignores=[]),str(path),'exec'),clinical)
        frozen={'reported_intake':{'concern':'原始资料'},'recent_conversation':[],
                'conversation_material_digest':'before'}
        current={**deepcopy(frozen),'reported_intake':{'concern':'生成期间新增资料'},
                 'recent_conversation':[{'content':'原始问询'}],'conversation_material_digest':'completed'}
        reply={'id':str(uuid4()),'role':'assistant','done':True,'content':'## 原始分析\n中文与单位 1.25 mL\n', 'meta':{}}
        resident=SimpleNamespace(id='own',chat_id='chat')
        user=SimpleNamespace(id='doctor-id',name='同名操作者')
        request=SimpleNamespace(state=SimpleNamespace(care_source_snapshot=frozen))
        sessions=self.sessions
        @asynccontextmanager
        async def database():
            async with sessions() as db:yield db
        def module(name,**fields):
            item=ModuleType(name);item.__dict__.update(fields);return item
        persisted=AsyncMock()
        with patch.dict(sys.modules,{
            'open_webui.internal.db':module('open_webui.internal.db',get_async_db=database),
            'open_webui.models.customer_care':self.models,
            'open_webui.models.chat_messages':module('open_webui.models.chat_messages',ChatMessages=SimpleNamespace(upsert_message=persisted)),
            'open_webui.utils.customer_care':module('open_webui.utils.customer_care',source_snapshot=AsyncMock(return_value=current),**clinical)}), \
            patch('open_webui.utils.care_queue_scope.guard_execution', new=AsyncMock()), \
            execution_scope(CareQueueExecution('stream-request', 'own', 'chat', 1)):
            for _ in range(2):await stream.finish_reply(request,resident,user,reply,'wellness')
        identifier=stream.document_id(reply['id'],'wellness',resident_id='own')
        async with sessions() as db:
            saved=await db.get(self.models.CareDocument,identifier)
            self.assertEqual(saved.body,reply['content'])
            self.assertEqual(saved.source['reported_intake'],frozen['reported_intake'])
            self.assertEqual(saved.source['conversation_material_digest'],'completed')
            self.assertEqual(saved.source['_display_workflow'],await load(db,'own'))
            self.assertEqual(saved.source['_stream_generation']['reply_message_id'],reply['id'])
            self.assertEqual(saved.status,'ready')
        meta=persisted.await_args.args[3]['meta']
        self.assertFalse(meta['care_stream']['source_unchanged'])
        self.assertEqual(meta['care_result']['document_id'],identifier)


class DisplayBoundary(unittest.TestCase):
    def test_frozen_records_are_independent_and_checksum_changes_for_recorded_evidence(self):
        plan={'body':'原文','adopted_by_user_id':'doctor'}
        tasks=[{'response':{'body':'原始回执'}}]
        snapshot=freeze(plan,tasks,[])
        plan['body']='later';tasks[0]['response']['body']='later'
        self.assertEqual(snapshot['adopted_plan']['body'],'原文')
        self.assertEqual(snapshot['followups'][0]['response']['body'],'原始回执')
        reordered=freeze({'adopted_by_user_id':'doctor','body':'原文'},snapshot['followups'],[])
        self.assertEqual(snapshot['sha256'],reordered['sha256'])
        self.assertNotEqual(snapshot['sha256'],freeze(plan,tasks,[])['sha256'])

    def test_document_response_uses_only_saved_evidence_and_legacy_documents_have_none(self):
        path=ROOT/'backend/open_webui/utils/customer_care.py'
        nodes=[n for n in ast.parse(path.read_text(encoding='utf8')).body
               if isinstance(n,ast.FunctionDef) and n.name=='document_card']
        namespace={};exec(compile(ast.Module(nodes,type_ignores=[]),str(path),'exec'),namespace)
        row=SimpleNamespace(id='report',kind='wellness',status='ready',body='model draft',
            adopted_body=None,adopted_at=None,adopted_by=None,author_id='author',author_name='author',created_at=1,
            source={'_display_workflow':freeze({'body':'原采用正文'},[],[])})
        self.assertEqual(namespace['document_card'](row)['workflow_state'],row.source['_display_workflow'])
        row.source={}
        self.assertIsNone(namespace['document_card'](row)['workflow_state'])

    def test_display_snapshot_never_changes_model_json_or_adoption_material(self):
        path=ROOT/'backend/open_webui/utils/customer_care.py'
        names={'digest','material_fingerprint','material_is_current'}
        nodes=[n for n in ast.parse(path.read_text(encoding='utf8')).body if isinstance(n,ast.FunctionDef) and n.name in names]
        import hashlib
        namespace={'json':json,'hashlib':hashlib}
        exec(compile(ast.Module(nodes,type_ignores=[]),str(path),'exec'),namespace)
        original={'client':{'id':'fictional'},'recent_conversation':[{'content':'原文 <script> 保留'}],
                  'active_plan':{'body':'仅记录'},'followups':[{'response':{'body':'未知'}}]}
        enriched={**deepcopy(original),'_display_workflow':freeze({'body':'只部分采用'},[],[])}
        self.assertEqual(json.dumps(clinical_source(enriched),ensure_ascii=False),json.dumps(original,ensure_ascii=False))
        self.assertEqual(namespace['material_fingerprint'](enriched),namespace['material_fingerprint'](original))
        self.assertEqual(enriched['_display_workflow']['adopted_plan']['body'],'只部分采用')
        enriched['material_digest']=namespace['material_fingerprint'](original)
        self.assertTrue(namespace['material_is_current'](enriched,original,'unused'))
        original['active_plan']['body']='后来明确更正'
        self.assertFalse(namespace['material_is_current'](enriched,original,'unused'))
