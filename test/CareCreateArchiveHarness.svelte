<script lang="ts">
	import Card from '../src/lib/components/chat/CareCreateArchive.svelte';
	let name = '',
		number = '',
		candidates = [];
	let matchReason = '';
	const mode = new URLSearchParams(location.search).get('mode');
	function submit(event) {
		window.__submission = { name, number, confirmed: event.detail };
		if (!event.detail && mode) {
			matchReason = mode === 'number' ? 'number_conflict' : 'same_name';
			candidates = [
				{
					id: 'synthetic-a',
					name,
					number: 'QY-ABC123456789',
					identity_hint: '男 · 出生日期：1950-01-02（公历）',
					deleted_at: null
				},
				{
					id: 'synthetic-b',
					name,
					number: 'HOSP-123',
					identity_hint: '女 · 出生日期：1960-03-04（农历）',
					deleted_at: 1
				}
			];
		}
	}
</script>

<div class="dialog">
	<h1>新建档案</h1>
	<Card
		bind:name
		bind:number
		hospitalName="合成机构"
		{candidates}
		{matchReason}
		on:submit={submit}
		on:change={() => {
			candidates = [];
			matchReason = '';
		}}
		on:select={(event) => (window.__selected = event.detail.id)}
	/>
</div>

<style>
	.dialog {
		width: calc(100% - 2rem);
		max-width: 26rem;
		margin: 2rem auto;
		padding: 1.25rem;
		border: 1px solid #dce7df;
		border-radius: 1rem;
	}
	h1 {
		font-size: 1.15rem;
		margin: 0 0 1rem;
		font-weight: 600;
	}
</style>
