import { defineConfig } from 'vite';
import { svelte, vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { fileURLToPath } from 'node:url';
const local = (path) => fileURLToPath(new URL(path, import.meta.url));
export default defineConfig({
	publicDir: 'static',
	cacheDir: 'node_modules/.vite-care-history',
	css: { postcss: { plugins: [] } },
	plugins: [svelte({ preprocess: vitePreprocess(), configFile: false })],
	resolve: {
		alias: [
			{ find: /^\$lib\/apis\/hospital$/, replacement: local('./fixtures/legacyApi.mjs') },
			{
				find: /^\$lib\/components\/common\/Modal.svelte$/,
				replacement: local('./fixtures/LegacyModal.svelte')
			},
			{
				find: /^\$lib\/components\/chat\/Messages\/Markdown.svelte$/,
				replacement: local('./fixtures/LegacyMarkdown.svelte')
			},
			{ find: '$lib', replacement: local('../src/lib') }
		]
	},
	optimizeDeps: {
		entries: ['test/care-history-cards.html'],
		noDiscovery: true,
		include: ['svelte', 'svelte/internal/client']
	},
	server: { host: '127.0.0.1', port: 5176, strictPort: true }
});
