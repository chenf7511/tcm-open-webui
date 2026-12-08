"""Authoritative workflow records; clinical conclusions remain model drafts.

No inferred execution, medical outcome, text rewriting or new database tables.
Authorized archive handlers freeze this view in the existing source snapshot.
"""
from copy import deepcopy
import hashlib
import json

VERSION = 'care-workflow-authority-v1'


def checksum(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode()).hexdigest()


def freeze(adopted_plan, followups, expert_reviews):
    records = deepcopy({'adopted_plan': adopted_plan, 'followups': followups,
                        'expert_reviews': expert_reviews})
    return {'version': VERSION, 'sha256': checksum(records), **records}


async def load(db, resident_id):
    """Read only; caller authorizes hospital/archive before invoking this function."""
    from sqlalchemy import select
    from open_webui.models.customer_care import CareState, CareDocument, CareTask
    from open_webui.models.care_expert import CareExpertRequest, CareExpertVersion

    state = await db.get(CareState, resident_id)
    plan = await db.get(CareDocument, state.active_plan_id) if state and state.active_plan_id else None
    if plan and (plan.resident_id != resident_id or plan.kind != 'wellness'
                 or plan.adopted_at is None or plan.adopted_body is None):
        raise ValueError('Invalid adopted archive plan')
    tasks = (await db.scalars(select(CareTask).where(CareTask.resident_id == resident_id)
        .order_by(CareTask.updated_at.desc(), CareTask.id.desc()))).all()
    experts = (await db.execute(select(CareExpertRequest.id, CareExpertVersion.version,
        CareExpertVersion.body_digest, CareExpertVersion.delivered_at, CareExpertVersion.comparison,
        CareExpertVersion.compared_by, CareExpertVersion.clinical_use, CareExpertVersion.clinical_note,
        CareExpertVersion.clinical_actor).join(CareExpertVersion,
            CareExpertVersion.request_id == CareExpertRequest.id).where(
                CareExpertRequest.resident_id == resident_id, CareExpertVersion.delivered_at.is_not(None))
        .order_by(CareExpertVersion.delivered_at.desc(), CareExpertRequest.id, CareExpertVersion.version.desc()))).all()
    return freeze(
        {'id': plan.id, 'body': plan.adopted_body, 'adopted_at': plan.adopted_at,
         'adopted_by': plan.adopted_by, 'adopted_by_user_id': plan.adopted_by_user_id} if plan else None,
        [{'id': t.id, 'plan_id': t.plan_id, 'question': t.question, 'due_at': t.due_at,
          'status': t.status, 'response': t.response, 'author': t.author_name,
          'updated_at': t.updated_at, 'revision': t.revision} for t in tasks],
        [dict(row._mapping) for row in experts])


def clinical_source(source):
    """Keep display-only snapshots outside the existing clinical model input."""
    return {key: value for key, value in source.items() if key != '_display_workflow'}


async def for_document(db, resident_id, reused=None):
    """Reuse preserves original evidence; old reports never inherit today's state."""
    if reused is not None:
        return deepcopy(reused.source.get('_display_workflow'))
    return await load(db, resident_id)
