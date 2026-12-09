/** Built app, real socket/queue and an isolated fictional streaming provider. */
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
const {chromium}=createRequire(import.meta.url)('playwright');
const origin=process.env.CARE_TEST_URL || 'http://127.0.0.1:28190';
assert.equal(new URL(origin).hostname,'127.0.0.1');
const fixture=JSON.parse(await readFile(process.env.CARE_STREAM_FIXTURE,'utf8'));
const scenario=JSON.parse(await readFile(process.env.CARE_STREAM_SCENARIO,'utf8'));
assert(fixture.synthetic_only && scenario.synthetic_only);
const output=process.env.CARE_UI_OUTPUT;assert(output);await mkdir(output,{recursive:true});
const browser=await chromium.launch({channel:'chrome',headless:true});
const clients={},errors=[],report={synthetic_only:true,checks:{},timing:{},requests:[]};
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(check,label,timeout=90000){
  const start=Date.now();while(Date.now()-start<timeout){if(await check())return;await pause(100)}throw new Error('Timed out: '+label);
}
async function api(role,path,method='GET',data){
  const r=await clients[role].context.request.fetch(origin+path,{method,data,headers:clients[role].headers});
  assert(r.ok(),`${method} ${path}: ${r.status()} ${(await r.text()).slice(0,400)}`);return r.json();
}
try{
  for(const [role,viewport] of [['doctor',{width:1440,height:1000}],['nurse',{width:390,height:844}]]){
    const context=await browser.newContext({viewport});
    const r=await context.request.post(origin+'/api/v1/auths/signin',{data:fixture.accounts[role]});assert(r.ok());
    const signed=await r.json();await context.addInitScript(token=>localStorage.setItem('token',token),signed.token);
    const page=await context.newPage();page.on('pageerror',e=>errors.push({role,message:e.message}));
    page.on('request',r=>{if(r.method()==='POST' && r.url().endsWith('/api/chat/completions')){
      const p=r.postDataJSON();report.requests.push({id:p.user_message?.id,reply:p.id,task:p.care_task??'conversation',stream:p.stream});
    }});
    clients[role]={context,page,headers:{Authorization:'Bearer '+signed.token,'X-Care-Hospital-ID':scenario.hospital_id}};
  }
  const care='/api/v1/hospital/care/'+scenario.resident_id;
  const chat='/api/v1/chats/'+scenario.chat_id;
  const url=origin+'/care?hospital='+scenario.hospital_id+'&resident='+scenario.resident_id;
  const page=clients.doctor.page;
  await page.goto(url);await page.locator('.chat-pane [contenteditable="true"]').first().waitFor({timeout:90000});
  const later=page.getByRole('button',{name:'稍后填写',exact:true});if(await later.isVisible())await later.click();
  await page.getByRole('button',{name:'生成完整方案',exact:true}).waitFor();
  assert.equal(await page.getByRole('button',{name:'根据最新档案生成',exact:true}).count(),0);
  const start=Date.now();
  await page.getByRole('button',{name:'生成完整方案',exact:true}).click();
  await until(()=>report.requests.length===1,'button submits native request');
  const request=report.requests[0];assert.equal(request.task,'wellness');assert.equal(request.stream,true);
  const response=page.locator('#message-'+request.reply);
  let partialText='';
  await until(async()=>{
    const body=await response.innerText().catch(()=>'');
    if(!body.includes('纯虚构流式验收'))return false;
    const h=(await api('doctor',chat)).chat.history;
    if(h.messages[request.reply]?.done===false){partialText=body;return true}return false;
  },'actual answer visible before generation completes');
  report.timing.first_observed_answer_ms=Date.now()-start;
  await page.screenshot({path:output+'/desktop-streaming.png'});
  await until(async()=>{
    const q=await api('doctor',care+'/requests');const job=q.items.find(x=>x.id===request.id);
    return job?.status==='completed';
  },'stream completes and result is saved');
  report.timing.completed_ms=Date.now()-start;
  assert((await response.innerText()).length>partialText.length);
  await page.getByRole('button',{name:'审阅本轮回复',exact:true}).waitFor({timeout:30000});
  await page.getByRole('button',{name:'审阅本轮回复',exact:true}).click();
  await page.getByRole('button',{name:'采用并安排跟进',exact:true}).waitFor();
  const snapshot=await api('doctor',care);const doc=snapshot.documents.find(d=>d.reply_message_id===request.reply);
  const message=(await api('doctor',chat)).chat.history.messages[request.reply];assert.equal(doc.body,message.content);
  assert.equal(report.requests.length,1,'Reviewing must not start another generation');
  await page.getByText('采用前修订正文',{exact:true}).click();
  await page.getByLabel('修订方案正文',{exact:true}).fill(doc.body+'\n医生修订：SYNTH_UI_ADOPT_EXACT。');
  await page.getByLabel('下次跟进时间',{exact:true}).fill('2026-12-12T15:00');
  await page.getByText('到时需要问什么',{exact:true}).locator('textarea').fill('纯虚构网页跟进测试');
  await page.getByRole('checkbox',{name:'确认已由专业人员复核，并采用这版康养安排'}).check();
  await page.screenshot({path:output+'/desktop-review.png'});
  await page.getByRole('button',{name:'采用并安排跟进',exact:true}).click();
  await until(async()=>(await api('doctor',care)).active_plan?.adopted_body?.includes('SYNTH_UI_ADOPT_EXACT'),'human adoption');
  report.checks.button_stream_and_exact_review=true;
  await page.getByRole('button',{name:'整理本次记录',exact:true}).click();
  await until(()=>report.requests.length===2,'record shortcut submits native request');
  const recordRequest=report.requests[1];assert.equal(recordRequest.task,'intake');assert.equal(recordRequest.stream,true);
  await until(async()=>{
    const q=await api('doctor',care+'/requests');return q.items.find(x=>x.id===recordRequest.id)?.status==='completed';
  },'streamed record completes');
  await page.getByRole('button',{name:'核对本次记录',exact:true}).waitFor({timeout:30000});
  await page.getByRole('button',{name:'核对本次记录',exact:true}).click();
  await page.getByRole('checkbox',{name:'已核对报告来源、未知项及内容'}).check();
  await page.getByRole('button',{name:'确认保存记录',exact:true}).click();
  await until(async()=>(await api('doctor',care)).documents.some(d=>d.reply_message_id===recordRequest.reply && d.adopted_at),'record human confirmation');
  assert.equal(report.requests.length,2);report.checks.streamed_record_human_confirmation=true;
  const mobile=clients.nurse.page;await mobile.goto(url);
  await mobile.locator('.chat-pane [contenteditable="true"]').first().waitFor({timeout:90000});
  const mobileLater=mobile.getByRole('button',{name:'稍后填写',exact:true});if(await mobileLater.isVisible())await mobileLater.click();
  await mobile.getByRole('button',{name:'生成完整方案',exact:true}).waitFor();
  await until(()=>mobile.getByRole('button',{name:'生成完整方案',exact:true}).isEnabled(),'mobile archive panel loaded');
  assert(await mobile.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await mobile.screenshot({path:output+'/mobile-workbench.png'});
  assert((await api('nurse',care)).active_plan.adopted_body.includes('SYNTH_UI_ADOPT_EXACT'));
  report.checks.mobile_same_archive_and_adoption=true;
  await page.getByRole('button',{name:'历史诊断与方案',exact:true}).first().click();
  await until(async()=>(await page.locator('body').innerText()).includes('SYNTH_LEGACY_DIAGNOSIS'),'migrated original can be read');
  await page.screenshot({path:output+'/legacy-original.png'});
  report.checks.migrated_original_read_only=true;
  assert.equal(report.requests.length,2);assert.deepEqual(errors,[]);report.checks.no_browser_errors=true;
  await writeFile(output+'/report.json',JSON.stringify(report,null,2));console.log(JSON.stringify(report));
}finally{await browser.close()}
