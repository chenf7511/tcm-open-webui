/** Read/append concurrency audit on one newly created synthetic case; no pre-existing case mutated. */
import assert from 'node:assert/strict';
import { io } from 'socket.io-client';
import { readFile, writeFile } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';

const [accountsPath, outputPath] = process.argv.slice(2);
const accounts = JSON.parse(await readFile(accountsPath, 'utf8'));
const base = 'https://care.ican.vip';
const sessions = {}, sockets = {}, events = {};
let resident;
async function api(role, method, path, data) {
  const response = await fetch(base + path, { method, headers: {
    'Content-Type': 'application/json', ...(sessions[role] ? { Authorization: 'Bearer ' + sessions[role].token } : {}),
  }, ...(data === undefined ? {} : { body: JSON.stringify(data) }) });
  const text = await response.text();
  let value; try { value = JSON.parse(text); } catch { value = text; }
  return { status: response.status, value };
}
async function connect(role) {
  const socket = io(base, { path: '/ws/socket.io', transports: ['websocket'], auth: { token: sessions[role].token }, reconnection: false });
  sockets[role] = socket; events[role] = [];
  socket.on('events', event => { if (event.chat_id === resident?.chat_id) events[role].push({ type: event.data?.type, message: event.message_id, actor: event.user_id }); });
  await new Promise((resolve,reject) => { const timer=setTimeout(() => reject(new Error('Socket timeout')),20000);
    socket.once('connect',() => { clearTimeout(timer); resolve(); }); socket.once('connect_error',error => { clearTimeout(timer); reject(error); }); });
  return socket;
}
async function join(role) {
  return await sockets[role].timeout(15000).emitWithAck('events:chat', { chat_id: resident.chat_id, data: { type: 'join' } });
}
try {
  for (const role of ['doctor','nurse','expert','outsider','admin']) {
    const response=await api(role,'POST','/api/v1/auths/signin',{email:role+'@workspace-qa.example.invalid',password:accounts[role]});
    assert.equal(response.status,200); sessions[role]=response.value;
  }
  const marker=randomUUID().slice(0,8).toUpperCase();
  const created=await api('doctor','POST','/api/v1/hospital/residents',{name:'合成协作审查 '+marker,number:'COOP-'+marker});
  assert.equal(created.status,200); assert.equal(created.value.created,true); resident=created.value.resident;
  const path='/api/v1/chats/'+resident.chat_id;
  const reads={};
  for (const role of ['doctor','nurse','expert']) {
    const response=await api(role,'GET',path); assert.equal(response.status,200); assert.equal(response.value.write_access,true);
    reads[role]={read:true,write:response.value.write_access}; await connect(role); assert.equal(await join(role),true);
  }
  await connect('outsider'); const outsiderJoin=await join('outsider'); assert.equal(outsiderJoin,false);
  assert.ok([401,403,404].includes((await api('outsider','GET',path)).status));
  await api('doctor','POST','/api/v1/hospital/care/'+resident.id+'/start',{});
  const initial=(await api('doctor','GET',path)).value.chat.history;
  const parent=initial.currentId;
  assert.ok(parent);
  const ids={doctor:{user:randomUUID(),reply:randomUUID(),marker:'DOCTOR-'+marker},
             nurse:{user:randomUUID(),reply:randomUUID(),marker:'NURSE-'+marker}};
  const payload=role => ({model:'deepseek-v4.1-flash-1017',stream:true,chat_id:resident.chat_id,session_id:sockets[role].id,
    parent_id:parent,id:ids[role].reply,
    user_message:{id:ids[role].user,role:'user',content:'纯软件合成协作验证，不含真实健康资料。请仅回复已收到标记 '+ids[role].marker,
      parentId:parent,childrenIds:[ids[role].reply],timestamp:Math.floor(Date.now()/1000)},
    messages:[{role:'user',content:'仅确认软件协作标记 '+ids[role].marker}],params:{max_tokens:2500}});
  const submitted=await Promise.all(['doctor','nurse'].map(async role => ({role,...await api(role,'POST','/api/chat/completions',payload(role))})));
  assert.ok(submitted.every(value=>value.status===200));
  console.log('Concurrent submit statuses: '+JSON.stringify(submitted.map(value=>({role:value.role,status:value.status,queued:!!value.value?.queued}))));
  let history;
  const deadline=Date.now()+210000;
  while (Date.now()<deadline) {
    history=(await api('doctor','GET',path)).value.chat.history;
    if (Object.values(ids).every(value=>history.messages[value.reply]?.done)) break;
    await new Promise(resolve=>setTimeout(resolve,1000));
  }
  assert.ok(Object.values(ids).every(value=>history.messages[value.reply]?.done),'Replies did not finish');
  for (const role of ['doctor','nurse']) assert.equal(history.messages[ids[role].user].user_id,sessions[role].id);
  const visible=[]; let current=history.currentId; const seen=new Set();
  while (current && !seen.has(current)) { seen.add(current); if(history.messages[current]?.role==='user') visible.push(current); current=history.messages[current]?.parentId; }
  const diagnostics=(await api('admin','GET','/api/v1/hospital/care/'+resident.id+'/diagnostics')).value.records;
  const providerContext={};
  for (const role of ['doctor','nurse']) {
    const trace=diagnostics.find(value=>value.stage==='provider'&&value.message_id===ids[role].reply&&value.request);
    assert.ok(trace);
    const request=await api('admin','GET','/api/v1/hospital/care/'+resident.id+'/diagnostics/'+trace.id+'/request');
    const text=JSON.stringify(request.value);
    providerContext[role]={own_input:text.includes(ids[role].marker),peer_input:text.includes(ids[role==='doctor'?'nurse':'doctor'].marker)};
  }
  const eventCounts=Object.fromEntries(Object.entries(events).map(([role,list])=>[role,list.reduce((out,value)=>(out[value.type]=(out[value.type]||0)+1,out),{})]));
  assert.ok((eventCounts.expert['chat:messages']||0)>=2,'Read-only participant did not get both inserted turns');
  const result={read_write:reads,outsider_join:outsiderJoin,submitted:submitted.map(value=>({role:value.role,status:value.status,queued:!!value.value?.queued})),
    saved_user_turns:2,same_parent:history.messages[ids.doctor.user].parentId===history.messages[ids.nurse.user].parentId,
    current_branch_user_turns:visible.filter(id=>Object.values(ids).some(value=>value.user===id)).length,
    provider_context:providerContext,event_counts:eventCounts};
  await writeFile(outputPath,JSON.stringify(result,null,2),{mode:0o600}); console.log(JSON.stringify(result));
} finally {
  if(resident) {
    const path='/api/v1/hospital/residents/'+resident.id;
    const current=await api('doctor','GET',path);
    if(current.status===200) {
      assert.equal(current.value.number,resident.number);
      const recycled=await api('doctor','DELETE',path,{revision:current.value.revision,number:resident.number,reason:'回收本次合成协作审查档案'});
      assert.equal(recycled.status,200);
      const purged=await api('doctor','DELETE',path+'/purge',{revision:recycled.value.resident.revision,number:resident.number,confirmed:true,request_id:randomUUID()});
      assert.equal(purged.status,200); console.log('PASS: only this synthetic collaboration case permanently cleaned');
    }
  }
  for(const socket of Object.values(sockets)) socket.disconnect();
}
