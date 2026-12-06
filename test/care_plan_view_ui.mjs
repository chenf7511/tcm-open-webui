/** Real companion/API helper, mocked HTTP and child renderers. No accounts or model calls. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');
const origin = process.env.CARE_PLAN_TEST_URL || 'http://127.0.0.1:5182';
assert.equal(new URL(origin).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const page = await browser.newPage();
const errors = [], writes = [];
page.on('pageerror', error => errors.push(error.message));
const doc = (id, body, adopted_body = null, more = {}) => ({ id, body, adopted_body,
	kind: 'wellness', status: 'ready', created_at: 1800000000 + Number(id),
	adopted_at: adopted_body === null ? null : 1800000001, adopted_by: '合成复核者', ...more });
let snapshot, generated, generationFailure = false, releaseGeneration;
const deferred = () => new Promise(resolve => { releaseGeneration = resolve; });
let generationGate;
await page.route('**/api/v1/hospital/care/synthetic-plan-only**', async route => {
	const request = route.request();
	if (request.method() === 'GET') return route.fulfill({ json: snapshot });
	writes.push({ path: new URL(request.url()).pathname, body: request.postDataJSON() });
	assert(request.url().endsWith('/documents'), 'View changes must never call adoption or any write endpoint');
	if (generationGate) await generationGate;
	if (generationFailure) return route.fulfill({ status: 503, json: { detail: '合成生成暂不可用' } });
	snapshot.documents.unshift(generated);
	return route.fulfill({ json: generated });
});
async function setup(documents, active = documents[0]) {
	snapshot = { revision: 1, intake: {}, catalogue: { version: 'synthetic', groups: [] },
		collection: { completed: true }, has_context: false, documents,
		active_plan: active || null, active_plan_id: active?.id || null, tasks: [], server_time: 1800000000 };
	await page.goto(origin + '/test/care-plan-view.html', { waitUntil: 'commit' });
	await page.getByRole('button', { name: '分析与方案', exact: true }).click();
	await page.getByRole('dialog', { name: '中医辅助' }).waitFor();
}
const sheet = page.getByRole('dialog', { name: '中医辅助' });
const text = sheet.getByTestId('plan-text');
const original = () => sheet.getByRole('button', { name: '原始完整稿', exact: true });
const adopted = () => sheet.getByRole('button', { name: '本次采用正文', exact: true });
async function expectText(expected) {
	await page.waitForFunction(value => document.querySelector('[data-testid="plan-text"]')?.textContent === value, expected);
	assert.equal(await text.textContent(), expected);
}
try {
	// 1. Distinct prose, accessible pressed states, clear provenance, no persistence writes.
	const first = doc('1', '原生成完整稿\n未采用部分', '仅采用正文');
	await setup([first]);
	await expectText(first.adopted_body);
	assert.equal(await adopted().getAttribute('aria-pressed'), 'true');
	await original().click();
	await expectText(first.body);
	assert.equal(await original().getAttribute('aria-pressed'), 'true');
	assert(await sheet.getByText(/不代表其中全部内容获采用或已执行/).isVisible());
	assert(await sheet.getByText(/原始生成稿 ·/).isVisible());
	await adopted().click();
	await expectText(first.adopted_body);
	assert.equal(writes.length, 0);
	assert.deepEqual(snapshot.documents[0], first);
	// 2. Closing/reopening and selecting a different plan both reset to adopted.
	await original().click();
	await sheet.getByRole('button', { name: '关闭管家面板' }).click();
	await page.getByRole('button', { name: '分析与方案', exact: true }).click();
	await expectText(first.adopted_body);
	const second = doc('2', '第二份原稿', '第二份采用');
	await setup([first, second]);
	await original().click();
	await sheet.getByRole('button', { name: new Date(second.created_at * 1000).toLocaleString('zh-CN') + ' · 已采用', exact: true }).click();
	await expectText(second.adopted_body);
	assert.equal(await adopted().getAttribute('aria-pressed'), 'true');
	// 3. Null/undefined or equal adopted body has no redundant switch; draft text survives.
	for (const item of [doc('3', '待复核原稿'), doc('4', '相同正文', '相同正文'), doc('5', '兼容原稿', undefined)]) {
		if (item.id === '5') delete item.adopted_body;
		await setup([item]);
		await expectText(item.body);
		assert.equal(await original().count(), 0);
		assert.equal(await adopted().count(), 0);
		assert(await sheet.getByText(new RegExp((item.adopted_at ? '已采用方案' : '待复核草稿') + ' ·')).isVisible());
	}
	// 4. An empty but present adopted body is not replaced with the original.
	await setup([doc('6', '未采用原稿', '')]);
	await expectText('');
	await original().click();
	await expectText('未采用原稿');
	await adopted().click();
	await expectText('');
	// 5. Generation resets original view; rapid submits are serialized by busy.
	await setup([first]);
	await original().click();
	generated = doc('7', '新原稿', '新采用');
	generationGate = deferred();
	const generate = sheet.getByRole('button', { name: '根据最新档案生成', exact: true });
	await generate.evaluate(button => { button.click(); button.click(); });
	await page.waitForFunction(() => document.querySelector('.care-sheet .primary')?.disabled);
	assert(await generate.isDisabled());
	releaseGeneration(); generationGate = null;
	await expectText(generated.adopted_body);
	assert.equal(writes.length, 1);
	assert.equal(await adopted().getAttribute('aria-pressed'), 'true');
	// 6. Network failure preserves the selected original and allows a safe retry.
	await original().click();
	generationFailure = true;
	await generate.click();
	await sheet.getByRole('alert').getByText('合成生成暂不可用').waitFor();
	await expectText(generated.body);
	assert(await generate.isEnabled());
	generationFailure = false;
	generated = doc('8', '重试原稿', '重试采用');
	await generate.click();
	await expectText(generated.adopted_body);
	assert.equal(await sheet.getByRole('alert').count(), 0);
	// 7. Empty state and failed/generating results do not expose stale original text.
	await setup([], null);
	assert.equal(await original().count(), 0);
	assert(await sheet.getByText(/根据已记录的信息整理分析/).isVisible());
	for (const status of ['generating', 'failed']) {
		await setup([doc('9', '仅保留失败原文', null, { status })]);
		assert.equal(await original().count(), 0);
		assert.equal(await adopted().count(), 0);
		assert.equal(await text.count(), status === 'failed' ? 1 : 0);
	}
	assert.deepEqual(errors, []);
	console.log('PASS: 7 component flows, distinct/null/equal/empty prose, provenance/pressed state, reopen/switch/generate reset, rapid submit, failure/retry, empty/generating/failed states; no backend/model/SMS calls');
} finally { await browser.close(); }
