<script lang="ts">
	import { createEventDispatcher, onMount } from 'svelte';
	import { user } from '$lib/stores';
	import {
		readCare,
		saveIntake,
		type CareSnapshot,
		type IntakeAnswer
	} from '$lib/apis/customerCare';

	export let residentId: string;
	export let data: CareSnapshot;
	const dispatch = createEventDispatcher<{
		saved: { completed: boolean; deferred: boolean };
	}>();
	let answers: Record<string, IntakeAnswer> = {};
	let original: Record<string, IntakeAnswer> = {};
	let revision = 1;
	let groupIndex = 0;
	let expanded = false;
	let busy = false;
	let error = '';
	let conflict = false;
	let ready = false;
	let draftKey = '';
	$: groups = data.catalogue.groups.filter((group) => !group.followup_only || !!data.active_plan);
	$: group = groups[groupIndex] ?? groups[0];
	$: completedCount = Object.values(answers).filter(
		(answer) => answer.value?.trim() || answer.state !== 'reported'
	).length;
	const normalized = (answer?: IntakeAnswer) =>
		JSON.stringify({
			value: answer?.value ?? '',
			state: answer?.state ?? 'reported',
			reason: answer?.reason ?? ''
		});
	$: dirty = Object.keys(answers).some(
		(key) => normalized(answers[key]) !== normalized(original[key])
	);

	onMount(() => {
		answers = structuredClone(data.intake);
		original = structuredClone(data.intake);
		revision = data.revision;
		groupIndex = Math.max(
			0,
			groups.findIndex((item) => item.id === data.collection?.group_id)
		);
		draftKey = $user?.id ? `care-intake:${$user.id}:${residentId}` : '';
		try {
			const saved = draftKey && sessionStorage.getItem(draftKey);
			if (saved) {
				const draft = JSON.parse(saved);
				if (Date.now() - draft.saved_at < 86400000) {
					answers = draft.answers;
					original = draft.original;
					revision = draft.revision;
					groupIndex = Math.max(
						0,
						groups.findIndex((item) => item.id === draft.group_id)
					);
					if (revision !== data.revision) {
						conflict = true;
						error = '团队资料已有更新，已保留当前输入，请读取最新资料后核对。';
					}
				}
			}
		} catch {
			/* Saved server data remains available when local storage is unavailable. */
		}
		ready = true;
		const guard = (event: BeforeUnloadEvent) => {
			if (dirty) {
				event.preventDefault();
				event.returnValue = '';
			}
		};
		window.addEventListener('beforeunload', guard);
		return () => window.removeEventListener('beforeunload', guard);
	});

	function retainDraft() {
		if (!ready || !draftKey) return;
		try {
			sessionStorage.setItem(
				draftKey,
				JSON.stringify({
					answers,
					original,
					revision,
					group_id: groups[groupIndex]?.id,
					saved_at: Date.now()
				})
			);
		} catch {
			/* Explicit server saving remains available. */
		}
	}

	function answer(key: string, source = answers): IntakeAnswer {
		return source[key] ?? { value: '', state: 'reported' };
	}

	function change(key: string, values: Partial<IntakeAnswer>) {
		answers = { ...answers, [key]: { ...answer(key), ...values } };
		retainDraft();
	}

	function choose(index: number) {
		groupIndex = index;
		expanded = false;
		retainDraft();
	}

	function changes() {
		return Object.fromEntries(
			Object.entries(answers)
				.filter(([key, value]) => normalized(value) !== normalized(original[key]))
				.map(([key, value]) => [
					key,
					{
						value: value.state === 'reported' ? value.value : '',
						state: value.state,
						reason: value.reason ?? ''
					}
				])
		);
	}

	async function save(next = false, completed = false, deferred = false) {
		if (busy) return;
		busy = true;
		error = '';
		try {
			const target = next ? Math.min(groupIndex + 1, groups.length - 1) : groupIndex;
			const result = await saveIntake(residentId, revision, changes(), {
				group_id: groups[target].id,
				...(completed ? { completed: true } : {})
			});
			answers = structuredClone(result.intake);
			original = structuredClone(result.intake);
			revision = result.revision;
			groupIndex = target;
			expanded = false;
			conflict = false;
			if (draftKey) {
				try {
					sessionStorage.removeItem(draftKey);
				} catch {}
			}
			dispatch('saved', { completed, deferred });
		} catch (value) {
			error = value instanceof Error ? value.message : '保存未完成，当前输入仍保留。';
			conflict = true;
			retainDraft();
		} finally {
			busy = false;
		}
	}

	async function reconcile() {
		if (busy) return;
		busy = true;
		try {
			const edits = changes();
			const current = await readCare(residentId);
			original = structuredClone(current.intake);
			answers = { ...structuredClone(current.intake), ...edits };
			revision = current.revision;
			error = '已读取最新资料并保留你的修改，请核对后再保存。';
			conflict = false;
			retainDraft();
		} catch (value) {
			error = value instanceof Error ? value.message : '读取未完成，请重试';
		} finally {
			busy = false;
		}
	}
</script>

<section class="intake-card" aria-label="首次信息收集">
	<header>
		<div>
			<h3>首次信息收集</h3>
			<p>{data.client?.name} · {data.client?.number}　已记录 {completedCount} 项</p>
		</div>
		<button type="button" disabled={busy || !ready} on:click={() => save(false, false, true)}
			>稍后填写</button
		>
	</header>
	<p class="intro">
		先记录已知资料，按组保存。不清楚或暂时无法提供的内容可明确标记，后续继续补充。
	</p>
	<nav aria-label="信息收集分组">
		{#each groups as item, index}<button
				type="button"
				class:chosen={index === groupIndex}
				aria-current={index === groupIndex ? 'step' : undefined}
				on:click={() => choose(index)}>{index + 1}. {item.title}</button
			>{/each}
	</nav>
	<form on:submit|preventDefault={() => save(true)}>
		<h4>{group.title}<small>{groupIndex + 1} / {groups.length}</small></h4>
		<div class="fields">
			{#each group.fields.filter((field) => expanded || !field.optional) as field (field.key)}
				<div class:wide={!field.key.startsWith('profile.')} class="field" data-key={field.key}>
					<div class="field-heading">
						<label for={'intake-' + residentId + '-' + field.key}>{field.label}</label>
						<select
							aria-label={field.label + '记录状态'}
							value={answer(field.key, answers).state}
							on:change={(event) =>
								change(field.key, { state: event.currentTarget.value as IntakeAnswer['state'] })}
						>
							<option value="reported">记录情况</option><option value="unknown">不清楚</option
							><option value="deferred">稍后补充</option><option value="not_applicable"
								>不适用</option
							><option value="unavailable">暂时无法取得</option><option value="declined"
								>暂不提供</option
							>
						</select>
					</div>
					{#if answer(field.key, answers).state !== 'reported'}
						<input
							id={'intake-' + residentId + '-' + field.key}
							aria-label={field.label + '补充说明'}
							value={answer(field.key, answers).reason ?? ''}
							maxlength="1000"
							placeholder="可补充说明"
							on:input={(event) => change(field.key, { reason: event.currentTarget.value })}
						/>
					{:else if field.options?.length}
						<select
							id={'intake-' + residentId + '-' + field.key}
							value={answer(field.key, answers).value}
							on:change={(event) => change(field.key, { value: event.currentTarget.value })}
						>
							<option value="">请选择</option>{#each field.options as option}<option
									value={option.value}>{option.label}</option
								>{/each}
						</select>
					{:else if field.key.startsWith('profile.')}
						<input
							id={'intake-' + residentId + '-' + field.key}
							value={answer(field.key, answers).value}
							maxlength="3000"
							placeholder={field.key === 'profile.birth_date' ? '例如 1980-06-15' : '记录已知情况'}
							on:input={(event) => change(field.key, { value: event.currentTarget.value })}
						/>
					{:else}
						<textarea
							id={'intake-' + residentId + '-' + field.key}
							rows={field.key.startsWith('chief_complaint.') ? 3 : 2}
							value={answer(field.key, answers).value}
							maxlength="3000"
							placeholder={field.key.startsWith('chief_complaint.')
								? '主要情况、具体表现和持续时间；没有不适可记录本次健康关注'
								: '记录已知情况'}
							on:input={(event) => change(field.key, { value: event.currentTarget.value })}
						></textarea>
					{/if}
					{#if field.guidance}<details class="help">
							<summary>填写提示</summary>
							<p>{field.guidance}</p>
						</details>{/if}
					{#if answer(field.key, answers).recorded_by}<small
							>{answer(field.key, answers).recorded_by} · {new Date(
								(answer(field.key, answers).recorded_at ?? 0) * 1000
							).toLocaleString('zh-CN')}</small
						>{/if}
				</div>
			{/each}
		</div>
		{#if group.fields.some((field) => field.optional)}<button
				class="optional"
				type="button"
				on:click={() => (expanded = !expanded)}
				>{expanded ? '收起补充项目' : '展开其他资料与适用项目'}</button
			>{/if}
		{#if error}<p role="alert" class="error">{error}</p>{/if}
		{#if conflict}<button type="button" disabled={busy} on:click={reconcile}
				>读取最新资料并核对</button
			>{/if}
		<footer>
			<button type="button" disabled={busy || !ready} on:click={() => save(false, false, true)}
				>保存，稍后继续</button
			>
			{#if groupIndex < groups.length - 1}<button
					class="primary"
					type="submit"
					disabled={busy || !ready}>保存并继续</button
				>
			{:else}<button
					class="primary"
					type="button"
					disabled={busy || !ready}
					on:click={() => save(false, true)}>完成本次采集</button
				>{/if}
		</footer>
	</form>
</section>

<style>
	.intake-card {
		width: calc(100% - 2rem);
		max-width: 56rem;
		margin: 1rem auto;
		padding: 1.2rem;
		border: 1px solid #d8e5de;
		border-radius: 1rem;
		background: #fff;
		color: #243a32;
	}
	header,
	.field-heading,
	footer,
	h4 {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.75rem;
	}
	h3 {
		font-size: 1.1rem;
		font-weight: 650;
	}
	header p,
	.intro,
	small,
	.help {
		color: #718179;
		font-size: 0.8rem;
	}
	header p {
		margin-top: 0.3rem;
	}
	.intro {
		margin: 0.8rem 0;
		line-height: 1.6;
	}
	button {
		border: 1px solid #cfddd5;
		border-radius: 0.65rem;
		padding: 0.5rem 0.75rem;
		font-size: 0.85rem;
		background: #fff;
	}
	button:disabled {
		opacity: 0.5;
	}
	nav {
		display: flex;
		gap: 0.4rem;
		overflow-x: auto;
		padding-bottom: 0.65rem;
	}
	nav button {
		flex: 0 0 auto;
		white-space: nowrap;
	}
	.chosen {
		color: #225c49;
		background: #e9f1ec;
		border-color: #87ad9a;
	}
	h4 {
		font-weight: 600;
		margin: 0.75rem 0 1rem;
	}
	h4 small {
		font-weight: 400;
	}
	.fields {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 1rem;
	}
	.wide {
		grid-column: 1 / -1;
	}
	.field {
		min-width: 0;
	}
	label {
		font-size: 0.9rem;
	}
	.field-heading {
		align-items: flex-start;
		margin-bottom: 0.4rem;
	}
	.field-heading select {
		width: auto;
		max-width: 9rem;
		padding: 0.25rem;
		font-size: 0.75rem;
	}
	input,
	textarea,
	select {
		width: 100%;
		min-width: 0;
		border: 1px solid #cbdad2;
		border-radius: 0.5rem;
		padding: 0.55rem 0.6rem;
		font: inherit;
		font-size: 0.85rem;
		background: #fff;
		color: inherit;
	}
	textarea {
		resize: vertical;
		line-height: 1.6;
	}
	.help {
		margin-top: 0.35rem;
	}
	.help p {
		white-space: pre-wrap;
		line-height: 1.6;
		margin-top: 0.4rem;
	}
	.optional {
		margin-top: 1rem;
	}
	footer {
		flex-wrap: wrap;
		justify-content: flex-end;
		margin-top: 1.25rem;
		padding-top: 1rem;
		border-top: 1px solid #e8eeea;
	}
	.primary {
		background: #245e4b;
		color: #fff;
		border-color: #245e4b;
	}
	.error {
		color: #a94135;
		margin-top: 0.75rem;
		font-size: 0.85rem;
	}
	@media (max-width: 600px) {
		.intake-card {
			width: calc(100% - 1rem);
			padding: 0.9rem;
		}
		.fields {
			grid-template-columns: 1fr;
		}
		header {
			align-items: flex-start;
		}
		header button {
			white-space: nowrap;
		}
		footer button {
			flex: 1;
		}
	}
	:global(.dark) .intake-card {
		background: #202925;
		color: #e4eee8;
		border-color: #45594e;
	}
	:global(.dark) .intake-card :is(input, textarea, select, button) {
		background: #293730;
		color: #e4eee8;
		border-color: #52685b;
	}
	:global(.dark) .intake-card .primary {
		background: #37775e;
	}
</style>
