/** Actual built create dialog and isolated backend; synthetic archives, no model requests. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile, mkdir } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
const { chromium } = createRequire(import.meta.url)('playwright');
const origin = 'http://127.0.0.1:5179';
assert(process.env.CARE_ADMIN_FIXTURE);
const fixture = JSON.parse(await readFile(process.env.CARE_ADMIN_FIXTURE, 'utf8'));
const output = process.env.CARE_UI_OUTPUT || '../.private/care-platform-20261204/archive-build-ui';
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const page = await context.newPage();
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
const run = randomUUID().slice(0, 8),
	owned = new Set();
let headers;
async function call(path, method = 'GET', data) {
	const r = await context.request.fetch(origin + path, { method, headers, data });
	assert(r.ok(), `Synthetic API status ${r.status()}`);
	return r.json();
}
const ward = '/api/v1/hospital/residents';
try {
	const session = await (
		await context.request.post(origin + '/api/v1/auths/signin', {
			data: { email: fixture.email, password: fixture.password }
		})
	).json();
	assert(session.token);
	headers = {
		Authorization: 'Bearer ' + session.token,
		'X-Care-Hospital-ID': fixture.hospital_ids[0]
	};
	await context.addInitScript(({ token }) => localStorage.setItem('token', token), {
		token: session.token
	});
	const name = '同名界面合成' + run;
	const existing = (await call(ward, 'POST', { name, request_id: randomUUID() })).resident;
	owned.add(existing.id);
	const care = '/api/v1/hospital/care/' + existing.id;
	const state = await call(care);
	await call(care + '/intake', 'PUT', {
		revision: state.revision,
		answers: Object.fromEntries(
			Object.entries({
				'profile.sex': 'male',
				'profile.birth_date': '1950-01-02',
				'profile.calendar_type': 'solar'
			}).map(([key, value]) => [key, { value, state: 'reported' }])
		)
	});
	await page.goto(origin + '/care?hospital=' + fixture.hospital_ids[0]);
	await page.getByRole('button', { name: '新建档案', exact: true }).first().click();
	const dialog = page.getByRole('dialog', { name: '新建档案', exact: true });
	await dialog.getByLabel('姓名', { exact: true }).fill(name);
	assert.equal(
		await dialog.getByLabel('已有机构编号（选填）', { exact: true }).getAttribute('required'),
		null
	);
	await dialog.getByRole('button', { name: '查重并建档' }).click();
	await dialog.getByText('男 · 出生日期：1950-01-02（公历）', { exact: true }).waitFor();
	await page.screenshot({ path: output + '/desktop-same-name.png', fullPage: true });
	await dialog.getByRole('button', { name: '确认是另一人，另建档案' }).click();
	await page.waitForURL(
		(url) =>
			url.pathname === '/care' &&
			url.searchParams.has('resident') &&
			url.searchParams.get('resident') !== existing.id
	);
	const distinctId = new URL(page.url()).searchParams.get('resident');
	owned.add(distinctId);
	const distinct = await call(ward + '/' + distinctId);
	assert.notEqual(distinct.number, existing.number);
	await page
		.locator('.chat-pane [contenteditable="true"]')
		.first()
		.waitFor({ state: 'visible', timeout: 90000 });
	await page.setViewportSize({ width: 390, height: 844 });
	await page.getByRole('button', { name: '打开客户目录', exact: true }).click();
	await page.getByRole('button', { name: '新建档案', exact: true }).first().click();
	await dialog.getByLabel('姓名', { exact: true }).fill('手机新建合成' + run);
	await page.screenshot({ path: output + '/mobile-name-only.png', fullPage: true });
	assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
	await dialog.getByRole('button', { name: '查重并建档' }).click();
	await page.waitForURL(
		(url) =>
			url.pathname === '/care' &&
			url.searchParams.has('resident') &&
			url.searchParams.get('resident') !== distinctId
	);
	const mobileId = new URL(page.url()).searchParams.get('resident');
	owned.add(mobileId);
	const mobile = await call(ward + '/' + mobileId);
	assert.match(mobile.number, /^QY-[0-9A-F]{12}$/);
	assert.deepEqual(errors, []);
	console.log(
		'PASS: production-build same-name hints/distinct choice, name-only mobile creation, optional number, scoped auto numbers; no page errors/model requests'
	);
} catch (error) {
	await page.screenshot({ path: output + '/failure.png', fullPage: true });
	throw error;
} finally {
	await page.close();
	try {
		for (const id of owned) {
			const row = await call(ward + '/' + id);
			assert(row.name.includes(run) && row.hospital_id === fixture.hospital_ids[0]);
			const recycled = (
				await call(ward + '/' + id, 'DELETE', { revision: row.revision, number: row.number })
			).resident;
			await call(ward + '/' + id + '/purge', 'DELETE', {
				revision: recycled.revision,
				number: row.number,
				confirmed: true,
				request_id: randomUUID()
			});
		}
	} finally {
		await browser.close();
	}
}
