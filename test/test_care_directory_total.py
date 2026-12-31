"""Exercise the actual directory route with SQLite and synthetic institution scopes."""
import ast
from pathlib import Path
import unicodedata
import unittest

from fastapi import Depends, FastAPI, Query
from httpx import ASGITransport, AsyncClient
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base


class Resident(declarative_base()):
    __tablename__ = 'hospital_resident'
    id = sa.Column(sa.String, primary_key=True)
    group_id = sa.Column(sa.String)
    name = sa.Column(sa.String)
    number = sa.Column(sa.String)
    updated_at = sa.Column(sa.Integer)
    deleted_at = sa.Column(sa.Integer)
    revision = 1
    chat_id = ''


class DirectoryTotalTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_async_engine('sqlite+aiosqlite://')
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as conn:
            await conn.run_sync(Resident.metadata.create_all)
        self.session = async_sessionmaker(engine)
        self.hospital = 'a'

        async def db():
            async with self.session() as session:
                yield session

        # Load just the route and its helpers without importing the full chat/model stack.
        app = FastAPI()
        path = Path(__file__).resolve().parents[1] / 'backend/open_webui/routers/hospital.py'
        module = ast.parse(path.read_text(encoding='utf-8'))
        module.body = [node for node in module.body
                       if getattr(node, 'name', '') in {'card', 'normalize_number', 'list_residents'}]
        exec(compile(module, str(path), 'exec'), dict(
            router=app, Query=Query, Depends=Depends, member=lambda: 'staff', get_async_session=db,
            workspace_group=lambda: self.hospital, Resident=Resident, unicodedata=unicodedata,
            select=sa.select, func=sa.func, or_=sa.or_,
        ))
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url='http://test')
        self.addAsyncCleanup(self.client.aclose)

    async def directory(self, **params):
        result = await self.client.get('/residents', params={'include_total': True, **params})
        return result.raise_for_status().json()

    async def test_limit_search_and_legacy_response(self):
        async with self.session.begin() as session:
            await session.execute(sa.insert(Resident), [
                dict(id=str(i), group_id='a', number=f'QA-{i}', name='同名示例', updated_at=i)
                for i in range(1001)
            ])
        result = await self.directory()
        self.assertEqual((len(result['records']), result['total']), (1000, 1001))
        match = await self.directory(q='qa-0')
        self.assertEqual(([r['id'] for r in match['records']], match['total']), (['0'], 1001))
        self.assertEqual(await self.directory(q='不存在'), {'records': [], 'total': 1001})
        legacy = await self.client.get('/residents', params={'q': 'qa-0'})
        self.assertEqual(legacy.json(), match['records'])

    async def test_current_institution_only_and_recycle_restore(self):
        self.assertEqual(await self.directory(), {'records': [], 'total': 0})
        async with self.session.begin() as session:
            session.add_all([Resident(id=i, group_id=i, name='示例', number='QA') for i in ('a', 'b')])
        self.assertEqual((await self.directory())['total'], 1)
        for deleted_at, expected in [(10, 0), (None, 1)]:
            async with self.session.begin() as session:
                await session.execute(sa.update(Resident).where(Resident.id == 'a').values(deleted_at=deleted_at))
            self.assertEqual((await self.directory())['total'], expected)
            self.assertEqual((await self.directory(q='缺省'))['total'], expected)
            self.assertEqual((await self.directory(deleted=True))['total'], 1 - expected)
        self.hospital = 'b'
        result = await self.directory(q='QA')
        self.assertEqual((result['total'], result['records'][0]['hospital_id']), (1, 'b'))
