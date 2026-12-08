"""Real migration and authorization-body regressions; native HTTP follows separately."""
import ast
from contextlib import asynccontextmanager
import importlib.util
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException
import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[1]


def functions(relative, names, namespace):
    path = ROOT / relative
    tree = ast.parse(path.read_text(encoding='utf-8'))
    selected = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
    assert len(selected) == len(names)
    exec(compile(ast.Module(selected, type_ignores=[]), str(path), 'exec'), namespace)
    return namespace


class AdoptionActorMigration(unittest.TestCase):
    def setUp(self):
        self.engine = sa.create_engine('sqlite:///:memory:')
        self.db = self.engine.connect()
        path = ROOT/'backend/open_webui/migrations/versions/b742ca9e204f_care_adoption_actor.py'
        spec = importlib.util.spec_from_file_location('actor_migration_under_test', path)
        self.subject = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.subject)
        self.subject.op = Operations(MigrationContext.configure(self.db))

    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def old(self, extra=''):
        self.db.exec_driver_sql('CREATE TABLE customer_care_document (id TEXT PRIMARY KEY, adopted_by TEXT, author_id TEXT, body TEXT'+extra+')')
        self.db.exec_driver_sql("INSERT INTO customer_care_document(id,adopted_by,author_id,body) VALUES ('one','same display name','original-author','literal {{user}} 😀'),('two','same display name','different-author','not adopted identity')")

    def rows(self):
        return self.db.exec_driver_sql('SELECT id,adopted_by,author_id,body FROM customer_care_document ORDER BY id').all()

    def schema(self):
        return self.db.exec_driver_sql("SELECT type,name,sql FROM sqlite_master ORDER BY name").all()

    def test_old_names_and_original_authors_never_backfill_actor(self):
        self.old(); before = self.rows(); self.subject.upgrade()
        self.assertEqual(before, self.rows())
        self.assertEqual(self.db.exec_driver_sql('SELECT adopted_by_user_id FROM customer_care_document ORDER BY id').all(), [(None,), (None,)])

    def test_repeat_preserves_first_recorded_actor_and_all_existing_data(self):
        self.old(); self.subject.upgrade()
        self.db.exec_driver_sql("UPDATE customer_care_document SET adopted_by_user_id='authenticated-adopter' WHERE id='one'")
        before = self.schema(), self.rows()
        self.subject.upgrade(); self.subject.upgrade()
        self.assertEqual(before, (self.schema(), self.rows()))
        self.assertEqual(self.db.exec_driver_sql("SELECT adopted_by_user_id FROM customer_care_document WHERE id='one'").scalar(), 'authenticated-adopter')

    def test_empty_legacy_table_supported(self):
        self.old(); self.db.exec_driver_sql('DELETE FROM customer_care_document'); self.subject.upgrade()
        self.assertEqual(self.rows(), [])

    def test_integer_collision_refused_without_row_or_schema_change(self):
        self.old(', adopted_by_user_id INTEGER'); before = self.schema(), self.rows()
        with self.assertRaisesRegex(RuntimeError, 'incompatible'): self.subject.upgrade()
        self.assertEqual(before, (self.schema(), self.rows()))

    def test_bounded_string_collision_refused_without_changing_known_actor(self):
        self.old(', adopted_by_user_id VARCHAR(8)')
        self.db.exec_driver_sql("UPDATE customer_care_document SET adopted_by_user_id='original' WHERE id='one'")
        before = self.schema(), self.rows()
        with self.assertRaisesRegex(RuntimeError, 'incompatible'): self.subject.upgrade()
        self.assertEqual(before, (self.schema(), self.rows()))
        self.assertEqual(self.db.exec_driver_sql("SELECT adopted_by_user_id FROM customer_care_document WHERE id='one'").scalar(), 'original')

    def test_nonnullable_collision_refused(self):
        self.old(", adopted_by_user_id TEXT NOT NULL DEFAULT 'invented'")
        before = self.schema(), self.rows()
        with self.assertRaises(RuntimeError): self.subject.upgrade()
        self.assertEqual(before, (self.schema(), self.rows()))

    def test_generated_text_collision_refused_without_changing_original_rows(self):
        self.old(', adopted_by_user_id TEXT GENERATED ALWAYS AS (NULL) VIRTUAL')
        before = self.schema(), self.rows()
        with self.assertRaisesRegex(RuntimeError, 'incompatible'): self.subject.upgrade()
        self.assertEqual(before, (self.schema(), self.rows()))

    def test_default_that_could_invent_historical_actor_is_refused(self):
        self.old(", adopted_by_user_id TEXT DEFAULT 'guessed-from-name'")
        before = self.schema(), self.rows()
        with self.assertRaises(RuntimeError): self.subject.upgrade()
        self.assertEqual(before, (self.schema(), self.rows()))

    def test_compatible_existing_nullable_actor_is_preserved(self):
        self.old(', adopted_by_user_id TEXT'); self.db.exec_driver_sql("UPDATE customer_care_document SET adopted_by_user_id='known' WHERE id='two'")
        before = self.schema(); self.subject.upgrade(); self.assertEqual(before, self.schema())
        self.assertEqual(self.db.exec_driver_sql("SELECT adopted_by_user_id FROM customer_care_document WHERE id='two'").scalar(), 'known')

    def test_readonly_failure_does_not_rewrite_legacy_rows(self):
        self.old(); before = self.schema(), self.rows(); self.db.exec_driver_sql('PRAGMA query_only=ON')
        with self.assertRaises(sa.exc.OperationalError): self.subject.upgrade()
        self.assertEqual(before, (self.schema(), self.rows()))

    def test_downgrade_refuses_loss_of_recorded_actors(self):
        self.old(); self.subject.upgrade(); before = self.schema()
        with self.assertRaisesRegex(RuntimeError, 'rollback'): self.subject.downgrade()
        self.assertEqual(before, self.schema())


class PurgeReceiptScope(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.Resident = type('Resident', (), {})
        self.Receipt = type('PurgeReceipt', (), {})
        self.resident = None
        self.receipt = SimpleNamespace(actor_id='original-doctor', record_ids=['deleted-record'], group_id='hospital-a')
        self.authorization = AsyncMock(return_value={'id': 'hospital-a'})
        self.lookups = []
        async def get(model, identifier):
            self.lookups.append((model.__name__, identifier))
            return self.resident if model is self.Resident else self.receipt
        @asynccontextmanager
        async def session(): yield SimpleNamespace(get=get)
        receipt_module = ModuleType('open_webui.models.customer_purge'); receipt_module.PurgeReceipt = self.Receipt
        workspace_module = ModuleType('open_webui.utils.care_workspace'); workspace_module.authorized_workspace = self.authorization
        self.patch = patch.dict(sys.modules, {'open_webui.models.customer_purge': receipt_module, 'open_webui.utils.care_workspace': workspace_module})
        self.patch.start()
        subject = functions('backend/open_webui/routers/hospital.py', {'purge_workspace'},
            {'HTTPException': HTTPException, 'Request': object, 'Resident': self.Resident, 'get_async_db': session})
        self.call = subject['purge_workspace']

    async def asyncTearDown(self): self.patch.stop()

    async def denied(self, actor='original-doctor', record='deleted-record', hospital='hospital-a'):
        with self.assertRaises(HTTPException) as caught: await self.call(actor, record, 'receipt-request', hospital)
        self.assertEqual(caught.exception.status_code, 404)

    async def test_deleted_target_original_actor_reauthorizes_current_hospital(self):
        self.assertEqual(await self.call('original-doctor', 'deleted-record', 'receipt-request', 'hospital-a'), {'id':'hospital-a'})
        self.authorization.assert_awaited_once_with('original-doctor', 'hospital-a')

    async def test_receipt_can_resolve_exact_target_without_header(self):
        await self.call('original-doctor', 'deleted-record', 'receipt-request', None)
        self.authorization.assert_awaited_once_with('original-doctor', 'hospital-a')

    async def test_other_actor_cannot_scope_from_receipt(self):
        await self.denied(actor='different-nurse'); self.authorization.assert_not_awaited()

    async def test_same_actor_different_target_cannot_scope_from_receipt(self):
        await self.denied(record='other-record'); self.authorization.assert_not_awaited()

    async def test_wrong_explicit_hospital_is_rejected_before_authorization(self):
        await self.denied(hospital='hospital-b'); self.authorization.assert_not_awaited()

    async def test_missing_receipt_cannot_grant_access(self):
        self.receipt = None; await self.denied(); self.authorization.assert_not_awaited()

    async def test_malformed_saved_record_ids_do_not_grant_access(self):
        for value in (None, 'deleted-record', {'deleted-record': True}):
            self.receipt.record_ids = value; await self.denied()
        self.authorization.assert_not_awaited()

    async def test_revoked_current_membership_rejects_even_original_actor(self):
        self.authorization.side_effect = HTTPException(404, 'No current hospital access')
        await self.denied(); self.authorization.assert_awaited_once_with('original-doctor', 'hospital-a')

    async def test_existing_target_uses_actual_hospital_and_current_access(self):
        self.resident = SimpleNamespace(group_id='hospital-a')
        await self.call('authorized-nurse', 'deleted-record', 'unrelated-receipt', 'hospital-a')
        self.assertEqual(self.lookups, [('Resident', 'deleted-record')])
        self.authorization.assert_awaited_once_with('authorized-nurse', 'hospital-a')


class DocumentActorProjection(unittest.TestCase):
    def card(self, actor=None):
        row = SimpleNamespace(id='document', kind='wellness', status='ready', body='unaltered original',
            adopted_body='selected subset', adopted_at=1, adopted_by='shared display name', adopted_by_user_id=actor,
            author_id='original-draft-author', author_name='shared display name', source={}, created_at=0)
        return functions('backend/open_webui/utils/customer_care.py', {'document_card'}, {})['document_card'](row)

    def test_missing_legacy_actor_stays_unknown_even_with_creator_and_same_name(self):
        card = self.card(); self.assertIsNone(card['adopted_by_user_id'])
        self.assertEqual(card['author_id'], 'original-draft-author')

    def test_explicit_adopter_and_original_author_are_distinct(self):
        card = self.card('authenticated-adopter')
        self.assertEqual(card['adopted_by_user_id'], 'authenticated-adopter')
        self.assertEqual(card['author_id'], 'original-draft-author')
        self.assertEqual(card['body'], 'unaltered original'); self.assertEqual(card['adopted_body'], 'selected subset')


class ExpertSnapshotProvenance(unittest.TestCase):
    def project(self, name, **namespace):
        from open_webui.utils.care_workflow import clinical_source
        namespace['clinical_source'] = clinical_source
        tree = ast.parse((ROOT/'backend/open_webui/utils/care_expert.py').read_text(encoding='utf-8'))
        freeze = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'freeze_snapshot')
        nodes = [n for n in ast.walk(freeze) if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
        self.assertEqual(len(nodes), 1)
        exec(compile(ast.Module(nodes, type_ignores=[]), 'care_expert.py', 'exec'), namespace)
        return namespace[name]

    def test_expert_packet_keeps_legacy_actor_unknown_and_explicit_adopter_separate(self):
        raw = 'literal {{USER}} 😀 ' + 'source original '*700
        common = dict(id='one', kind='wellness', body=raw,
            source={'raw': raw, '_display_workflow': {'adopted_plan': {'body': 'display only'}}}, status='ready',
            adopted_body='selected subset', adopted_by='same display name', adopted_at=1,
            created_at=0, author_id='draft-initiator', author_name='same display name')
        legacy = SimpleNamespace(**common, adopted_by_user_id=None)
        current = SimpleNamespace(**{**common, 'id':'two'}, adopted_by_user_id='actual-adopter')
        rows = self.project('records', documents=[legacy, current])
        self.assertNotIn('adopted_by_user_id', rows[0])
        self.assertEqual(rows[1]['adopted_by_user_id'], 'actual-adopter')
        for row in rows:
            self.assertEqual(row['author_id'], 'draft-initiator')
            self.assertEqual(row['body'], raw); self.assertEqual(row['source'], {'raw': raw})

    def test_expert_packet_preserves_full_recorded_response_without_claiming_execution(self):
        text = 'reported, not verified or effective; '*500
        response = {'body': text, 'author':'same display name', 'actor_id':'response-operator',
                    'source':'team_report', 'recording_event':'response_saved', 'causal_claim':'not_established'}
        task = SimpleNamespace(id='task', plan_id='plan', question='record changes', due_at=1,
            status='completed', response=response, author_id='question-creator', author_name='same display name',
            created_at=0, updated_at=2, revision=2)
        rows = self.project('followup_records', followups=[task])
        self.assertEqual(rows[0]['response'], response)
        self.assertNotEqual(rows[0]['author_id'], rows[0]['response']['actor_id'])
        self.assertEqual(rows[0]['response']['body'], text)
        self.assertEqual(rows[0]['response']['causal_claim'], 'not_established')


class ExpertSnapshotDatabase(unittest.IsolatedAsyncioTestCase):
    """Exercise the complete snapshot function and real ORM selection, not its projection AST."""

    async def asyncSetUp(self):
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from sqlalchemy.orm import declarative_base

        base = declarative_base()
        namespace = {'Base': base, **{key: getattr(sa, key) for key in (
            'BigInteger', 'Column', 'ForeignKey', 'Integer', 'JSON', 'Text', 'UniqueConstraint')}}
        for relative, names in (
            ('backend/open_webui/models/customer_care.py', {'CareState', 'CareDocument', 'CareTask'}),
            ('backend/open_webui/models/care_queue.py', {'CareChatRequest'}),
            ('backend/open_webui/models/care_legacy.py', {'CareLegacyArchive'}),
        ):
            path = ROOT / relative
            tree = ast.parse(path.read_text(encoding='utf-8'))
            nodes = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name in names]
            self.assertEqual(len(nodes), len(names))
            exec(compile(ast.Module(nodes, type_ignores=[]), str(path), 'exec'), namespace)
        self.models = SimpleNamespace(**{name: namespace[name] for name in (
            'CareState', 'CareDocument', 'CareTask', 'CareChatRequest', 'CareLegacyArchive')})
        residents = sa.Table('hospital_resident', base.metadata, sa.Column('id', sa.Text, primary_key=True))
        self.engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with self.engine.begin() as db:
            await db.run_sync(base.metadata.create_all)
            await db.execute(residents.insert(), [{'id': 'selected'}, {'id': 'other'}])
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.directory = tempfile.TemporaryDirectory()
        self.resident = SimpleNamespace(id='selected', chat_id='selected-chat', group_id='hospital-a',
            name='fictional archive', number='SYNTHETIC', summary='literal {{user}} 😀', revision=3)
        self.user = SimpleNamespace(id='requester')
        chat = SimpleNamespace(chat={'history': {'currentId': None}})

        def module(name, **values):
            result = ModuleType(name); result.__dict__.update(values); return result

        self.patches = patch.dict(sys.modules, {
            'open_webui.models.customer_care': module('open_webui.models.customer_care',
                **{name: getattr(self.models, name) for name in ('CareState', 'CareDocument', 'CareTask')}),
            'open_webui.models.care_legacy': module('open_webui.models.care_legacy',
                CareLegacyArchive=self.models.CareLegacyArchive),
            'open_webui.models.chats': module('open_webui.models.chats', Chats=SimpleNamespace(
                get_chat_by_id=AsyncMock(return_value=chat), has_chat_access=AsyncMock(return_value=True))),
            'open_webui.models.users': module('open_webui.models.users', Users=SimpleNamespace(
                get_users_by_user_ids=AsyncMock(return_value=[]))),
            'open_webui.models.files': module('open_webui.models.files', Files=SimpleNamespace()),
            'open_webui.storage.provider': module('open_webui.storage.provider', Storage=SimpleNamespace()),
            'open_webui.utils.access_control.files': module('open_webui.utils.access_control.files',
                has_access_to_file=AsyncMock(return_value=True)),
            'open_webui.utils.customer_care': module('open_webui.utils.customer_care', conversation_branch=lambda value: []),
            'open_webui.utils.care_context_budget': module('open_webui.utils.care_context_budget',
                original_chat_payload=lambda value: dict(value)),
        })
        self.patches.start()
        self.freeze = functions('backend/open_webui/utils/care_expert.py', {'freeze_snapshot'}, {
            'get_async_db': self.sessions, 'select': sa.select, 'CareChatRequest': self.models.CareChatRequest,
            'HTTPException': HTTPException, 'time': __import__('time'),
            'snapshot_root': lambda: Path(self.directory.name),
        })['freeze_snapshot']

    async def asyncTearDown(self):
        self.patches.stop()
        await self.engine.dispose()
        self.directory.cleanup()

    async def test_full_snapshot_has_all_statuses_beyond_ui_limits_and_is_frozen(self):
        import json

        text = 'software observation, not proof of execution {{user}} 😀\n' * 150
        intake = {'history': {'state': 'unknown', 'recorded_by_user_id': 'intake-operator', 'confirmed': False}}
        async with self.sessions() as db:
            db.add(self.models.CareState(resident_id='selected', intake=intake, revision=4))
            for identifier, resident_id, kind, status, actor in (
                ('legacy-note', 'selected', 'intake', 'ready', None),
                ('new-plan', 'selected', 'wellness', 'adopted', 'adopter'),
                ('failed-plan', 'selected', 'wellness', 'failed', 'excluded'),
                ('guidance', 'selected', 'guidance', 'ready', 'excluded'),
                ('other-plan', 'other', 'wellness', 'ready', 'other-operator'),
            ):
                db.add(self.models.CareDocument(id=identifier, resident_id=resident_id, kind=kind,
                    input_digest=identifier, source={'literal': text, '_display_workflow': {'sha256':'display-only'}}, status=status, body=text,
                    adopted_body=text, adopted_at=2, adopted_by='shared display name',
                    adopted_by_user_id=actor, author_id='draft-initiator', author_name='shared display name',
                    created_at=1, updated_at=2))
            for index in reversed(range(62)):
                status = ('pending', 'completed', 'cancelled')[index % 3]
                response = None if status == 'pending' else {
                    'body': text, 'author': 'shared display name', 'causal_claim': 'not_established',
                    **({'actor_id': 'response-operator', 'recording_event': 'response_saved'
                       if status == 'completed' else 'task_cancelled'} if index != 1 else {}),
                }
                db.add(self.models.CareTask(id=f'task-{index:03}', resident_id='selected', plan_id='new-plan',
                    question='software-only followup', due_at=index, status=status, response=response,
                    author_id='question-creator', author_name='shared display name', created_at=index // 2,
                    updated_at=2, revision=2))
            db.add(self.models.CareTask(id='other-task', resident_id='other', plan_id='other-plan',
                question='must not leak', due_at=0, status='completed', response={'body': 'OTHER_ARCHIVE'},
                author_id='other-author', author_name='other', created_at=0, updated_at=0, revision=1))
            await db.commit()
        with patch('time.time', return_value=100):
            packet = await self.freeze(self.resident, self.user, 'first', True)
        archive = packet['sections']['archive']; tasks = archive['recorded_followups']
        self.assertEqual([task['id'] for task in tasks], [f'task-{index:03}' for index in range(62)])
        self.assertEqual({task['status'] for task in tasks}, {'pending', 'completed', 'cancelled'})
        self.assertIsNone(tasks[0]['response'])
        self.assertNotIn('actor_id', tasks[1]['response'])
        for task in tasks:
            if task['response']:
                self.assertEqual(task['response']['body'], text)
                self.assertEqual(task['response']['causal_claim'], 'not_established')
        self.assertEqual(tasks[2]['response']['actor_id'], 'response-operator')
        self.assertEqual(tasks[2]['author_id'], 'question-creator')
        self.assertEqual(archive['reported_intake'], intake)
        self.assertIn('不证明', archive['followup_boundary'])
        documents = {item['id']: item for item in packet['sections']['documents']}
        self.assertEqual(set(documents), {'legacy-note', 'new-plan'})
        self.assertNotIn('adopted_by_user_id', documents['legacy-note'])
        self.assertEqual(documents['new-plan']['adopted_by_user_id'], 'adopter')
        self.assertEqual(documents['new-plan']['author_id'], 'draft-initiator')
        self.assertEqual(documents['new-plan']['body'], text)
        self.assertEqual(documents['new-plan']['source'], {'literal': text})
        async with self.sessions() as db:
            original = await db.get(self.models.CareDocument, 'new-plan')
            self.assertEqual(original.source['_display_workflow'], {'sha256': 'display-only'})
        frozen = json.dumps(packet, ensure_ascii=False, sort_keys=True)
        self.assertNotIn('_display_workflow', frozen)
        async with self.sessions() as db:
            original = await db.get(self.models.CareDocument, 'new-plan')
            original.source = {**original.source, '_display_workflow': {'sha256':'changed-display'}}
            await db.commit()
        with patch('time.time', return_value=100):
            unchanged = await self.freeze(self.resident, self.user, 'display-change', True)
        self.assertEqual(json.dumps(unchanged, ensure_ascii=False, sort_keys=True), frozen)
        self.assertNotIn('OTHER_ARCHIVE', frozen)
        async with self.sessions() as db:
            task = await db.get(self.models.CareTask, 'task-002')
            task.response = {'body': 'later record', 'actor_id': 'later-operator'}
            await db.commit()
        later = await self.freeze(self.resident, self.user, 'second', False)
        self.assertEqual(later['sections']['archive']['recorded_followups'][2]['response']['body'], 'later record')
        self.assertEqual(json.dumps(packet, ensure_ascii=False, sort_keys=True), frozen)

    async def test_empty_archive_has_no_invented_state_documents_or_followups(self):
        packet = await self.freeze(self.resident, self.user, 'empty', False)
        archive = packet['sections']['archive']
        self.assertEqual(archive['reported_intake'], {})
        self.assertIsNone(archive['intake_revision'])
        self.assertEqual(archive['recorded_followups'], [])
        self.assertEqual(packet['sections']['documents'], [])
        self.assertEqual(packet['sections']['conversation'], [])
        self.assertEqual(packet['sections']['attachments'], [])
        self.assertFalse(packet['includes_assistant_messages'])


if __name__ == '__main__': unittest.main()
