import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile, mkdir } from 'node:fs/promises';
const { chromium } = createRequire(import.meta.url)('playwright');
const fixture = process.env.CARE_LEGACY_FIXTURE
	? JSON.parse(await readFile(process.env.CARE_LEGACY_FIXTURE, 'utf8'))
	: null;
const origin = fixture ? 'http://127.0.0.1:5179' : 'http://127.0.0.1:5176';
const output = process.env.CARE_UI_OUTPUT || '../.private/care-platform-20261204/history-cards-ui';
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const page = await context.newPage(),
	errors = [];
page.on('pageerror', (error) => errors.push(error.message));
let generationCalls = 0;
page.on('request', (request) => {
	if (/\/chat\/completions|\/documents$/.test(request.url()) && request.method() === 'POST')
		generationCalls++;
});
let headers;
try {
	if (fixture) {
		const result = await context.request.post(origin + '/api/v1/auths/signin', {
			data: { email: fixture.email, password: fixture.password }
		});
		const session = await result.json();
		assert(session.token, 'Synthetic login failed');
		headers = {
			Authorization: 'Bearer ' + session.token,
			'X-Care-Hospital-ID': fixture.hospital_ids[0]
		};
		await context.addInitScript(({ token }) => localStorage.setItem('token', token), {
			token: session.token
		});
		await page.goto(
			origin + '/care?hospital=' + fixture.hospital_ids[0] + '&resident=' + fixture.resident_id
		);
		await page.locator('.chat-pane [contenteditable="true"]').waitFor();
		await page.getByRole('button', { name: '历史诊断与方案', exact: true }).click();
	} else await page.goto(origin + '/test/care-history-cards.html');
	const history = page.getByRole('region', { name: '岐元笔记历史对话' });
	await history.getByText(/11份结果/).waitFor();
	assert.equal(await history.getByLabel('选择就诊记录').locator('option').count(), 3);
	assert.equal(await history.locator('.history-card').count(), 3);
	assert.equal(await history.locator('.history-card .field-grid').count(), 0);
	const cards = await history
		.locator('.history-card')
		.evaluateAll((items) => items.map((item) => item.getBoundingClientRect().top));
	assert(Math.max(...cards) - Math.min(...cards) < 2, 'Desktop cards must share a row');
	await page.screenshot({ path: output + '/desktop-cards.png', fullPage: true });
	async function visit(number) {
		const picker = history.getByLabel('选择就诊记录');
		const value = await picker.evaluate(
			(el, n) =>
				[...el.options].find((option) => option.textContent.includes('第' + n + '次')).value,
			number
		);
		await picker.selectOption(value);
	}
	const reader = page.getByRole('dialog', { name: '历史结果阅读' });
	const card = (title) =>
		history.locator('.history-card').filter({
			has: page.getByRole('heading', { name: title, exact: true })
		});
	await visit(1);
	const heldWellness = card('康养方案');
	assert((await heldWellness.textContent()).includes('原结果：暂缓康养干预'));
	assert((await heldWellness.locator('.excerpt').textContent()).includes('合成资料核实安排'));
	assert(!(await heldWellness.locator('.excerpt').textContent()).includes('合成诊断依据'));
	await heldWellness.getByRole('button', { name: '查看完整内容' }).click();
	await reader.getByText('原检查执行内容', { exact: true }).waitFor();
	await reader
		.getByText('原记录仅列观察、检查和转诊安排，未列出具体康养干预项目。', { exact: true })
		.waitFor();
	await reader.getByText('不适用', { exact: true }).waitFor();
	assert(!/safety_hold|not_applicable|synthetic-check/.test(await reader.innerText()));
	await reader.getByRole('button', { name: '来源与原始内容', exact: true }).click();
	assert((await reader.locator('pre').textContent()).includes('safety_hold'));
	assert((await reader.locator('pre').textContent()).includes('synthetic-check'));
	await reader.getByRole('button', { name: '关闭历史结果', exact: true }).click();
	await card('治疗辅助').getByRole('button', { name: '查看完整内容' }).click();
	await reader.getByText('原结果：暂缓治疗干预', { exact: true }).waitFor();
	await reader.getByText('原协作执行内容', { exact: true }).waitFor();
	assert(!(await reader.innerText()).includes('原检查执行内容'));
	await reader.getByRole('button', { name: '关闭历史结果', exact: true }).click();
	await card('中西医诊断').getByRole('button', { name: '查看完整内容' }).click();
	await reader.getByRole('button', { name: '辨证维度', exact: true }).click();
	await reader.getByRole('button', { name: '八纲辨证', exact: true }).waitFor();
	await reader.getByText('本轮相关', { exact: true }).waitFor();
	assert(!/eight_principles|synthetic-evidence|conflict/.test(await reader.innerText()));
	await reader.getByRole('button', { name: '问题分析', exact: true }).click();
	await reader.getByText('其他疾病的可能', { exact: true }).waitFor();
	await reader.getByText('资料不足', { exact: true }).waitFor();
	await reader.getByRole('button', { name: '关闭历史结果', exact: true }).click();
	await visit(2);
	const wellness = history
		.locator('.history-card')
		.filter({ has: page.getByRole('heading', { name: '康养方案', exact: true }) });
	assert(
		(
			await wellness.locator('select').evaluate((el) => el.selectedOptions[0].textContent)
		).startsWith('原版本 3')
	);
	await wellness.getByRole('button', { name: '查看完整内容' }).click();
	await reader.getByText('原执行内容甲', { exact: true }).waitFor();
	await reader.getByText('数值', { exact: true }).waitFor();
	await reader.getByText('原补充说明', { exact: true }).waitFor();
	await reader.getByText('已明确', { exact: true }).waitFor();
	await reader.getByRole('button', { name: '内容概览', exact: true }).click();
	await reader
		.getByText('原安全目标独立保存，不可因默认项目页而无法查看。', { exact: true })
		.waitFor();
	await reader.getByRole('button', { name: '具体项目', exact: true }).click();
	assert(
		!/specified|not_applicable|diet_nutrition|synthetic-wellness-action/.test(
			await reader.innerText()
		)
	);
	if (fixture) {
		await reader.getByRole('button', { name: '关闭历史结果', exact: true }).focus();
		await page.keyboard.press('Shift+Tab');
		assert(
			await reader.evaluate((el) => el.contains(document.activeElement)),
			'Reader focus must stay inside the real modal'
		);
	}
	assert.equal(await reader.locator('details').count(), 0);
	await reader.getByRole('button', { name: '具体项目', exact: true }).click();
	await reader.getByText('原执行内容甲', { exact: true }).waitFor();
	await reader.getByRole('button', { name: '合成项目乙', exact: true }).click();
	await reader.getByText('原执行内容乙', { exact: true }).waitFor();
	await page.screenshot({ path: output + '/desktop-reader.png', fullPage: true });
	const oldVersion = await reader
		.getByLabel('阅读版本')
		.evaluate(
			(el) => [...el.options].find((option) => option.textContent.startsWith('原版本 1')).value
		);
	await reader.getByLabel('阅读版本').selectOption(oldVersion);
	await reader.getByRole('button', { name: '原记录的目标与依据', exact: true }).click();
	await reader.getByText('合成康养版本1', { exact: true }).waitFor();
	await reader.getByRole('button', { name: '来源与原始内容', exact: true }).click();
	assert((await reader.locator('pre').textContent()).includes('原执行内容甲'));
	await page.keyboard.press('Escape');
	await reader.waitFor({ state: 'hidden' });
	assert(
		(
			await wellness.locator('select').evaluate((el) => el.selectedOptions[0].textContent)
		).startsWith('原版本 1')
	);
	await card('治疗辅助').getByRole('button', { name: '查看完整内容' }).click();
	await reader.getByText('原治疗辅助执行说明，仅用于界面测试。', { exact: true }).waitFor();
	await reader.getByText('中药方药', { exact: true }).waitFor();
	await reader.getByText('每剂', { exact: true }).waitFor();
	await reader.getByText('0', { exact: true }).waitFor();
	await reader.getByText('g', { exact: true }).waitFor();
	await reader.getByRole('button', { name: '关闭历史结果', exact: true }).click();
	await visit(3);
	await history
		.locator('.history-card')
		.filter({ has: page.getByRole('heading', { name: '中西医诊断', exact: true }) })
		.getByRole('button', { name: '查看完整内容' })
		.click();
	await reader.getByText('原样模板 {{user}}', { exact: false }).waitFor();
	await reader.getByText('原系统功能测试选定草稿（非临床确认）', { exact: false }).waitFor();
	await reader.getByText('原系统医生确认记录', { exact: false }).waitFor();
	await reader.getByRole('button', { name: '关闭历史结果', exact: true }).click();
	await page.reload();
	if (fixture) await page.locator('.chat-pane [contenteditable="true"]').waitFor();
	await history.getByText(/11份结果/).waitFor();
	assert(
		(
			await history.getByLabel('选择就诊记录').evaluate((el) => el.selectedOptions[0].textContent)
		).includes('第3次')
	);
	await page.setViewportSize({ width: 390, height: 844 });
	assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
	await page.screenshot({ path: output + '/mobile-cards.png', fullPage: true });
	await visit(2);
	await wellness.getByRole('button', { name: '查看完整内容' }).click();
	await reader.getByRole('button', { name: '具体项目', exact: true }).click();
	assert((await reader.boundingBox()).width <= 390);
	assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
	assert.equal(await page.evaluate(() => window.scrollY), 0);
	await page.screenshot({ path: output + '/mobile-reader.png', fullPage: true });
	assert.equal(generationCalls, 0);
	assert.deepEqual(errors, []);
	console.log(
		'PASS: separate diagnosis/wellness/treatment, safety-held original results, arrangements first, Chinese enums/references, preserved quantities and raw source, versions 3→1, exact narrative, desktop/mobile real-modal behavior, no model calls'
	);
} catch (error) {
	await page.screenshot({ path: output + '/failure.png', fullPage: true }).catch(() => {});
	console.error(
		String(error.message)
			.split('\n')[0]
			.replace(/Bearer\s+\S+/g, 'Bearer [redacted]')
	);
	console.error(
		String(error.stack)
			.split('\n')
			.filter((line) => line.includes('care_history_cards_ui.mjs'))
			.join('\n')
	);
	process.exitCode = 1;
} finally {
	if (fixture && headers) {
		try {
			const path = origin + '/api/v1/hospital/residents/' + fixture.resident_id;
			const row = await (await context.request.get(path, { headers })).json();
			assert(row.id === fixture.resident_id && row.name.startsWith('历史对话合成'));
			const recycled = await (
				await context.request.delete(path, {
					headers,
					data: { revision: row.revision, number: row.number }
				})
			).json();
			assert(
				(
					await context.request.delete(path + '/purge', {
						headers,
						data: {
							revision: recycled.resident.revision,
							number: recycled.resident.number,
							confirmed: true,
							request_id: crypto.randomUUID()
						}
					})
				).ok()
			);
		} catch {
			console.error('Synthetic fixture cleanup needs retry');
			process.exitCode = 1;
		}
	}
	await browser.close();
}
