/** Actual auth route/build with isolated QA session; mocked phone transport, no SMS. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir, readFile } from 'node:fs/promises';
const { chromium } = createRequire(import.meta.url)('playwright');
const origin = process.env.CARE_TEST_URL || 'http://127.0.0.1:5179';
assert.equal(new URL(origin).hostname, '127.0.0.1');
assert(process.env.CARE_ADMIN_FIXTURE);
const fixture = JSON.parse(await readFile(process.env.CARE_ADMIN_FIXTURE, 'utf8'));
const output = process.env.CARE_UI_OUTPUT || '../.private/care-platform-20261204/phone-auth-build';
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const page = await context.newPage();
const errors = [];
page.on('pageerror', (error) => errors.push(error.message));
let mode = 'hold',
	releaseConfig;
let configStarted;
const firstConfig = new Promise((resolve) => (configStarted = resolve));
await page.route('**/api/v1/care-phone-auth/config', async (route) => {
	if (mode === 'hold') {
		configStarted();
		await new Promise((resolve) => (releaseConfig = resolve));
		return route.fulfill({ status: 503, json: { detail: 'Synthetic unavailable' } });
	}
	return route.fulfill({ json: { enabled: mode !== 'disabled', mode: 'native' } });
});
let verifyCount = 0;
try {
	const login = await context.request.post(origin + '/api/v1/auths/signin', {
		data: { email: fixture.email, password: fixture.password }
	});
	assert(login.ok());
	const session = await login.json();
	await context.clearCookies();
	const destination = '/care?hospital=' + fixture.hospital_ids[0];
	await page.goto(origin + '/auth?redirect=' + encodeURIComponent(destination), {
		waitUntil: 'commit'
	});
	let configTimer;
	try {
		await Promise.race([
			firstConfig,
			new Promise((_, reject) => {
				configTimer = setTimeout(() => reject(new Error('Native phone config was not requested')), 15000);
			})
		]);
	} finally {
		clearTimeout(configTimer);
	}
	assert.equal(
		await page.locator('input[type=email],input[type=password]').count(),
		0,
		'No fallback flash while config is loading'
	);
	releaseConfig();
	await page.getByText('暂时无法连接登录服务，请重试。', { exact: true }).waitFor();
	assert.equal(
		await page.locator('input[type=email],input[type=password]').count(),
		0,
		'Config failure stays closed'
	);
	mode = 'enabled';
	await page.getByRole('button', { name: '重新连接' }).click();
	await page.getByLabel('手机号', { exact: true }).waitFor();
	assert.equal(await page.locator('form').count(), 1);
	assert.equal(await page.locator('input[type=email],input[type=password]').count(), 0);
	assert.equal(
		await page.getByRole('heading', { name: '登录岐元中医智能体', exact: true }).count(),
		1
	);
	await page.screenshot({ path: output + '/desktop-phone-auth.png', fullPage: true });
	await page.setViewportSize({ width: 390, height: 844 });
	await page.screenshot({ path: output + '/mobile-phone-auth.png', fullPage: true });
	assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
	// The old query-string switch cannot revive a second email form in phone mode.
	await page.goto(origin + '/auth?form=signin&redirect=' + encodeURIComponent(destination));
	await page.getByLabel('手机号', { exact: true }).waitFor();
	assert.equal(await page.locator('input[type=email],input[type=password]').count(), 0);
	await page.route('**/api/v1/care-phone-auth/code', (route) =>
		route.fulfill({ json: { masked_mobile: '188****0000', delivery: 'simulated' } })
	);
	await page.route('**/api/v1/care-phone-auth/continue', (route) => {
		assert.deepEqual(route.request().postDataJSON(), { mobile: '18800000000', code: '123456' });
		verifyCount++;
		return route.fulfill({ json: session });
	});
	await page.getByLabel('手机号', { exact: true }).fill('18800000000');
	await page.getByRole('button', { name: '获取验证码', exact: true }).click();
	await page.getByRole('status').filter({ hasText: '188****0000' }).waitFor();
	await page.getByLabel('验证码', { exact: true }).fill('123456');
	await page.getByRole('button', { name: '登录', exact: true }).click();
	await page.waitForURL(
		(url) =>
			url.pathname === '/care' && url.searchParams.get('hospital') === fixture.hospital_ids[0]
	);
	await page.getByRole('button', { name: '打开客户目录', exact: true }).click();
	await page.getByRole('button', { name: '账号菜单', exact: true }).waitFor({ state: 'visible' });
	await page.getByRole('link', { name: '平台管理 · 全部机构与账号', exact: true }).waitFor({ state: 'visible' });
	assert.equal(verifyCount, 1);
	assert.deepEqual(errors, []);
	console.log(
		'PASS: actual auth page single phone form, config pending/failure/retry, no email bypass, desktop/mobile, existing session callback and scoped redirect; SMS sent=0'
	);
} catch (error) {
	await page.screenshot({ path: output + '/failure.png', fullPage: true });
	throw error;
} finally {
	await browser.close();
}
