"""Real migration and authorization-body regressions; native HTTP follows separately."""
import ast
from contextlib import asynccontextmanager
import importlib.util
from pathlib import Path
import sys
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

    def test_nonnullable_collision_refused(self):
        self.old(", adopted_by_user_id TEXT NOT NULL DEFAULT 'invented'")
        before = self.schema(), self.rows()
        with self.assertRaises(RuntimeError): self.subject.upgrade()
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
        tree = ast.parse((ROOT/'backend/open_webui/utils/care_expert.py').read_text(encoding='utf-8'))
        freeze = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'freeze_snapshot')
        nodes = [n for n in ast.walk(freeze) if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
        self.assertEqual(len(nodes), 1)
        exec(compile(ast.Module(nodes, type_ignores=[]), 'care_expert.py', 'exec'), namespace)
        return namespace[name]

    def test_expert_packet_keeps_legacy_actor_unknown_and_explicit_adopter_separate(self):
        raw = 'literal {{USER}} 😀 ' + 'source original '*700
        common = dict(id='one', kind='wellness', body=raw, source={'raw': raw}, status='ready',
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


if __name__ == '__main__': unittest.main()
