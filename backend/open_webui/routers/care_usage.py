"""Institution usage is restricted to the platform's explicit administrators."""
import asyncio
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from open_webui.internal.db import get_async_db
from open_webui.models.care_workspace import HospitalWorkspace
from open_webui.utils.care_platform import platform_admin
from open_webui.utils.care_usage import CST, NANO, UsageStore, money

router = APIRouter()


def period(start, end):
    if end < start or (end-start).days > 366:
        raise HTTPException(422, '请选择不超过366天的有效日期范围')
    return (datetime.combine(start, time.min, CST).timestamp(),
        datetime.combine(end+timedelta(days=1), time.min, CST).timestamp())


@router.get('')
async def read(response: Response, start: date, end: date, hospital_id: str = '', category: str = '',
               limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0), user=Depends(platform_admin)):
    response.headers['Cache-Control'] = 'no-store, private'
    lower, upper = period(start, end)
    try:
        store = UsageStore()
        result = await asyncio.to_thread(store.snapshot, lower, upper, hospital_id=hospital_id or None,
            category=category or None, limit=limit, offset=offset)
        settings = await asyncio.to_thread(store.settings)
        now = datetime.now(CST)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
        monthly = await asyncio.to_thread(store.snapshot, month_start, now.timestamp(), category='customer', limit=0)
        spend = {}
        for row in monthly['organizations']:
            spend[row['hospital_id']] = row
        for setting in settings:
            used = spend.get(setting['hospital_id'], {})
            budget = setting['monthly_budget_nano']
            known = used.get('estimated_nano_cny', 0)
            setting.update(monthly_customer_estimated_cny=money(known),
                monthly_customer_unpriced_calls=used.get('unpriced_calls', 0),
                monthly_budget_cny=money(budget) if budget is not None else None,
                budget_status=('exceeded' if known >= budget else 'warning' if known*100 >= budget*setting['warning_percent'] else 'within_reference_budget') if budget is not None else 'not_set')
        result.update(settings=settings, alerts_only=True, hospital_tariff_configured=False)
        return result
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


class Settings(BaseModel):
    category: str = Field(pattern='^(customer|development_test|unclassified)$')
    monthly_budget_cny: Decimal | None = Field(default=None, ge=0, le=100000000, decimal_places=6)
    warning_percent: int = Field(default=80, ge=1, le=100)
    revision: int = Field(ge=0)


@router.put('/settings/{hospital_id}')
async def configure(hospital_id: str, body: Settings, user=Depends(platform_admin)):
    async with get_async_db() as db:
        if not await db.get(HospitalWorkspace, hospital_id):
            raise HTTPException(404, '未找到机构')
    try:
        return await asyncio.to_thread(UsageStore().set_settings, hospital_id, category=body.category,
            budget_nano=int(body.monthly_budget_cny*NANO) if body.monthly_budget_cny is not None else None,
            warning_percent=body.warning_percent, revision=body.revision, actor_id=user.id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None


@router.get('/export')
async def export(start: date, end: date, hospital_id: str = '', category: str = '', user=Depends(platform_admin)):
    lower, upper = period(start, end)
    try:
        body = await asyncio.to_thread(UsageStore().export_csv, lower, upper,
            hospital_id=hospital_id or None, category=category or None)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return Response(body, media_type='text/csv; charset=utf-8', headers={'Cache-Control':'no-store, private',
        'Content-Disposition':'attachment; filename="care-usage.csv"'})
