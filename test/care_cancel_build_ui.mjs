/** Real two-account native stop/reload flow, synthetic QA and mock model only. */
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readFile,mkdir,writeFile} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
const {chromium}=createRequire(import.meta.url)('playwright');
const origin=process.env.CARE_TEST_URL || 'http://127.0.0.1:28190';
assert.equal(new URL(origin).hostname,'127.0.0.1');assert.equal(new URL(origin).port,'28190');
const fixture=JSON.parse(await readFile(process.env.CARE_COLLAB_FIXTURE,'utf8'));
assert(fixture.synthetic_only && fixture.phone_provider==='mock');
const output=process.env.CARE_UI_OUTPUT;assert(output);await mkdir(output,{recursive:true});
const browser=await chromium.launch({channel:'chrome',headless:true});
const clients={},report={synthetic_only:true,checks:{},page_errors:[],phases:[]};
const warning='本次生成已中断，以下为未完成内容，不是完整方案。';
const fullText='SYNTH_PARTIAL_ONLY_BUFFERED_TAIL_RECEIVED_NOT_CHECKPOINTED';
const second='SYNTH_SECOND_FROM_MOBILE_'+randomUUID().slice(0,8);
async function api(role,path,method='GET',data) {
    const response=await clients[role].context.request.fetch(origin+path,{method,data,headers:clients[role].headers});
    assert(response.ok(),'Synthetic API returned HTTP '+response.status());return response.json();
}
async function phase(name) {report.phases.push(name);await writeFile(output+'/result.json',JSON.stringify(report,null,2));}
try {
    for(const [role,width,height] of [['doctor',1440,1000],['nurse',390,844]]) {
        const context=await browser.newContext({viewport:{width,height}});
        const response=await context.request.post(origin+'/api/v1/auths/signin',{data:fixture.accounts[role]});
        assert(response.ok(),'Synthetic sign-in failed');const session=await response.json();
        await context.addInitScript(({token})=>localStorage.setItem('token',token),{token:session.token});
        const page=await context.newPage();page.on('pageerror',e=>report.page_errors.push({role,message:e.message}));
        clients[role]={context,page,headers:{Authorization:'Bearer '+session.token,'X-Care-Hospital-ID':fixture.hospital_id}};
    }
    const resident=(await api('doctor','/api/v1/hospital/residents','POST',{name:'纯虚构网页主动停止 '+randomUUID().slice(0,8)})).resident;
    report.resident=resident;const care='/api/v1/hospital/care/'+resident.id;
    await api('doctor',care+'/start','POST',{});
    const url=origin+'/care?hospital='+fixture.hospital_id+'&resident='+resident.id;
    for(const {page} of Object.values(clients)) {
        await page.goto(url);await page.locator('.chat-pane [contenteditable="true"]').waitFor({timeout:90000});
        const later=page.getByRole('button',{name:'稍后填写',exact:true});if(await later.isVisible())await later.click();
    }
    await phase('two_real_pages_open');
    const doctor=clients.doctor.page,nurse=clients.nurse.page;
    await doctor.locator('.chat-pane [contenteditable="true"]').fill('SYNTH_WEB_CANCEL_TAIL_HOLD_12');
    await doctor.locator('.chat-pane [contenteditable="true"]').press('Enter');
    await doctor.getByLabel('对话内容',{exact:true}).getByText(fullText,{exact:true}).waitFor({timeout:30000});
    await phase('doctor_sees_full_received_unfinished_text');
    await nurse.locator('.chat-pane [contenteditable="true"]').fill(second);
    await nurse.locator('.chat-pane [contenteditable="true"]').press('Enter');
    await nurse.getByLabel('本档案请求状态',{exact:true}).getByText('已排队，前面还有 1 条请求',{exact:true}).waitFor({timeout:15000});
    report.checks.mobile_waits_for_doctor=true;
    await doctor.getByRole('button',{name:'停止本次请求',exact:true}).click();
    await phase('doctor_clicked_actual_stop_control');
    for(const [role,{page}] of Object.entries(clients)) {
        const conversation=page.getByLabel('对话内容',{exact:true});
        await conversation.getByText(warning,{exact:true}).waitFor({timeout:30000});
        await conversation.getByText(fullText,{exact:true}).waitFor();
        await conversation.getByText(second,{exact:true}).waitFor();
        await conversation.getByText('已记录本次合成资料。请继续提供本次变化；本回复仅用于工程验证。',{exact:true}).waitFor();
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Viewport overflow');
        report.checks[role+'_live_warning_without_manual_reload']=true;
        await page.screenshot({path:output+'/'+role+'-live-stop.png',fullPage:true});
        await page.reload();
        await conversation.getByText(warning,{exact:true}).waitFor({timeout:30000});
        await conversation.getByText(fullText,{exact:true}).waitFor();
        assert.equal(await conversation.getByText('SYNTH_WEB_CANCEL_TAIL_HOLD_12',{exact:true}).count(),1);
        report.checks[role+'_refresh_retains_tail_warning_and_single_message']=true;
        await page.screenshot({path:output+'/'+role+'-refreshed-stop.png',fullPage:true});
    }
    const rows=(await api('doctor',care+'/requests')).items;report.queue=rows;
    assert.equal(rows.find(r=>r.content==='SYNTH_WEB_CANCEL_TAIL_HOLD_12')?.status,'cancelled');
    assert.equal(rows.find(r=>r.content===second)?.status,'completed');
    report.checks.actual_queue_cancel_then_serial_completion=true;
    assert.deepEqual(report.page_errors,[]);report.status='passed';
    console.log('PASS: actual desktop stop, mobile wait, live incomplete warnings, full tail, refresh and serial completion');
}catch(e) {
    report.status='failed';report.error=String(e.message).split('\n')[0];
    for(const [role,{page}] of Object.entries(clients))await page.screenshot({path:output+'/'+role+'-failure.png',fullPage:true}).catch(()=>{});
    throw new Error(report.error);
}finally {
    await writeFile(output+'/result.json',JSON.stringify(report,null,2));await browser.close();
}
