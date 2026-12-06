/** Read actual recovered synthetic replies in the built desktop/mobile app. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
const { chromium } = createRequire(import.meta.url)('playwright');
const origin=process.env.CARE_TEST_URL || 'http://127.0.0.1:28190';
assert.equal(new URL(origin).hostname,'127.0.0.1');
assert.equal(new URL(origin).port,'28190');
const fixture=JSON.parse(await readFile(process.env.CARE_COLLAB_FIXTURE,'utf8'));
const recovery=JSON.parse(await readFile(process.env.CARE_RECOVERY_RESULT,'utf8'));
assert(fixture.synthetic_only && recovery.synthetic_only && recovery.status==='passed');
assert(recovery.runtime.production_compatible_mode);
assert.equal(recovery.resident.hospital_id,fixture.hospital_id);
const output=process.env.CARE_UI_OUTPUT;
assert(output);await mkdir(output,{recursive:true});
const browser=await chromium.launch({channel:'chrome',headless:true});
const report={synthetic_only:true,checks:{},page_errors:[]};
try {
    for (const [role,width,height] of [['doctor',1440,1000],['nurse',390,844]]) {
        const context=await browser.newContext({viewport:{width,height}});
        const response=await context.request.post(origin+'/api/v1/auths/signin',{data:fixture.accounts[role]});
        assert(response.ok(),'Synthetic account sign-in failed');
        const session=await response.json();
        await context.addInitScript(({token})=>localStorage.setItem('token',token),{token:session.token});
        const page=await context.newPage();
        page.on('pageerror',error=>report.page_errors.push({role,message:error.message}));
        const url=origin+'/care?hospital='+fixture.hospital_id+'&resident='+recovery.resident.id;
        await page.goto(url);
        const conversation=page.getByLabel('对话内容',{exact:true});
        await conversation.getByText(recovery.partial_before_crash.content,{exact:true}).waitFor({timeout:90000});
        await conversation.getByText('本次生成已中断，以下为未完成内容，不是完整方案。',{exact:true}).waitFor();
        await conversation.getByText('SYNTH_SECOND_AFTER_RESTART',{exact:true}).waitFor();
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Page overflows viewport');
        await page.screenshot({path:output+'/'+role+'-recovered.png',fullPage:true});
        await page.reload();
        await conversation.getByText(recovery.partial_before_crash.content,{exact:true}).waitFor({timeout:30000});
        await conversation.getByText('本次生成已中断，以下为未完成内容，不是完整方案。',{exact:true}).waitFor();
        report.checks[role+'_partial_warning_and_refresh']=true;
        await context.close();
    }
    assert.deepEqual(report.page_errors,[]);
    report.status='passed';
    console.log('PASS: actual recovered partial text, explicit interruption warning and refresh in desktop/mobile built app');
} catch(error) {
    // Transport errors may contain credential-bearing call logs. Keep only the
    // primary diagnostic line in private results and the console.
    report.status='failed';report.error=String(error.message).split('\n')[0];
    throw new Error(report.error);
} finally {
    await writeFile(output+'/result.json',JSON.stringify(report,null,2));
    await browser.close();
}
