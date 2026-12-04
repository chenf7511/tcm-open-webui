<script lang="ts">
	export let name:
		| 'building'
		| 'book'
		| 'manage'
		| 'search'
		| 'plus'
		| 'chevron'
		| 'more'
		| 'trash'
		| 'settings'
		| 'switch'
		| 'tasks'
		| 'close';
	const paths = {
		building:
			'M4 21V5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v16M2 21h20M9 21v-4h6v4M8 7h1m6 0h1M8 11h1m6 0h1',
		book: 'M12 5c-3-2-6-2-10-1v15c4-1 7-1 10 1 3-2 6-2 10-1V4c-4-1-7-1-10 1Zm0 0v15',
		manage: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
		search: 'M21 21l-5-5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z',
		plus: 'M12 5v14M5 12h14',
		chevron: 'm8 10 4 4 4-4',
		more: 'M5 12h.01M12 12h.01M19 12h.01',
		trash: 'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7',
		settings:
			'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8ZM9 3l-.5 2-2 1L4.5 5l-2 3.5L4 10v4l-1.5 1.5 2 3.5 2-1 2 1 .5 2h6l.5-2 2-1 2 1 2-3.5L20 14v-4l1.5-1.5-2-3.5-2 1-2-1-.5-2Z',
		switch: 'M4 7h16m-4-4 4 4-4 4M20 17H4m4-4-4 4 4 4',
		tasks:
			'M9 3h6v4H9zM9 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-3M8 14l3 3 5-6',
		close: 'm6 6 12 12M6 18 18 6'
	};
</script>

<svg
	aria-hidden="true"
	width="18"
	height="18"
	viewBox="0 0 24 24"
	fill="none"
	stroke="currentColor"
	stroke-width={name === 'more' ? 3 : 1.6}
	stroke-linecap="round"
	stroke-linejoin="round"><path d={paths[name]} /></svg
>
