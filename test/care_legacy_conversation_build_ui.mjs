/** Built care workspace against isolated HTTP backend. Synthetic documents only. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile, mkdir } from 'node:fs/promises';
const { chromium } = createRequire(import.meta.url)('playwright');
const fixture = JSON.parse(await readFile(process.env.CARE_LEGACY_FIXTURE, 'utf8'));
const output =
	process.env.CARE_UI_OUTPUT || '../.private/care-platform-20261204/legacy-conversation-ui';
await mkdir(output, { recursive: true });
const origin = 'http://127.0.0.1:5179';
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const page = await context.newPage();
const errors = [];
page.on('pageerror', (error) => errors.push(error.message));
let modelCalls = 0;
page.on('request', (request) => {
	if (/\/chat\/completions/.test(request.url())) modelCalls++;
});
const headers = { 'X-Care-Hospital-ID': fixture.hospital_ids[0] };
try {
	const login = await context.request.post(origin + '/api/v1/auths/signin', {
		data: { email: fixture.email, password: fixture.password }
	});
	const session = await login.json();
	assert(session.token);
	headers.Authorization = 'Bearer ' + session.token;
	await context.addInitScript(({ token }) => localStorage.setItem('token', token), {
		token: session.token
	});
	const url =
		origin + '/care?hospital=' + fixture.hospital_ids[0] + '&resident=' + fixture.resident_id;
	await page.goto(url);
	await page.locator('.chat-pane [contenteditable="true"]').waitFor();
	await page.getByRole('button', { name: '历史诊断与方案', exact: true }).click();
	const history = page.getByRole('region', { name: '岐元笔记历史对话' });
	await history.locator('.document').getByText('合成中西医诊断原文', { exact: false }).waitFor();
	assert.equal(await history.locator('article').count(), 3);
	assert.equal(await history.locator('.document').count(), 3);
	assert.equal(await history.getByText('原系统标记已撤回', { exact: true }).count(), 1);
	assert.equal(await history.getByText('原执行内容', { exact: true }).count(), 1);
	assert.equal(await history.getByText('不应显示为方案', { exact: false }).count(), 0);
	await history.locator('.document').getByText('原样模板 {{user}}', { exact: false }).waitFor();
	await history.getByText('原系统功能测试选定草稿（非临床确认）', { exact: false }).waitFor();
	await history.getByText('原系统医生确认记录', { exact: false }).waitFor();
	assert.equal(await page.evaluate(() => window.scrollY), 0);
	await history.getByText('来源与原始内容', { exact: true }).first().click();
	await history.locator('pre').first().waitFor();
	assert((await history.locator('pre').first().textContent()).includes('{{user}}'));
	await page.screenshot({ path: output + '/desktop-history.png', fullPage: true });
	await page.reload();
	await page.locator('.chat-pane [contenteditable="true"]').waitFor();
	assert.equal(await history.locator('article').count(), 3);
	await page.setViewportSize({ width: 390, height: 844 });
	await page.getByRole('button', { name: '历史诊断与方案', exact: true }).click();
	await history.locator('.document').first().waitFor();
	assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
	assert.equal(await page.evaluate(() => window.scrollY), 0);
	await page.screenshot({ path: output + '/mobile-history.png', fullPage: true });
	assert.equal(modelCalls, 0);
	assert.deepEqual(errors, []);
	console.log(
		'PASS: built desktop/mobile historical conversation, 3 document types, original statuses, persistence, no overflow or model calls'
	);
} catch (error) {
 await page.screenshot({path: output + '/failure.png', fullPage:true});
 throw error;
} finally {
	// Remove only this synthetic archive and its source projection.
	if (headers.Authorization) {
		const path = origin + '/api/v1/hospital/residents/' + fixture.resident_id;
		const current = await (await context.request.get(path, { headers })).json();
		if (current.id === fixture.resident_id && current.name.startsWith('历史对话合成')) {
			const recycled = await (
				await context.request.delete(path, {
					headers,
					data: { revision: current.revision, number: current.number }
				})
			).json();
			const purge = await context.request.delete(path + '/purge', {
				headers,
				data: {
					revision: recycled.resident.revision,
					number: recycled.resident.number,
					confirmed: true,
					request_id: crypto.randomUUID()
				}
			});
			assert(purge.ok());
		}
	}
	await browser.close();
}
