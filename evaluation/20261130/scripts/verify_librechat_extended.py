"""Exercise attachments, native MCP and resumable generation with synthetic data."""
import hashlib
import json
import time
import uuid
import sys
from verify_librechat import request, expect, start, wait_answer, message_text, messages, ROOT, PRIVATE

IDS=json.loads((PRIVATE/'librechat-artifacts.json').read_text())
REPORT=ROOT/'evidence/librechat-extended.json'
RESULTS=json.loads(REPORT.read_text()).get('results',[]) if REPORT.exists() else []
def run(name,fn):
    t=time.monotonic()
    try:row={'name':name,'status':'pass','details':fn()}
    except Exception as error:row={'name':name,'status':'fail','details':str(error)[:900]}
    row['seconds']=round(time.monotonic()-t,3)
    RESULTS[:]=[item for item in RESULTS if item['name']!=name];RESULTS.append(row)
    (ROOT/'evidence/librechat-extended.json').write_text(json.dumps({'results':RESULTS},indent=2,ensure_ascii=False))
    (PRIVATE/'librechat-artifacts.json').write_text(json.dumps(IDS,indent=2))
    print(json.dumps(row,ensure_ascii=False),flush=True)

def document_answer():
    data=start('Read the attached synthetic report. Return its date and verification code only.', files=[IDS['resident.pdf']])
    reply=wait_answer(data['conversationId'],'CEDAR-742')
    assert '2026-11-26' in message_text(reply)
    return {'real_model_answer':message_text(reply)[:250], 'file_path':'explicit context extraction'}

def retrieval():
    data=expect(request('/api/files','POST',data={'endpoint':'Hospital-Eval','endpointType':'custom',
        'file_id':str(uuid.uuid4()),'tool_resource':'file_search','message_file':'true'},
        files={'file':('retrieval_report.pdf',(ROOT/'fixtures/resident.pdf').read_bytes(),'application/pdf')}),(200,201))
    record=data.get('file',data);IDS['retrieval_file']=record
    assert record.get('embedded') is True, json.dumps(record)[:450]
    chat=start('Use file_search to read the attached synthetic report. Return its report date and verification code.',
               files=[record],ephemeralAgent={'file_search':True})
    reply=wait_answer(chat['conversationId'],'CEDAR-742',timeout=80)
    assert '2026-11-26' in message_text(reply)
    return {'indexed_in_isolated_rag':True,'real_model_answer':message_text(reply)[:350],'corpus':'one synthetic PDF'}

def vision():
    data=expect(request('/api/files','POST',data={'endpoint':'Hospital-Eval','endpointType':'custom',
        'file_id':str(uuid.uuid4()),'message_file':'true','model':'qwen3-vl-plus'},
        files={'file':('resident.png',(ROOT/'fixtures/resident.png').read_bytes(),'image/png')}),(200,201))
    record=data.get('file',data);IDS['image']=record
    chat=start('Read the synthetic image. Return only its report date and verification code.', model='qwen3-vl-plus', files=[record])
    reply=wait_answer(chat['conversationId'],'CEDAR-742')
    assert '2026-11-26' in message_text(reply)
    return {'real_model':'qwen3-vl-plus','answer':message_text(reply)[:250]}

def mcp():
    before=(ROOT/'evidence/model-calls.jsonl').read_text().count('mcp_call')
    chat=start('Read selected synthetic resident E2E_A001 with the MCP tool.',model='eval-tool-model',
               ephemeralAgent={'mcp':['synthetic-resident']})
    reply=wait_answer(chat['conversationId'],'E2E controlled fixture completed')
    after=(ROOT/'evidence/model-calls.jsonl').read_text().count('mcp_call')
    assert after>before, 'No native MCP invocation observed'
    return {'native_mcp_invoked':True,'model':'controlled fixture, not real-model benchmark'}

def slow():
    t=time.monotonic();chat=start('Synthetic delayed response survives client disconnection.',model='eval-slow-model')
    ack=time.monotonic()-t
    reply=wait_answer(chat['conversationId'],'E2E controlled fixture completed',timeout=35)
    IDS['slow_chat_id']=chat['conversationId']
    assert ack<8, f'ACK took {ack:.2f}s'
    return {'ack_seconds':round(ack,3),'background_generation_completed_after_client_request_ended':True,
            'reply':message_text(reply),'controlled_delay_seconds':12}

def failure():
    chat=start('Synthetic injected rate limit.',model='eval-failure-model')
    cid=chat['conversationId']
    IDS['failure_chat_id']=cid
    for _ in range(100):
        data=messages(cid)
        if any(m.get('error') or any(p.get('type')=='error' for p in m.get('content',[])) for m in data):
            return {'error_saved_in_history':True,'model':'controlled 429 fixture'}
        time.sleep(.5)
    raise AssertionError('No persistent error status observed')

def retention():
    chat=start('Synthetic full narrative preservation test.',model='eval-long-model')
    reply=wait_answer(chat['conversationId'],'E2E_LONG_END')
    text=message_text(reply)
    expected='E2E_LONG_BEGIN\n'+('保留完整原文 Synthetic narrative 0123456789.\n'*2048)+'E2E_LONG_END'
    assert text==expected
    IDS['full_text_chat_id']=chat['conversationId']
    return {'characters':len(text),'exact_match':True,'sha256':hashlib.sha256(text.encode()).hexdigest(),'source':'controlled fixture'}

if __name__=='__main__':
    for name,fn in [('Real model answer from extracted PDF',document_answer),('Real model image reading',vision),
                    ('File search through RAG service',retrieval),
                    ('Native authenticated MCP call (controlled model)',mcp),('Detached slow generation',slow),
                    ('Controlled provider failure',failure),('Full narrative retention',retention)]:
        if len(sys.argv)==1 or fn.__name__ in sys.argv[1:]:run(name,fn)
