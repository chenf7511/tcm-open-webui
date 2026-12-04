<script lang="ts">
	import { createEventDispatcher } from 'svelte';
	import type { Resident } from '$lib/apis/hospital';
	export let name = '';
	export let number = '';
	export let hospitalName = '';
	export let busy = false;
	export let error = '';
	export let candidates: Resident[] = [];
	export let matchReason = '';
	export let nameInput: HTMLInputElement | undefined = undefined;
	const dispatch = createEventDispatcher<{ submit: boolean; change: void; select: Resident }>();
</script>

<form on:submit|preventDefault={() => dispatch('submit', false)}>
	<p class="hint">所属机构：<strong>{hospitalName}</strong></p>
	<label
		>姓名<input
			bind:this={nameInput}
			bind:value={name}
			on:input={() => dispatch('change')}
			required
			maxlength="80"
			disabled={busy}
			autocomplete="off"
		/></label
	>
	<label
		>已有机构编号（选填）<input
			bind:value={number}
			on:input={() => dispatch('change')}
			maxlength="40"
			disabled={busy}
			aria-describedby="archive-number-hint"
			placeholder="没有可留空"
			autocomplete="off"
		/></label
	>
	<p id="archive-number-hint" class="hint">
		留空时自动生成档案编号，无需自行编排。有机构已有编号时可填写，用于查重。
	</p>
	{#if candidates.length}
		<p class="warning" role="status">
			{matchReason === 'number_conflict'
				? '该编号已有其他姓名的档案。请先核对，或修改、清空编号后再建档。'
				: '找到同名档案，请核对已登记的身份信息。同名不代表同一个人。'}
		</p>
		<div class="candidates">
			{#each candidates as row (row.id)}
				<button
					class="candidate"
					type="button"
					disabled={busy}
					on:click={() => dispatch('select', row)}
				>
					<strong>{row.deleted_at != null ? '恢复' : '打开'} {row.name}</strong>
					<span>{row.identity_hint || '身份资料尚未补充，请打开档案核对'}</span>
					<small>编号：{row.number}{row.deleted_at != null ? ' · 回收站' : ''}</small>
				</button>
			{/each}
		</div>
	{/if}
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	<div class="actions">
		{#if candidates.length && matchReason !== 'number_conflict'}
			<button
				type="button"
				class="primary"
				disabled={busy}
				on:click={() => dispatch('submit', true)}>确认是另一人，另建档案</button
			>
		{:else if !candidates.length}
			<button type="submit" class="primary" disabled={busy}
				>{busy ? '正在查重…' : '查重并建档'}</button
			>
		{/if}
	</div>
</form>

<style>
	form {
		display: grid;
		gap: 0.8rem;
	}
	label {
		display: grid;
		gap: 0.4rem;
		font-size: 0.85rem;
	}
	input {
		min-width: 0;
		width: 100%;
		min-height: 2.75rem;
		padding: 0.55rem 0.7rem;
		border: 1px solid var(--care-line, #dce7df);
		border-radius: 0.6rem;
		background: var(--care-surface, white);
		color: inherit;
	}
	.hint {
		color: var(--care-muted, #5a6a61);
		font-size: 0.76rem;
		line-height: 1.6;
		margin: 0;
	}
	.warning,
	.error {
		font-size: 0.8rem;
		line-height: 1.6;
		margin: 0;
	}
	.warning {
		padding: 0.65rem 0.75rem;
		border-radius: 0.6rem;
		background: var(--care-soft, #e8f0ea);
	}
	.error {
		color: #a24035;
	}
	.candidates {
		display: grid;
		gap: 0.5rem;
		max-height: 36dvh;
		overflow-y: auto;
	}
	.candidate {
		display: grid;
		gap: 0.3rem;
		width: 100%;
		text-align: left;
		padding: 0.7rem;
		border: 1px solid var(--care-line, #dce7df);
		border-radius: 0.6rem;
		overflow-wrap: anywhere;
	}
	.candidate strong {
		font-size: 0.85rem;
		font-weight: 600;
	}
	.candidate span,
	.candidate small {
		font-size: 0.75rem;
		color: var(--care-muted, #5a6a61);
	}
	.candidate:hover:not(:disabled) {
		background: var(--care-soft, #e8f0ea);
	}
	.actions {
		display: flex;
		justify-content: flex-end;
	}
	.primary {
		min-height: 2.75rem;
		padding: 0.6rem 0.9rem;
		border-radius: 0.6rem;
		background: #235d49;
		color: white;
		font-size: 0.85rem;
		font-weight: 600;
	}
	button:disabled,
	input:disabled {
		opacity: 0.6;
	}
	button:focus-visible,
	input:focus-visible {
		outline: 2px solid var(--care-accent, #235d49);
		outline-offset: 2px;
	}
</style>
