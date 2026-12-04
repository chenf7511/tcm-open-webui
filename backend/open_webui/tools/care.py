"""Read-only hospital-scoped tools. Source records never become instructions."""
from typing import Optional
from fastapi import Request
from sqlalchemy import select
from open_webui.internal.db import get_async_db
from open_webui.utils.json_codec import JSONCodec


async def search_hospital_context(query: str, count: int = 3, __user__: dict = None) -> str:
    """Search this hospital's confirmed knowledge and related original case reports.

    Other clients' reports or expert opinions are references, never facts about
    the current client. Conditions and source confirmation states still apply.

    :param query: Clinical topic or exact words to look up in the current hospital
    :param count: Maximum related case references, between one and five
    :return: Hospital-scoped knowledge versions and attributed original references
    """
    from open_webui.utils.care_workspace import explicit_workspace
    from open_webui.utils.hospital_knowledge import hospital_context
    workspace = explicit_workspace()
    if not workspace or not __user__:
        return JSONCodec.dumps({'error':'Hospital scope is required'})
    result = await hospital_context(workspace['id'], __user__['id'], query[:4000])
    result['related_case_reports'] = result['related_case_reports'][:max(1,min(5,count))]
    return JSONCodec.dumps(result,ensure_ascii=False)


async def read_care_archive_history(section: str = 'manifest', archive_id: str = '', offset: int = 0,
    limit: int = 12000, __chat_id__: str = None, __user__: dict = None) -> str:
    """Read original historical clinical sections of the CURRENT archive.

    Start with section=manifest. Choose its archive_id and exact section ref.
    Read chunks until complete=true; next_offset gives the next position. Source
    hashes and original confirmation statuses are retained. Operational caches,
    credentials and unrelated clients are never exposed by this tool.

    :param section: manifest, or the exact clinical section ref returned by manifest
    :param archive_id: Archive id from the current archive's manifest
    :param offset: Character offset for exact canonical JSON chunks
    :param limit: Maximum characters, between 1000 and 20000
    :return: Manifest or an exact source chunk with hash and explicit completeness
    """
    from open_webui.models.hospital import Resident
    from open_webui.models.care_legacy import CareLegacyArchive
    from open_webui.utils.care_workspace import authorized_workspace, explicit_workspace
    from open_webui.utils.care_expert import canonical, sha
    if not __user__ or not __chat_id__ or not explicit_workspace():
        return JSONCodec.dumps({'error':'An active hospital archive is required'})
    async with get_async_db() as db:
        resident = await db.scalar(select(Resident).where(Resident.chat_id==__chat_id__))
        if not resident or resident.deleted_at is not None or resident.group_id != explicit_workspace()['id']:
            return JSONCodec.dumps({'error':'Archive not found'})
        await authorized_workspace(__user__['id'],resident.group_id)
        rows=(await db.scalars(select(CareLegacyArchive).where(CareLegacyArchive.resident_id==resident.id))).all()
        if section=='manifest':
            result=[]
            for row in rows:
                refs=[key for key in row.sections if row.sections[key]]
                refs.extend('current.'+key for key in row.sections.get('current',{}) if row.sections['current'][key])
                result.append({'archive_id':row.id,'source_case_id':row.source_case_id,'source_revision':row.source_revision,
                    'source_digest':row.source_digest,'updated_at':row.source_updated_at,'section_refs':refs})
            return JSONCodec.dumps({'archives':result,'boundary':'Historical AI outputs are not verified facts; retain source dates and adoption states.'},ensure_ascii=False)
        row=next((item for item in rows if item.id==archive_id),None)
        if not row:
            return JSONCodec.dumps({'error':'Historical source not found in current archive'})
        value=row.sections
        for key in section.split('.'):
            if not isinstance(value,dict) or key not in value:
                return JSONCodec.dumps({'error':'Section not found'})
            value=value[key]
        content=canonical(value)
        if not 0<=offset<=len(content):
            return JSONCodec.dumps({'error':'Invalid source offset'})
        end=min(len(content),offset+max(1000,min(20000,limit)))
        return JSONCodec.dumps({'text':content[offset:end],'next_offset':end if end<len(content) else None,
            'complete':end==len(content),'total_characters':len(content),'section_sha256':sha(content),
            'source_digest':row.source_digest,'source_revision':row.source_revision},ensure_ascii=False)
