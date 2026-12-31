"""Source-bound hospital knowledge; patient examples never become current facts."""
import re
from sqlalchemy import or_, select, cast, Text, case
from open_webui.internal.db import get_async_db
from open_webui.models.care_workspace import HospitalWorkspace, HospitalKnowledge
from open_webui.utils.care_workspace import authorized_workspace


async def sources_available(db, hospital_id, sources):
    from open_webui.models.hospital import Resident
    from open_webui.models.chat_messages import ChatMessage
    for source in sources:
        resident = await db.get(Resident, source.get('resident_id'))
        if not resident or resident.group_id != hospital_id or resident.deleted_at is not None:
            return False
        message_id = source.get('message_id','')
        message = await db.scalar(select(ChatMessage).where(ChatMessage.chat_id == resident.chat_id,
            ChatMessage.id.in_([message_id, resident.chat_id+'-'+message_id])))
        if not message:
            return False
        content = message.content if isinstance(message.content,str) else ''
        if source.get('quote') and source['quote'] not in content:
            return False
    return True


def keywords(query):
    result = []
    stop = {'什么', '没有', '情况', '方案', '一个', '谢谢', '希望', '可以', '最近', '现在', '医生', '我们', '一下', '怎么', '这个', '给我', '给出', '一份', '关于', '如何', '分析', '建议'}
    for word in re.findall(r'[\u4e00-\u9fff]{2,}|[A-Za-z0-9_-]{2,}', query or ''):
        parts = ([word] if len(word) <= 5 else []) + ([word[i:i+2] for i in range(len(word)-1)] if re.fullmatch(r'[\u4e00-\u9fff]+',word) else [word])
        result.extend(part for part in parts if part not in stop)
    return list(dict.fromkeys(result))[:16]


async def search_hospital_cases(hospital_id, user_id, query, *, exclude_resident=None, limit=5):
    from open_webui.models.hospital import Resident
    from open_webui.models.chat_messages import ChatMessage
    from open_webui.models.chats import Chats
    from open_webui.models.users import Users
    await authorized_workspace(user_id, hospital_id)
    user = await Users.get_user_by_id(user_id)
    terms = keywords(query)
    if not terms:
        return []
    async with get_async_db() as db:
        matches=[cast(ChatMessage.content, Text).ilike('%'+t.replace('%','\\%').replace('_','\\_')+'%', escape='\\') for t in terms]
        stmt = select(Resident, ChatMessage).join(ChatMessage, Resident.chat_id == ChatMessage.chat_id).where(
            Resident.group_id == hospital_id, Resident.deleted_at.is_(None),
            or_(ChatMessage.role == 'user', ChatMessage.meta['source'].as_string() == 'expert_feedback'), or_(*matches))
        if exclude_resident:
            stmt = stmt.where(Resident.id != exclude_resident)
        score=sum(case((match,1),else_=0) for match in matches)
        rows = (await db.execute(stmt.order_by(score.desc(),ChatMessage.created_at.desc()).limit(50))).all()
    from open_webui.utils.care_privacy import Projection
    found, seen = [], set()
    for resident, message in rows:
        if resident.id in seen or not user or not await Chats.has_chat_access(resident.chat_id, user, permission='read'):
            continue
        seen.add(resident.id)
        content = message.content if isinstance(message.content,str) else '\n'.join(
            block.get('text','') for block in message.content or [] if isinstance(block,dict))
        content = Projection({'client': {'name': resident.name, 'number': resident.number}}).text(content)
        found.append({'resident_id': resident.id, 'message_id': message.id, 'hospital_id': hospital_id,
            'source_type': 'other_client_report_not_current_fact' if message.role=='user' else 'other_client_expert_feedback_not_general_rule', 'author_id': message.user_id,
            'created_at': message.created_at, 'excerpt': content[:1600], 'excerpted': len(content) > 1600})
        if len(found) >= limit:
            break
    if len(found)<limit:
        from open_webui.models.care_legacy import CareLegacyArchive
        index=CareLegacyArchive.sections['reported_source_index'].as_string()
        async with get_async_db() as db:
            statement=select(Resident.id,Resident.name,Resident.number,CareLegacyArchive.id,CareLegacyArchive.source_digest,
                CareLegacyArchive.source_updated_at,index).join(Resident,Resident.id==CareLegacyArchive.resident_id).where(
                    CareLegacyArchive.hospital_id==hospital_id,Resident.deleted_at.is_(None),
                    or_(*(index.ilike('%'+term.replace('%','\\%').replace('_','\\_')+'%',escape='\\') for term in terms)))
            if exclude_resident:
                statement=statement.where(Resident.id!=exclude_resident)
            historical=(await db.execute(statement.order_by(CareLegacyArchive.source_updated_at.desc()).limit(10))).all()
        for resident_id,name,number,archive_id,source_digest,updated_at,content in historical:
            if resident_id in seen:
                continue
            seen.add(resident_id)
            content = Projection({'client': {'name': name, 'number': number}}).text(content)
            position=min((content.lower().find(term.lower()) for term in terms if term.lower() in content.lower()),default=0)
            start=max(0,position-160)
            found.append({'resident_id':resident_id,'hospital_id':hospital_id,'legacy_archive_id':archive_id,
                'source_digest':source_digest,'source_updated_at':updated_at,
                'source_type':'other_client_legacy_report_not_current_fact','excerpt':content[start:start+1600],
                'excerpted':start>0 or len(content)>1600})
            if len(found)>=limit:break
    return found


async def hospital_context(hospital_id, user_id, query='', *, resident_id=None):
    workspace = await authorized_workspace(user_id, hospital_id)
    async with get_async_db() as db:
        rows = (await db.scalars(select(HospitalKnowledge).where(
            HospitalKnowledge.hospital_id == hospital_id, HospitalKnowledge.status == 'active'
        ).order_by(HospitalKnowledge.updated_at.desc(), HospitalKnowledge.id))).all()
        unavailable = {row.id for row in rows if not await sources_available(db, hospital_id, row.sources)}
    terms = keywords(query)
    rules, omitted, budget = [], [], 36000
    for row in rows:
        applicable = row.kind == 'instruction' or not terms or any(t in row.body or t in row.title for t in terms)
        if row.id in unavailable or not applicable or len(row.body) > budget:
            omitted.append(row.id)
            continue
        rules.append({'id': row.id, 'revision': row.revision, 'kind': row.kind, 'title': row.title,
            'body': row.body, 'conditions': row.conditions, 'sources': row.sources,
            'confirmed_by': row.confirmed_by})
        budget -= len(row.body)
    examples = await search_hospital_cases(hospital_id, user_id, query, exclude_resident=resident_id, limit=3) if query else []
    return {'id': hospital_id, 'name': workspace['name'], 'knowledge_revision': workspace['knowledge_revision'],
        'knowledge': rules, 'omitted_knowledge_ids': omitted, 'related_case_reports': examples,
        'boundary': '院内知识有适用条件。其他客户案例只作参考，不属于当前客户，不把其症状、用药、执行或疗效写为当前事实。'}
