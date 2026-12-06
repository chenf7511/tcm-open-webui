"""Verify supported message storage, container restart and MongoDB restore."""
import hashlib
import json
import subprocess
import time
import uuid
from verify_librechat import request,expect,start,wait_answer,messages,message_text,ROOT,PRIVATE

result={}
ids=json.loads((PRIVATE/'librechat-artifacts.json').read_text())
chat=start('Synthetic long-history storage test.',model='eval-tool-model')
reply=wait_answer(chat['conversationId'],'E2E controlled fixture completed')
cid=chat['conversationId'];previous=reply['messageId']
for index in range(198):
    mid=str(uuid.uuid4())
    data=expect(request('/api/messages/'+cid,'POST',json={'messageId':mid,'parentMessageId':previous,
        'text':f'Synthetic follow-up {index:03d}. No clinical content.','isCreatedByUser':index%2==0,
        'sender':'User' if index%2==0 else 'AI','endpoint':'Hospital-Eval','model':'eval-tool-model',
        'content':[{'type':'text','text':f'Synthetic follow-up {index:03d}. No clinical content.'}]}),(201,))
    previous=mid
rows=messages(cid)
assert len(rows)==200,len(rows)
ids['long_chat_id']=cid
result['long_history']={'messages_persisted':200,'source':'synthetic message storage, not model context-quality benchmark'}
long_cid=ids['full_text_chat_id']
expected='E2E_LONG_BEGIN\n'+('保留完整原文 Synthetic narrative 0123456789.\n'*2048)+'E2E_LONG_END'
assert any(message_text(m)==expected for m in messages(long_cid))
subprocess.run(['docker','restart','hospital-eval-librechat'],check=True,stdout=subprocess.DEVNULL)
for _ in range(70):
    try:
        if any(message_text(m)==expected for m in messages(long_cid)):break
    except Exception:pass
    time.sleep(1)
else:raise AssertionError('Full output not available after container restart')
assert len(messages(cid))==200
result['restart']={'full_text_exact_match':True,'messages_preserved':200,'same_token_valid':True}
backups=PRIVATE/'backups';backups.mkdir(exist_ok=True)
archive=subprocess.check_output(['docker','exec','hospital-eval-mongo','mongodump','--db=hospital_evaluation','--archive'],stderr=subprocess.PIPE)
(backups/'librechat-mongo.archive').write_bytes(archive)
restored='hospital_evaluation_restore_'+uuid.uuid4().hex[:8]
subprocess.run(['docker','exec','-i','hospital-eval-mongo','mongorestore','--archive',
    '--nsFrom=hospital_evaluation.*','--nsTo='+restored+'.*'],input=archive,check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
def count(database):
    return int(subprocess.check_output(['docker','exec','hospital-eval-mongo','mongosh','--quiet','--eval',
        f'db.getSiblingDB("{database}").messages.countDocuments({{}})'],text=True).strip())
assert count('hospital_evaluation')==count(restored)>0
result['mongo_backup']={'restored_isolated_database':True,'messages':count(restored),'archive_sha256':hashlib.sha256(archive).hexdigest()}
(ROOT/'evidence/librechat-retention.json').write_text(json.dumps(result,indent=2,ensure_ascii=False))
(PRIVATE/'librechat-artifacts.json').write_text(json.dumps(ids,indent=2))
print(json.dumps(result,ensure_ascii=False))
