/** Real phone form, synthetic mocked transport: never sends SMS. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir } from 'node:fs/promises';
const { chromium } = createRequire(import.meta.url)('playwright');
const output = process.env.CARE_UI_OUTPUT || '../.private/care-platform-20261204/phone-login-ui';
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const errors = [];
page.on('pageerror', (error) => errors.push(error.message));
let sends = 0,
	verifies = 0,
	failSend = false,
	failVerify = true;
await page.route('**/api/v1/care-phone-auth/code', async (route) => {
	assert.deepEqual(route.request().postDataJSON(), { mobile: '18800000000' });
	sends++;
	await route.fulfill({
		status: failSend ? 503 : 200,
		json: failSend
			? { detail: '合成认证服务暂不可用' }
			: { masked_mobile: '188****0000', delivery: 'simulated' }
	});
});
await page.route('**/api/v1/care-phone-auth/continue', async (route) => {
	assert.deepEqual(route.request().postDataJSON(), { mobile: '18800000000', code: '123456' });
	verifies++;
	await route.fulfill({
		status: failVerify ? 401 : 200,
		json: failVerify ? { detail: '验证码错误或已失效' } : { token: 'synthetic-browser-session' }
	});
});
try {
	await page.goto('http://127.0.0.1:5176/test/care-phone-login.html', { waitUntil: 'commit' });
	await page.getByRole('heading', { name: '登录岐元中医智能体' }).waitFor();
	assert.equal(await page.locator('form').count(), 1);
	assert.equal(await page.locator('input[type=email],input[type=password]').count(), 0);
	const send = page.getByRole('button', { name: '获取验证码', exact: true });
	assert(await send.isDisabled());
	await page.getByLabel('手机号', { exact: true }).fill('18800000000');
	failSend = true;
	await send.click();
	await page.getByRole('alert').filter({ hasText: '合成认证服务暂不可用' }).waitFor();
	assert(await send.isEnabled());
	failSend = false;
	await send.click();
	await page.getByRole('status').filter({ hasText: '188****0000' }).waitFor();
	assert(await page.getByRole('button', { name: /秒后重发/ }).isDisabled());
	await page.getByLabel('验证码', { exact: true }).fill('123456');
	await page.getByRole('button', { name: '登录', exact: true }).click();
	await page.getByRole('alert').filter({ hasText: '验证码错误或已失效' }).waitFor();
	assert(await page.getByRole('button', { name: '登录', exact: true }).isEnabled());
	failVerify = false;
	await page.getByRole('button', { name: '登录', exact: true }).click();
	await page.waitForFunction(() => window.__session?.token === 'synthetic-browser-session');
	assert.equal(sends, 2);
	assert.equal(verifies, 2);
	await page.screenshot({ path: output + '/desktop-phone-login.png', fullPage: true });
	await page.setViewportSize({ width: 390, height: 844 });
	await page.screenshot({ path: output + '/mobile-phone-login.png', fullPage: true });
	assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
	await page.goto('http://127.0.0.1:5176/test/care-phone-login.html?dark', { waitUntil: 'commit' });
	await page.getByRole('heading').waitFor();
	await page.screenshot({ path: output + '/mobile-phone-login-dark.png', fullPage: true });
	assert.deepEqual(errors, []);
	console.log(
		'PASS: single phone form, validation, simulated send/error/countdown, verify/retry/session, desktop/mobile/dark; SMS sent=0'
	);
} finally {
	await browser.close();
}
