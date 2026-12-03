import { defineConfig } from 'vite';
import { svelte, vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { fileURLToPath } from 'node:url';

// Isolate the real intake card from the application router and authentication.
export default defineConfig({
	plugins: [
		{
			name: 'care-test-session',
			resolveId(id) {
				if (id.startsWith('/__care-test-')) return '\0' + id;
			},
			load(id) {
				if (id === '\0/__care-test-stores')
					return "import { writable } from 'svelte/store'; export const user = writable(undefined);";
				if (id === '\0/__care-test-constants')
					return "export const WEBUI_API_BASE_URL = '/api/v1';";
			}
		},
		svelte({ preprocess: vitePreprocess(), configFile: false })
	],
	resolve: {
		alias: [
			{ find: /^\$lib\/stores$/, replacement: '/__care-test-stores' },
			{ find: /^\$lib\/constants$/, replacement: '/__care-test-constants' },
			{ find: '$lib', replacement: fileURLToPath(new URL('../src/lib', import.meta.url)) }
		]
	},
	optimizeDeps: { entries: ['test/care-intake-controls.html'] },
	server: { host: '127.0.0.1', port: 5174, strictPort: true }
});
