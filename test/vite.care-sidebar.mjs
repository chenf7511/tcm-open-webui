import { defineConfig } from 'vite';
import { svelte, vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { fileURLToPath } from 'node:url';

export default defineConfig({
	publicDir: 'static',
	cacheDir: 'node_modules/.vite-care-sidebar',
	css: { postcss: { plugins: [] } },
	plugins: [
		{
			name: 'sidebar-test-constants',
			resolveId(id) {
				if (id === '/__sidebar-constants') return '\0' + id;
			},
			load(id) {
				if (id === '\0/__sidebar-constants')
					return "import version from '/deploy/care-version.json'; export const APP_NAME = '岐元中医智能体'; export const CARE_PRODUCT_VERSION = version.version;";
			}
		},
		svelte({ preprocess: vitePreprocess(), configFile: false })
	],
	resolve: {
		alias: [
			{ find: /^\$lib\/constants$/, replacement: '/__sidebar-constants' },
			{ find: '$lib', replacement: fileURLToPath(new URL('../src/lib', import.meta.url)) }
		]
	},
	optimizeDeps: {
		entries: ['test/care-sidebar.html'],
		noDiscovery: true,
		include: ['svelte', 'svelte/internal/client']
	},
	server: { host: '127.0.0.1', port: 5176, strictPort: true }
});
