/** Browser regression against the real Svelte card; synthetic fixtures, no login or real records. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir } from 'node:fs/promises';
const { chromium } = createRequire(import.meta.url)('playwright');
const origin = process.env.CARE_TEST_URL || 'http://127.0.0.1:5174';
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const errors = [];
page.on('pageerror', (error) => errors.push(error.message));
const failedRequests = [];
const pendingRequests = new Set();
page.on('request', (request) => pendingRequests.add(request.url()));
page.on('requestfinished', (request) => pendingRequests.delete(request.url()));
page.on('requestfailed', (request) =>
	failedRequests.push(request.url() + ': ' + request.failure()?.errorText)
);
const fields = [
	{
		key: 'profile.sex',
		label: '性别',
		options: [
			{ value: 'male', label: '男' },
			{ value: 'female', label: '女' }
		]
	},
	{ key: 'profile.birth_date', label: '出生日期' },
	{
		key: 'profile.calendar_type',
		label: '出生历法',
		options: [
			{ value: 'solar', label: '公历（阳历）' },
			{ value: 'lunar', label: '农历（阴历）' }
		]
	},
	{ key: 'profile.current_residence', label: '常居地' }
];
let state;
let lastPayload;
const field = (key) => page.locator(`[data-key="${key}"]`);
const province = () => page.getByRole('combobox', { name: '常居地省／直辖市', exact: true });
const city = () => page.getByRole('combobox', { name: '常居地市', exact: true });
const county = () => page.getByRole('combobox', { name: '常居地区／县', exact: true });
async function visit(intake = {}) {
	state = {
		revision: 1,
		intake,
		catalogue: { version: 'regression', groups: [{ id: 'basics', title: '客户资料', fields }] },
		client: { name: '合成控件测试', number: 'CONTROL-TEST' },
		collection: { group_id: 'basics', completed: false, started: true },
		active_plan: null,
		documents: [],
		tasks: []
	};
	await page.goto(origin + '/test/care-intake-controls.html', { waitUntil: 'commit' });
	await page
		.getByRole('button', { name: '完成本次采集' })
		.waitFor({ state: 'visible', timeout: 90000 });
	await page.evaluate(() => sessionStorage.clear());
	await page.reload();
	await page.getByRole('button', { name: '完成本次采集' }).waitFor({ state: 'visible' });
}
await page.route('**/test/care-intake-controls-seed.json', (route) =>
	route.fulfill({ json: state })
);
await page.route('**/api/v1/hospital/care/control-test/intake', async (route) => {
	lastPayload = route.request().postDataJSON();
	assert.equal(lastPayload.revision, state.revision);
	state = {
		...state,
		revision: state.revision + 1,
		intake: { ...state.intake, ...lastPayload.answers }
	};
	await route.fulfill({ json: state });
});
async function save() {
	const response = page.waitForResponse(
		(r) => r.url().endsWith('/control-test/intake') && r.request().method() === 'PUT'
	);
	await page.getByRole('button', { name: '保存，稍后继续', exact: true }).click();
	await response;
	await page.getByRole('button', { name: '完成本次采集' }).waitFor({ state: 'visible' });
	await page.waitForFunction(() => !document.querySelector('footer button').disabled);
}
try {
	await visit();
	const calendar = page.getByRole('textbox', { name: '出生日期', exact: true });
	const picker = page.getByLabel('出生日期日历', { exact: true });
	assert.equal(await picker.count(), 1, 'Calendar must exist before choosing a calendar system');
	assert.equal(await picker.getAttribute('type'), 'date');
	assert.equal(await picker.isEnabled(), true);
	await picker.evaluate((element) => {
		window.__pickerOpened = 0;
		element.showPicker = () => {
			window.__pickerOpened++;
		};
	});
	await picker.click();
	assert.equal(
		await page.evaluate(() => window.__pickerOpened),
		1,
		'Date picker must open on click'
	);
	await picker.fill('1980-06-15');
	assert.equal(await calendar.inputValue(), '1980-06-15');
	assert.equal(await field('profile.calendar_type').locator('select').last().inputValue(), '');
	await field('profile.calendar_type').locator('select').last().selectOption('lunar');
	assert.equal(
		await picker.getAttribute('type'),
		'date',
		'Picker must remain independent after changing calendar system'
	);
	assert.equal(await calendar.inputValue(), '1980-06-15');
	await calendar.fill('1950-02-30');
	assert.equal(
		await calendar.inputValue(),
		'1950-02-30',
		'Lunar original date must not be silently discarded'
	);
	assert.equal(
		await field('profile.current_residence').locator('input').count(),
		0,
		'Residence must not be a free text field'
	);
	assert.equal(await city().isDisabled(), true);
	await province().selectOption('130000');
	await city().selectOption('130100');
	await county().selectOption('130102');
	await save();
	assert.equal(lastPayload.answers['profile.current_residence'].value, '河北省/石家庄市/长安区');
	assert.equal(lastPayload.answers['profile.birth_date'].value, '1950-02-30');
	await page.reload();
	assert.equal(await province().inputValue(), '130000');
	assert.equal(await city().inputValue(), '130100');
	assert.equal(await county().inputValue(), '130102');
	assert.equal(await calendar.inputValue(), '1950-02-30');
	await province().selectOption('110000');
	assert.equal(
		await city().inputValue(),
		'110000',
		'Municipality city must be selected automatically'
	);
	assert.equal(await county().inputValue(), '', 'Province change must clear old county');
	await county().selectOption('110108');
	await save();
	assert.equal(lastPayload.answers['profile.current_residence'].value, '北京市/海淀区');
	await page.reload();
	assert.equal(await county().inputValue(), '110108');
	await province().selectOption('410000');
	await city().selectOption('__direct_counties__');
	await county().selectOption('419001');
	await save();
	assert.equal(lastPayload.answers['profile.current_residence'].value, '河南省/济源市');
	await page.reload();
	assert.equal(await city().inputValue(), '__direct_counties__');
	assert.equal(await county().inputValue(), '419001');
	await province().selectOption('130000');
	await city().selectOption('130100');
	await county().selectOption('130102');
	await city().selectOption('130200');
	assert.equal(await county().inputValue(), '', 'City change must clear old county');
	assert.equal(
		await county().locator('option[value="130102"]').count(),
		0,
		'Old county must not be offered under another city'
	);
	await province().selectOption('__overseas__');
	assert.equal(await city().isDisabled(), true);
	assert.equal(await county().isDisabled(), true);
	await save();
	assert.equal(lastPayload.answers['profile.current_residence'].value, '境外');
	await province().selectOption('__code_unavailable__:台湾省');
	await save();
	assert.equal(lastPayload.answers['profile.current_residence'].value, '台湾省');
	await visit({ 'profile.current_residence': { state: 'reported', value: '历史地址原文待核实' } });
	assert.ok(await page.getByText('历史地址待核验：', { exact: false }).isVisible());
	await save();
	assert.equal(
		lastPayload.answers['profile.current_residence'],
		undefined,
		'Unedited historical address must not be overwritten'
	);
	await field('profile.current_residence').locator('.field-heading select').selectOption('unknown');
	assert.equal(await province().count(), 0);
	await field('profile.current_residence')
		.locator('.field-heading select')
		.selectOption('reported');
	assert.ok(await page.getByText('历史地址待核验：', { exact: false }).isVisible());
	await province().selectOption('110000');
	await county().selectOption('110108');
	await page.reload();
	assert.equal(await county().inputValue(), '110108', 'Unsaved draft must restore cascade choices');
	await mkdir('../evidence/intake-controls', { recursive: true });
	await page.screenshot({ path: '../evidence/intake-controls/desktop.png', fullPage: true });
	await page.setViewportSize({ width: 375, height: 900 });
	await page.screenshot({ path: '../evidence/intake-controls/mobile.png', fullPage: true });
	assert.ok(
		await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
		'Mobile card must not overflow'
	);
	assert.deepEqual(errors, [], 'No browser exceptions');
	console.log(
		'PASS: independent date picker; lunar original preserved; province/city/county cascade; parent resets; municipality; direct counties; overseas; unavailable codes; legacy preservation; saved and draft restoration; mobile layout'
	);
} catch (error) {
	console.error({ errors, failedRequests, pendingRequests: [...pendingRequests] });
	throw error;
} finally {
	await browser.close();
}
