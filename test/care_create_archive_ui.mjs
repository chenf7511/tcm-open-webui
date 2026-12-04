import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir } from 'node:fs/promises';
const { chromium } = createRequire(import.meta.url)('playwright');
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const output = process.env.CARE_UI_OUTPUT || '../.private/care-platform-20261204/create-archive-ui';
await mkdir(output, { recursive: true });
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
try {
	await page.goto('http://127.0.0.1:5176/test/care-create-archive.html', { waitUntil: 'commit' });
	await page.getByLabel('姓名', { exact: true }).fill('合成同名客户');
	assert(
		!(await page.getByLabel('已有机构编号（选填）', { exact: true }).getAttribute('required'))
	);
	await page.getByRole('button', { name: '查重并建档' }).click();
	assert.deepEqual(await page.evaluate(() => window.__submission), {
		name: '合成同名客户',
		number: '',
		confirmed: false
	});
	await page.goto('http://127.0.0.1:5176/test/care-create-archive.html?mode=same', {
		waitUntil: 'commit'
	});
	await page.getByLabel('姓名', { exact: true }).fill('合成同名客户');
	await page.getByRole('button', { name: '查重并建档' }).click();
	await page.getByText('男 · 出生日期：1950-01-02（公历）', { exact: true }).waitFor();
	await page.screenshot({ path: output + '/desktop-same-name.png', fullPage: true });
	await page.getByRole('button', { name: '确认是另一人，另建档案' }).click();
	assert((await page.evaluate(() => window.__submission)).confirmed);
	await page.setViewportSize({ width: 390, height: 844 });
	await page.screenshot({ path: output + '/mobile-same-name.png', fullPage: true });
	assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
	await page.getByRole('button', { name: /打开 合成同名客户/ }).click();
	assert.equal(await page.evaluate(() => window.__selected), 'synthetic-a');
	await page.goto('http://127.0.0.1:5176/test/care-create-archive.html?mode=number', {
		waitUntil: 'commit'
	});
	await page.getByLabel('姓名', { exact: true }).fill('另一个名字');
	await page.getByLabel('已有机构编号（选填）', { exact: true }).fill('HOSP-123');
	await page.getByRole('button', { name: '查重并建档' }).click();
	await page.getByRole('status').filter({ hasText: '该编号已有其他姓名' }).waitFor();
	assert.equal(await page.getByRole('button', { name: '确认是另一人，另建档案' }).count(), 0);
	await page.getByLabel('已有机构编号（选填）', { exact: true }).fill('');
	await page.getByRole('button', { name: '查重并建档' }).waitFor();
	assert.deepEqual(errors, []);
	console.log(
		'PASS: optional number, same-name identity hints/distinct choice, recycled record, number-conflict guard, desktop/mobile; no backend/model calls'
	);
} finally {
	await browser.close();
}
