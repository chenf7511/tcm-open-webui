/** Real built app/queue, fictional accounts and isolated mock-model hospital. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
const { chromium } = createRequire(import.meta.url)('playwright');
const origin = process.env.CARE_TEST_URL || 'http://127.0.0.1:28190';
assert.equal(new URL(origin).hostname, '127.0.0.1');
const fixture = JSON.parse(await readFile(process.env.CARE_COLLAB_FIXTURE, 'utf8'));
assert.equal(fixture.synthetic_only, true);
const output = process.env.CARE_UI_OUTPUT;
assert(output);
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const clients = {}, errors = [], report = { synthetic_only: true, queue: [], checks: {}, read_transport_retries: [] };
const run = randomUUID().slice(0, 8);
async function api(role, path, method = 'GET', data) {
	const fetch = () => clients[role].context.request.fetch(origin + path, {
		method, data, headers: clients[role].headers
	});
	let response;
	try { response = await fetch(); } catch (error) {
		// A stale HTTP connection through the SSH tunnel can reset. Retry only
		// this read, once, and retain the event. Never replay an accepted write.
		const cause = String(error.message).split('\n')[0];
		if (method !== 'GET' || !/socket hang up|ECONNRESET/.test(cause)) throw error;
		report.read_transport_retries.push({ role, path, cause });
		response = await fetch();
	}
	assert(response.ok(), `${method} ${path}: ${response.status()}`);
	return response.json();
}
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(check, label, limit = 90000) {
	const start = Date.now();
	while (Date.now() - start < limit) { if (await check()) return; await pause(200); }
	throw new Error('Timed out: ' + label);
}
async function noOverflow(page) {
	assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
}
try {
	for (const [role, size] of [['admin', [1440, 1000]], ['doctor', [1440, 1000]], ['nurse', [390, 844]]]) {
		const context = await browser.newContext({ viewport: { width: size[0], height: size[1] } });
		const response = await context.request.post(origin + '/api/v1/auths/signin', { data: fixture.accounts[role] });
		assert(response.ok());
		const session = await response.json();
		await context.addInitScript(({ token }) => localStorage.setItem('token', token), { token: session.token });
		const page = await context.newPage();
		page.on('pageerror', error => errors.push({ role, message: error.message }));
		clients[role] = { context, page, headers: { Authorization: 'Bearer ' + session.token } };
	}
	const hospital = fixture.hospital_id;
	assert(hospital && fixture.setup === 'native_versioned_organization_and_account_api');
	for (const client of Object.values(clients)) client.headers['X-Care-Hospital-ID'] = hospital;
	const resident = (await api('doctor', '/api/v1/hospital/residents', 'POST', { name: '合成协同对象 ' + run })).resident;
	report.hospital_id = hospital; report.resident_id = resident.id;
	const care = '/api/v1/hospital/care/' + resident.id;
	await api('doctor', care + '/start', 'POST', {});
	const url = origin + '/care?hospital=' + hospital + '&resident=' + resident.id;
	for (const role of ['doctor', 'nurse']) {
		await clients[role].page.goto(url);
		await clients[role].page.locator('.chat-pane [contenteditable="true"]').waitFor({ timeout: 90000 });
		// Keep the clinical questionnaire empty; these messages test software only.
		const later = clients[role].page.getByRole('button', { name: '稍后填写', exact: true });
		if (await later.isVisible()) await later.click();
	}
	const first = 'SYNTH_WEB_QUEUE_HOLD_4 医生软件测试 ' + run;
	const second = 'SYNTH_WEB_QUEUE_HOLD_4 护士软件测试 ' + run;
	const send = async (role, text) => {
		const editor = clients[role].page.locator('.chat-pane [contenteditable="true"]').first();
		await editor.fill(text); await editor.press('Enter');
	};
	await Promise.all([send('doctor', first), send('nurse', second)]);
	let sawQueued = false;
	await until(async () => {
		const queue = await api('doctor', care + '/requests');
		report.queue.push(queue.active.map(x => ({ id: x.id, status: x.status, actor_id: x.actor_id })));
		assert(queue.active.filter(x => x.status === 'running').length <= 1);
		sawQueued ||= queue.active.some(x => x.status === 'queued');
		if (queue.active.some(x => x.status === 'queued')) {
			await clients.nurse.page.getByLabel('本档案请求状态').getByText(/已排队/).waitFor();
			await clients.nurse.page.screenshot({ path: output + '/mobile-waiting.png' });
			await clients.doctor.page.screenshot({ path: output + '/desktop-waiting.png' });
		}
		return queue.items.length >= 2 && queue.active.length === 0;
	}, 'two serialized UI requests');
	assert(sawQueued, 'Must observe the actual waiting state');
	for (const role of ['doctor', 'nurse']) {
		await clients[role].page.getByLabel('对话内容', { exact: true }).getByText(first, { exact: true }).waitFor();
		await clients[role].page.getByLabel('对话内容', { exact: true }).getByText(second, { exact: true }).waitFor();
		await noOverflow(clients[role].page);
	}
	report.checks.two_accounts_serial_and_live_sync = true;
	await clients.nurse.context.setOffline(true);
	await clients.nurse.page.getByText('排队状态暂未同步，已发送内容会保留，请稍后刷新查看。', { exact: true }).waitFor();
	await clients.nurse.page.screenshot({ path: output + '/mobile-offline.png' });
	const third = '恢复同步的软件测试 ' + run;
	await send('doctor', third);
	await until(async () => !(await api('doctor', care + '/requests')).active.length, 'third request');
	await clients.nurse.context.setOffline(false);
	await clients.nurse.page.getByLabel('对话内容', { exact: true }).getByText(third, { exact: true }).waitFor({ timeout: 30000 });
	await clients.nurse.page.reload();
	await clients.nurse.page.getByLabel('对话内容', { exact: true }).getByText(third, { exact: true }).waitFor({ timeout: 30000 });
	const history = (await api('nurse', '/api/v1/chats/' + resident.chat_id)).chat.history.messages;
	for (const text of [first, second, third]) assert.equal(Object.values(history).filter(x => x.role === 'user' && x.content === text).length, 1);
	report.checks.offline_restore_refresh_no_duplicates = true;
	// Generate a mock-provider original, then explicitly adopt a distinct subset.
	const created = await api('doctor', care + '/documents', 'POST', { kind: 'wellness' });
	await until(async () => !(await api('doctor', care + '/requests')).active.length, 'mock plan generation');
	let state = await api('doctor', care);
	const plan = state.documents.find(x => x.id === created.id);
	assert(plan?.status === 'ready' && plan.body.length > 10);
	const selected = '纯虚构医护仅采用软件观察记录 ' + run;
	await api('doctor', care + '/documents/' + plan.id + '/adopt', 'POST', {
		body: selected, reviewed: true, followup_at: new Date(Date.now() + 86400000).toISOString(), question: '纯虚构软件反馈，不作医疗判断'
	});
	for (const [role, viewport] of [['doctor', 'desktop'], ['nurse', 'mobile']]) {
		const page = clients[role].page;
		await page.reload();
		await page.getByRole('button', { name: '分析与方案', exact: true }).click();
		const sheet = page.getByRole('dialog', { name: '中医辅助', exact: true });
		await sheet.locator('.document').getByText(selected, { exact: true }).waitFor();
		await sheet.getByRole('button', { name: '原始完整稿', exact: true }).click();
		assert.equal((await sheet.locator('.document').innerText()).trim(), plan.body.trim());
		await page.screenshot({ path: output + '/' + viewport + '-original-plan.png', fullPage: true });
		await sheet.getByRole('button', { name: '本次采用正文', exact: true }).click();
		assert.equal((await sheet.locator('.document').innerText()).trim(), selected);
		await page.screenshot({ path: output + '/' + viewport + '-selected-plan.png', fullPage: true });
		await noOverflow(page);
		await sheet.getByRole('button', { name: '关闭管家面板', exact: true }).click();
	}
	state = await api('doctor', care);
	assert.equal(state.documents.find(x => x.id === plan.id).body, plan.body);
	assert.equal(state.documents.find(x => x.id === plan.id).adopted_body, selected);
	report.checks.original_and_selected_plan_exact_and_unchanged = true;
	// Historical compatibility boundary: the adoption API correctly rejects an
	// empty body, so override a GET response only. Exercise the built Markdown
	// renderer without writing invalid adoption state to the database.
	const compatibilityOriginal = '历史原文 {{user}} {{USER}}，仅作软件测试。';
	for (const [role, viewport] of [['doctor', 'desktop'], ['nurse', 'mobile']]) {
		const page = clients[role].page;
		const responsePath = origin + care;
		await page.route(responsePath, async route => {
			if (route.request().method() !== 'GET') return route.continue();
			const snapshot = JSON.parse(JSON.stringify(state));
			const document = snapshot.documents.find(x => x.id === plan.id);
			document.body = compatibilityOriginal; document.adopted_body = '';
			if (snapshot.active_plan?.id === plan.id) snapshot.active_plan = document;
			await route.fulfill({ json: snapshot });
		});
		await page.reload();
		await page.getByRole('button', { name: '分析与方案', exact: true }).click();
		const sheet = page.getByRole('dialog', { name: '中医辅助', exact: true });
		await sheet.getByRole('button', { name: '原始完整稿', exact: true }).click();
		await sheet.locator('.document').getByText(compatibilityOriginal, { exact: true }).waitFor();
		await sheet.getByRole('button', { name: '本次采用正文', exact: true }).click();
		await until(async () => (await sheet.locator('.document').innerText()).trim() === '', 'empty adopted prose clears original tokens');
		await page.screenshot({ path: output + '/' + viewport + '-empty-adopted.png' });
		await sheet.getByRole('button', { name: '原始完整稿', exact: true }).click();
		assert.equal((await sheet.locator('.document').innerText()).trim(), compatibilityOriginal);
		await page.screenshot({ path: output + '/' + viewport + '-verbatim-original.png' });
		await sheet.getByRole('button', { name: '关闭管家面板', exact: true }).click();
		await page.unroute(responsePath);
	}
	state = await api('doctor', care);
	assert.equal(state.documents.find(x => x.id === plan.id).body, plan.body);
	assert.equal(state.documents.find(x => x.id === plan.id).adopted_body, selected);
	report.checks.empty_adopted_and_verbatim_original_actual_renderer = true;
	assert.deepEqual(errors, []);
	report.checks.no_page_errors_or_mobile_overflow = true;
	await clients.nurse.page.screenshot({ path: output + '/mobile-restored.png' });
	console.log('PASS: two real browser accounts, serialized queue/waiting, live sync, offline/reload no duplicate messages, original and partial adopted plans independently readable; isolated synthetic data');
} catch (error) {
	// Playwright transport errors include Authorization/cookie headers in their
	// call log. Keep the failure and source location without printing credentials.
	report.error = String(error.message).split('\n')[0];
	report.error_location = String(error.stack).split('\n').find(line => line.includes('care_collaboration_build_ui.mjs:'))?.trim();
	for (const [role, client] of Object.entries(clients)) await client.page.screenshot({ path: output + '/' + role + '-failure.png' }).catch(() => {});
	throw new Error(report.error + (report.error_location ? '\n' + report.error_location : ''));
} finally {
	report.page_errors = errors;
	await writeFile(output + '/result.json', JSON.stringify(report, null, 2));
	await browser.close();
}
