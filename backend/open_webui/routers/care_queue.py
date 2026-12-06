import time
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from open_webui.internal.db import get_async_db
from open_webui.models.care_queue import CareChatLane, CareChatRequest
from open_webui.routers.hospital import member, get_resident
from open_webui.utils.care_queue import job_card, notify, TERMINAL

router=APIRouter()


@router.get('/{resident_id}/requests')
async def requests(resident_id:str,user=Depends(member)):
    async with get_async_db() as db:
        await get_resident(db,resident_id)
        rows=(await db.scalars(select(CareChatRequest).where(CareChatRequest.resident_id==resident_id)
            .order_by(CareChatRequest.sequence.desc()).limit(60))).all()
        items=[job_card(row) for row in reversed(rows)]
        active=[item for item in items if item['status'] not in TERMINAL]
        for index,item in enumerate(active):
            item['waiting_ahead']=index
        return {'items':items,'active':active}


class RequestAction(BaseModel):
    action:Literal['cancel','recover']
    confirmed_stopped:bool=False


@router.post('/{resident_id}/requests/{request_id}')
async def request_action(resident_id:str,request_id:str,payload:RequestAction,request:Request,user=Depends(member)):
    from open_webui.utils.care_queue import cancel_request
    return await cancel_request(request.app,request_id,user,resident_id=resident_id,
        recover=payload.action=='recover',confirmed_stopped=payload.confirmed_stopped)
