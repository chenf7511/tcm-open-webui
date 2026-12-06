from fastapi import APIRouter,Depends,HTTPException,Query,Response
from open_webui.routers.hospital import member
from open_webui.utils import care_source_knowledge as source
router=APIRouter(dependencies=[Depends(member)])


@router.get('')
def catalog(response:Response,q:str=Query('',max_length=100),page:int=Query(1,ge=1,le=100000)):
    response.headers['Cache-Control']='private, no-store'
    try:return source.search(q,page)
    except FileNotFoundError:return {'installed':False,'total':0,'page':page,'items':[]}


@router.get('/{identifier}')
def read(identifier:str,response:Response,sha256:str=Query('',max_length=64),offset:int=Query(0,ge=0),limit:int=Query(10000,ge=1000,le=20000)):
    response.headers['Cache-Control']='private, no-store'
    try:return source.read(identifier,sha256,offset,limit)
    except (FileNotFoundError,KeyError):raise HTTPException(404,'未找到可访问的知识资料') from None
    except ValueError:raise HTTPException(409,'知识资料校验未通过，请刷新目录') from None
