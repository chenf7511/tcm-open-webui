/** Real sidebar component, synthetic data, no backend or clinical/model calls. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir } from 'node:fs/promises';
const { chromium } = createRequire(import.meta.url)('playwright');
const origin = 'http://127.0.0.1:5176/test/care-sidebar.html';
const output = process.env.CARE_UI_OUTPUT || '../.private/care-platform-20261204/sidebar-ui';
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const errors = [];
page.on('pageerror', (error) => errors.push(error.message));
const account = () => page.getByRole('button', { name: '账号菜单', exact: true });
async function screenshot(name) {
	await page.screenshot({ path: output + '/' + name + '.png', fullPage: true });
}
async function noOverflow() {
	assert(
		await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
		'Horizontal overflow'
	);
}
async function visit(params = '') {
	await page.goto(origin + params, { waitUntil: 'commit' });
	await account().waitFor({ state: 'attached' });
}
try {
	await visit();
	assert.equal(await page.getByRole('link', { name: '平台管理 · 全部机构与账号' }).count(), 0);
	const total = page.locator('.directory-total');
	assert.equal(await total.textContent(), '共 5 份');
	await screenshot('desktop-member');
	await account().click();
	await page.getByRole('menuitem', { name: '账号设置' }).waitFor();
	assert(
		await page
			.getByRole('menuitem', { name: '账号设置' })
			.evaluate((el) => el === document.activeElement)
	);
	await page.keyboard.press('ArrowDown');
	assert(
		await page
			.getByRole('menuitem', { name: '切换账号' })
			.evaluate((el) => el === document.activeElement)
	);
	await screenshot('desktop-account-menu');
	await page.keyboard.press('Escape');
	assert.equal(await page.getByRole('menu').count(), 0);
	assert(await account().evaluate((el) => el === document.activeElement));
	await page.keyboard.press('ArrowUp');
	await page.getByRole('menuitem', { name: '切换账号' }).click();
	assert.equal(await page.getByLabel('操作结果').textContent(), 'signout');
	await account().click();
	await page.getByRole('menuitem', { name: '账号设置' }).click();
	assert.equal(await page.getByLabel('操作结果').textContent(), 'settings');
	await account().click();
	await page.getByRole('heading', { name: '客户目录', exact: true }).click();
	assert.equal(await page.getByRole('menu').count(), 0, 'Outside click closes menu');
	await page.getByRole('button', { name: '新建档案', exact: true }).click();
	assert.equal(await page.getByLabel('操作结果').textContent(), 'create');
	await page.getByRole('button', { name: '医院说明与经验', exact: true }).click();
	assert.equal(await page.getByLabel('操作结果').textContent(), 'knowledge');
	await page.getByRole('button', { name: '回收站', exact: true }).click();
	assert.equal(await page.getByLabel('操作结果').textContent(), 'trash');
	await page.getByRole('textbox', { name: '搜索客户' }).fill('王');
	assert.equal(await page.locator('.resident-row').count(), 1);
	assert.equal(await total.textContent(), '共 5 份');
	await page.getByRole('textbox', { name: '搜索客户' }).fill('不存在');
	await page.getByText('没有找到匹配的档案').waitFor();
	assert.equal(await total.textContent(), '共 5 份');
	await visit('?empty');
	assert.equal(await total.textContent(), '共 0 份');
	for (const state of ['pending', 'error']) {
		await visit('?' + state);
		assert.equal(await total.count(), 0);
	}
	await visit('?admin&long');
	await page.getByRole('combobox', { name: '当前所属机构' }).selectOption('test-b');
	assert.equal(await page.getByLabel('操作结果').textContent(), 'hospital:test-b');
	assert.equal(await total.textContent(), '共 1001 份');
	assert.equal(await page.locator('.resident-row').count(), 60);
	assert(await page.getByRole('link', { name: '平台管理 · 全部机构与账号' }).isVisible());
	const before = await account().boundingBox();
	await page.locator('.directory-list').evaluate((el) => (el.scrollTop = el.scrollHeight));
	assert.deepEqual(
		await account().boundingBox(),
		before,
		'Account stays anchored while directory scrolls'
	);
	await screenshot('desktop-admin-long-directory');
	await noOverflow();
	await page.setViewportSize({ width: 1024, height: 620 });
	await account().click();
	const menuBox = await page.getByRole('menu').boundingBox();
	assert(menuBox.y >= 0 && menuBox.y + menuBox.height <= 620);
	await screenshot('compact-desktop-account-menu');
	await page.keyboard.press('Escape');
	await page.setViewportSize({ width: 390, height: 844 });
	await account().waitFor({ state: 'hidden' });
	await page.getByRole('button', { name: '打开客户目录' }).click();
	await account().waitFor({ state: 'visible' });
	assert(await total.isVisible());
	assert.equal(await total.textContent(), '共 1001 份');
	await page.locator('.directory-list').evaluate((el) => (el.scrollTop = 0));
	await page.locator('aside').screenshot({
		path: output + '/mobile-directory-total.png',
		animations: 'disabled'
	});
	const label = await total.boundingBox();
	const create = await page.getByRole('button', { name: '新建档案', exact: true }).boundingBox();
	assert(label.x > 0 && label.x + label.width < create.x, 'Total has space next to create');
	await page.getByRole('combobox', { name: '当前所属机构' }).selectOption('test-a');
	assert.equal(await total.textContent(), '共 5 份');
	await account().click();
	await screenshot('mobile-account-menu');
	await noOverflow();
	await page.keyboard.press('Escape');
	await page.getByRole('button', { name: '收起客户目录' }).click();
	await account().waitFor({ state: 'hidden' });
	await page.setViewportSize({ width: 390, height: 620 });
	await page.getByRole('button', { name: '打开客户目录' }).click();
	await account().click();
	const mobileMenu = await page.getByRole('menu').boundingBox();
	assert(
		mobileMenu.y >= 0 && mobileMenu.y + mobileMenu.height <= 620,
		'Small-height menu remains on-screen'
	);
	await screenshot('mobile-small-height');
	await page.setViewportSize({ width: 1440, height: 1000 });
	await visit('?dark&admin');
	await account().click();
	await screenshot('desktop-dark');
	await noOverflow();
	assert.deepEqual(errors, []);
	console.log(
		'PASS: sidebar actions, menu keyboard/outside/focus, org switch/search, anchored footer, long directory, desktop/mobile/short viewport/dark; no page errors'
	);
} finally {
	await browser.close();
}
