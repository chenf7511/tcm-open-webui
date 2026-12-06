"""Restricted retained histories. Platform super-admin only, never model tools."""
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from open_webui.env import DATA_DIR
from open_webui.utils.care_platform import platform_admin
from open_webui.utils import care_history_store as store
from sqlalchemy import select
from uuid import uuid5,NAMESPACE_URL
from open_webui.internal.db import get_async_db
from open_webui.models.care_legacy import CareLegacyArchive
from open_webui.models.customer_purge import PurgeReceipt

router = APIRouter(dependencies=[Depends(platform_admin)])


def root(): return Path(DATA_DIR) / 'retained_history'


async def exclusions():
    async with get_async_db() as db:
        mapped=set((await db.scalars(select(CareLegacyArchive.source_case_id).where(CareLegacyArchive.namespace=='api.ican.vip'))).all())
        receipts={value for row in (await db.scalars(select(PurgeReceipt.record_ids))).all() for value in row}
    blocked=set()
    if receipts:
        try:
            with store.connect(root()) as db:
                for row in db.execute("SELECT id FROM records WHERE kind='tcm_cases'"):
                    if str(uuid5(NAMESPACE_URL,'care-legacy-v1:api.ican.vip:resident:'+row['id'])) in receipts:blocked.add(row['id'])
        except FileNotFoundError:pass
    return mapped,blocked


async def retained(identifier):
    _,blocked=await exclusions()
    if identifier in blocked:raise HTTPException(410,'该档案已在新平台永久删除，历史存档不会将其恢复')


def read(kind, identifier):
    try:return store.record(root(),kind,identifier)
    except (FileNotFoundError,KeyError):raise HTTPException(404,'未找到历史存档') from None
    except ValueError:raise HTTPException(409,'历史存档校验未通过') from None


@router.get('/status')
def status(response:Response):
    response.headers['Cache-Control']='private, no-store'
    try:return {'installed':True,**store.stats(root())}
    except FileNotFoundError:return {'installed':False}


@router.get('/cases')
async def cases(response:Response,q:str=Query('',max_length=80),page:int=Query(1,ge=1,le=100000)):
    response.headers['Cache-Control']='private, no-store'
    mapped,blocked=await exclusions()
    try:return {**store.catalog(root(),query=q,page=page,exclude_ids=sorted(mapped|blocked)),
        'already_migrated':len(mapped),'scope':'unassigned_retained_sources'}
    except FileNotFoundError:raise HTTPException(404,'历史存档尚未安装') from None


@router.get('/cases/{identifier}')
async def case(identifier:str,response:Response):
    await retained(identifier)
    from open_webui.utils.care_legacy import clinical_projection
    from open_webui.utils.care_legacy_conversation import conversation_documents
    source,row=read('tcm_cases',identifier)
    projection=clinical_projection(source['data'])
    response.headers['Cache-Control']='private, no-store'
    with store.connect(root()) as db:
        files=[dict(item) for item in db.execute('SELECT id,filename,available,sha256 FROM assets WHERE case_id=?',(identifier,))]
    return {'id':identifier,'name':row['name'],'source_sha256':row['sha256'],
        'source_updated_at':row['updated_at'],'owner_id':row['owner_id'],
        'boundary':'受限历史存档，仅超级管理员可见。原始内容及确认状态保留；尚未认定机构归属，不自动作为当前诊断或已采用方案。',
        'documents':conversation_documents(projection),'intake':{
            '原主诉与记录':projection.get('patient_text') or '',
            '原身份资料':projection.get('identity') or {},
            '原始采集资料':projection.get('current',{}).get('intake') or {},
            '原补充资料':projection.get('additional_profile') or {}},
        'files':files}


@router.get('/cases/{identifier}/original')
async def original(identifier:str,response:Response):
    await retained(identifier)
    source,row=read('tcm_cases',identifier)
    response.headers['Cache-Control']='private, no-store'
    return {'source':source,'sha256':row['sha256']}


@router.get('/cases/{identifier}/files/{asset_id}')
async def asset(identifier:str,asset_id:str):
    await retained(identifier)
    with store.connect(root()) as db:
        row=db.execute('SELECT * FROM assets WHERE case_id=? AND id=?',(identifier,asset_id)).fetchone()
        if not row or not row['available']:raise HTTPException(404,'原文件在来源中不可用')
        digest=row['sha256']
        if len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):raise HTTPException(409,'文件校验标识无效')
        path=(root()/'blobs'/digest).resolve()
        if path.parent!=(root()/'blobs').resolve() or not path.is_file():raise HTTPException(404,'原文件暂不可用')
        import hashlib
        checksum=hashlib.sha256()
        with path.open('rb') as stream:
            while chunk:=stream.read(1024*1024):checksum.update(chunk)
        if checksum.hexdigest()!=digest:raise HTTPException(409,'原文件校验未通过')
        return FileResponse(path,media_type='application/octet-stream',filename=Path(row['filename']).name,
            headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})
