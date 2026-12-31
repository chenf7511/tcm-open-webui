"""Exercise actual history-tool handler with an isolated DB/identity adapter.

This is a handler contract test, not a real HTTP/database authorization test.
"""
import ast
from contextlib import asynccontextmanager
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from test_care_context import context
from open_webui.utils.care_privacy import Projection
from context_synthetic_cases import source_rows


class Query:
    def __eq__(self, other):
        return self

    def where(self, *args):
        return self


class ToolContracts(unittest.IsolatedAsyncioTestCase):
    def handler(self, *, hospital='synthetic-hospital', deleted=False):
        row = SimpleNamespace(**source_rows()[0])
        resident = SimpleNamespace(name='虚构甲某', number='QY-ABCDEF0123', id='synthetic-client', chat_id='chat', group_id=hospital,
                                   deleted_at=1 if deleted else None)
        database = SimpleNamespace(scalar=AsyncMock(return_value=resident),
            scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [row])))
        @asynccontextmanager
        async def get_db():
            yield database
        model = SimpleNamespace(chat_id=Query(), resident_id=Query(), hospital_id=Query())
        authorized = AsyncMock()
        namespace = {'Projection': Projection, 'Request': object, 'select': lambda *args: Query(), 'get_async_db': get_db,
            'JSONCodec': json, 'Resident': model, 'CareLegacyArchive': model,
            'authorized_workspace': authorized, 'explicit_workspace': lambda: {'id': 'synthetic-hospital'},
            'canonical': context.canonical, 'sha': lambda text: __import__('hashlib').sha256(text.encode()).hexdigest(),
            'read_source_page': context.read_source_page, 'source_objects': context.source_objects,
            'digest': context.digest}
        tree = ast.parse((Path(__file__).resolve().parents[1] / 'backend/open_webui/tools/care.py').read_text(encoding='utf-8'))
        function = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'read_care_archive_history')
        class RemoveImports(ast.NodeTransformer):
            def visit_ImportFrom(self, node):
                return None
        function = RemoveImports().visit(function)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), '<actual-history-tool>', 'exec'), namespace)
        return namespace['read_care_archive_history'], authorized, database

    async def test_missing_identity_denied_before_database(self):
        handler, authorized, database = self.handler()
        result = json.loads(await handler(__chat_id__='chat'))
        self.assertIn('error', result)
        database.scalar.assert_not_awaited()
        authorized.assert_not_awaited()

    async def test_other_hospital_or_deleted_denied_before_source_query(self):
        for kwargs in ({'hospital': 'other'}, {'deleted': True}):
            handler, authorized, database = self.handler(**kwargs)
            result = json.loads(await handler(__chat_id__='chat', __user__={'id': 'doctor'}))
            self.assertIn('error', result)
            authorized.assert_not_awaited()
            database.scalars.assert_not_awaited()

    async def test_catalog_and_original_document_read_use_same_scope(self):
        handler, authorized, _ = self.handler()
        common = {'__chat_id__': 'chat', '__user__': {'id': 'doctor'}}
        manifest = json.loads(await handler(**common))
        entry = next(item for item in manifest['archives'][0]['source_catalog'] if item['kind'] == 'wellness')
        result = json.loads(await handler(section=entry['ref'], archive_id='synthetic-archive',
            expected_sha256=entry['content_sha256'], **common))
        self.assertEqual(json.loads(result['text']), {'plan': '合成康养原文'})
        self.assertTrue(result['returned_full_source'])
        authorized.assert_awaited_with('doctor', 'synthetic-hospital')

    async def test_foreign_source_id_denied(self):
        handler, _, _ = self.handler()
        result = json.loads(await handler(section='document:wellness:wellness', archive_id='foreign',
            __chat_id__='chat', __user__={'id': 'doctor'}))
        self.assertIn('error', result)

    async def test_old_section_ref_and_checksum_remain_compatible(self):
        handler, _, _ = self.handler()
        result = json.loads(await handler(section='current.clinical_state', archive_id='synthetic-archive',
            __chat_id__='chat', __user__={'id': 'doctor'}))
        self.assertIn('facts', json.loads(result['text']))
        self.assertEqual(result['source_revision'], 1)

    async def test_changed_archive_state_rejected_even_when_body_unchanged(self):
        handler, _, _ = self.handler()
        result = json.loads(await handler(section='document:wellness:wellness', archive_id='synthetic-archive',
            expected_source_digest='previous-state', __chat_id__='chat', __user__={'id': 'doctor'}))
        self.assertTrue(result['source_changed'])


if __name__ == '__main__':
    unittest.main()
