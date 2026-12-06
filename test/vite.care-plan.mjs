import { defineConfig } from 'vite';
import { svelte, vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { compile } from 'svelte/compiler';
import { fileURLToPath } from 'node:url';

// Run the actual companion and API helper. Child rendering is a small stub;
// the built-app collaboration test covers the real Markdown and modal stack.
const children = {
	modal: '<script>export let show; export let ariaLabel;</script>{#if show}<section role="dialog" aria-label={ariaLabel}><slot /></section>{/if}',
	markdown: '<script>export let content;</script><pre data-testid="plan-text">{content}</pre>',
	intake: '<div></div>'
};
export default defineConfig({
	plugins: [{
		name: 'care-plan-test-children',
		enforce: 'pre',
		resolveId(id, importer) {
			if (id === '/__care-plan-constants') return '\0care-plan-constants';
			if (!importer?.endsWith('/CareCompanion.svelte')) return;
			if (id.endsWith('/Modal.svelte')) return '\0care-plan-modal';
			if (id.endsWith('/Markdown.svelte')) return '\0care-plan-markdown';
			if (id === './CareIntakeCard.svelte') return '\0care-plan-intake';
		},
		load(id) {
			if (id === '\0care-plan-constants') return "export const WEBUI_API_BASE_URL = '/api/v1';";
			const child = children[id.replace('\0care-plan-', '')];
			if (child) return compile(child, { filename: id + '.svelte', generate: 'client' }).js.code;
		}
	}, svelte({ preprocess: vitePreprocess(), configFile: false })],
	resolve: { alias: [
		{ find: /^\$lib\/constants$/, replacement: '/__care-plan-constants' },
		{ find: '$lib', replacement: fileURLToPath(new URL('../src/lib', import.meta.url)) }
	] },
	optimizeDeps: { entries: ['test/care-plan-view.html'] },
	server: { host: '127.0.0.1', port: 5182, strictPort: true }
});
