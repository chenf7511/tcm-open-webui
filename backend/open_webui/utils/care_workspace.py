"""Resolve every request against an explicit, authorized hospital."""
from contextlib import contextmanager
from contextvars import ContextVar
import os
import time

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from open_webui.internal.db import get_async_db
from open_webui.models.care_workspace import HospitalWorkspace

_current = ContextVar('care_hospital', default=None)


def current_workspace():
    return _current.get() or {
        'id': os.getenv('HOSPITAL_WORKSPACE_GROUP_ID', '').strip(),
        'owner_id': os.getenv('HOSPITAL_WORKSPACE_OWNER_ID', '').strip(),
        'model_id': os.getenv('HOSPITAL_WORKSPACE_MODEL', '').strip(),
    }


def explicit_workspace():
    return _current.get()


def workspace_group():
    return current_workspace()['id']


def workspace_owner():
    return current_workspace()['owner_id']


def workspace_model():
    return current_workspace()['model_id']


@contextmanager
def hospital_scope(workspace):
    token = _current.set(workspace)
    try:
        yield
    finally:
        _current.reset(token)


def workspace_card(row):
    return {key: getattr(row, key) for key in ('id', 'name', 'owner_id', 'model_id', 'knowledge_revision', 'maintainer_ids')}


async def bootstrap_legacy():
    """Idempotently register the existing hospital without touching clinical rows."""
    group_id = os.getenv('HOSPITAL_WORKSPACE_GROUP_ID', '').strip()
    owner = os.getenv('HOSPITAL_WORKSPACE_OWNER_ID', '').strip()
    if not group_id or not owner:
        return
    from open_webui.models.groups import Group
    async with get_async_db() as db:
        if await db.get(HospitalWorkspace, group_id):
            return
        group = await db.get(Group, group_id)
        if not group:
            return
        try:
            db.add(HospitalWorkspace(id=group_id, name=group.name or '医院工作空间', owner_id=owner,
                model_id=os.getenv('HOSPITAL_WORKSPACE_MODEL', '').strip(), active=True,
                maintainer_ids=[v.strip() for v in os.getenv('HOSPITAL_KNOWLEDGE_MAINTAINERS','').split(',') if v.strip()],
                knowledge_revision=1, created_at=int(time.time())))
            await db.commit()
        except IntegrityError:
            await db.rollback()


async def available_workspaces(user_id):
    from open_webui.models.groups import Groups
    from open_webui.utils.care_platform import is_platform_admin
    await bootstrap_legacy()
    if await is_platform_admin(user_id):
        async with get_async_db() as db:
            rows=(await db.scalars(select(HospitalWorkspace).where(HospitalWorkspace.active.is_(True))
                .order_by(HospitalWorkspace.name,HospitalWorkspace.id))).all()
            return [workspace_card(row) for row in rows]
    # A hospital membership must be explicit; a parent group does not grant another hospital.
    groups = await Groups.get_groups_by_member_id(user_id, include_inherited=False)
    ids = [group.id for group in groups]
    if not ids:
        return []
    async with get_async_db() as db:
        rows = (await db.scalars(select(HospitalWorkspace).where(
            HospitalWorkspace.id.in_(ids), HospitalWorkspace.active.is_(True)
        ).order_by(HospitalWorkspace.name, HospitalWorkspace.id))).all()
        return [workspace_card(row) for row in rows]


async def authorized_workspace(user_id, hospital_id=None):
    rows = await available_workspaces(user_id)
    if hospital_id:
        result = next((row for row in rows if row['id'] == hospital_id), None)
        if result is None:
            raise HTTPException(404, '未找到可访问的医院工作空间')
        return result
    if len(rows) == 1:
        return rows[0]
    if not rows:
        raise HTTPException(404, '当前账号没有开通医院工作空间')
    raise HTTPException(409, '请选择医院后继续')


async def workspace_for_resident(user_id, resident_id):
    from open_webui.models.hospital import Resident
    async with get_async_db() as db:
        row = await db.get(Resident, resident_id)
        if row is None:
            raise HTTPException(404, '未找到客户档案')
        hospital_id = row.group_id
    return await authorized_workspace(user_id, hospital_id)


async def can_access_hospital(user_id, hospital_id=None):
    rows = await available_workspaces(user_id)
    return any(row['id'] == hospital_id for row in rows) if hospital_id else bool(rows)
