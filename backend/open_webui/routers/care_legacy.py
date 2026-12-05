"""Protected historical archive view. Source identities are historical metadata only."""
import gzip
import hashlib
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from open_webui.internal.db import get_async_db, get_async_session
from open_webui.models.care_legacy import CareLegacyIdentity, CareLegacyArchive, CareLegacyRevision
from open_webui.routers.hospital import member, get_resident
from open_webui.utils.auth import get_admin_user
from open_webui.utils.care_legacy import raw_root

router = APIRouter()


@router.get('/api/v1/hospital/care/{resident_id}/legacy-conversation')
async def historical_conversation(resident_id: str, response: Response, user=Depends(member)):
    from open_webui.utils.care_legacy_conversation import conversation_documents, document_order
    response.headers['Cache-Control'] = 'no-store, private'
    async with get_async_db() as db:
        await get_resident(db, resident_id)
        rows = (await db.scalars(select(CareLegacyArchive).where(
            CareLegacyArchive.resident_id == resident_id).order_by(CareLegacyArchive.id))).all()
        documents = []
        for row in rows:
            for item in conversation_documents(row.sections):
                documents.append({**item, 'id': row.id + ':' + item['id'], 'archive_id': row.id,
                    'source_revision': row.source_revision, 'source_digest': row.source_digest,
                    'source_updated_at': row.source_updated_at, 'source': '岐元笔记'})
        documents.sort(key=document_order)
        return {'has_legacy_sources': bool(rows), 'documents': documents}


@router.get('/api/v1/hospital/care/{resident_id}/legacy')
async def history(resident_id: str, user=Depends(member)):
    async with get_async_db() as db:
        await get_resident(db,resident_id)
        rows=(await db.scalars(select(CareLegacyArchive).where(CareLegacyArchive.resident_id==resident_id))).all()
        result=[]
        for row in rows:
            versions=(await db.scalars(select(CareLegacyRevision).where(CareLegacyRevision.archive_id==row.id)
                .order_by(CareLegacyRevision.imported_at.desc()))).all()
            result.append({'id':row.id,'source':row.namespace,'source_case_id':row.source_case_id,
                'source_revision':row.source_revision,'source_digest':row.source_digest,'source_updated_at':row.source_updated_at,
                'imported_at':row.imported_at,'sections':row.sections,
                'versions':[{'id':item.id,'source_revision':item.source_revision,'source_digest':item.source_digest,
                    'imported_at':item.imported_at} for item in versions]})
        from open_webui.utils.customer_care import LABELS
        for item in result:
            item['field_labels'] = LABELS
        return result


@router.get('/api/v1/hospital/care/{resident_id}/legacy/{version_id}/original')
async def original(resident_id: str, version_id: str, user=Depends(member), admin=Depends(get_admin_user)):
    async with get_async_db() as db:
        await get_resident(db,resident_id)
        version=await db.get(CareLegacyRevision,version_id)
        archive=await db.get(CareLegacyArchive,version.archive_id) if version else None
        if not version or not archive or archive.resident_id!=resident_id:
            raise HTTPException(404,'未找到历史原始版本')
        path=(raw_root()/version.raw_file).resolve()
        if not path.is_relative_to(raw_root().resolve()) or not path.is_file():
            raise HTTPException(409,'历史原始版本暂不可用')
        # Verify without loading a full command/event cache into process memory.
        digest=hashlib.sha256()
        with gzip.open(path,'rb') as stream:
            while chunk:=stream.read(1024*1024):
                digest.update(chunk)
        if digest.hexdigest()!=version.source_digest:
            raise HTTPException(409,'历史原始版本校验未通过')
    def chunks():
        with gzip.open(path,'rb') as stream:
            while chunk:=stream.read(256*1024):
                yield chunk
    return StreamingResponse(chunks(),media_type='application/json',headers={'Cache-Control':'no-store, private',
        'Content-Disposition':'attachment; filename="legacy-'+version_id+'.json"'})
