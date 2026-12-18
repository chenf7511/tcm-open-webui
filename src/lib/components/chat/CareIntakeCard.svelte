<script lang="ts">
	import { createEventDispatcher, onMount } from 'svelte';
	import { user } from '$lib/stores';
	import CareResidenceField from './CareResidenceField.svelte';
	import {
		readCare,
		saveIntake,
		type CareSnapshot,
		type IntakeField,
		type IntakeAnswer
	} from '$lib/apis/customerCare';

	export let residentId: string;
	export let data: CareSnapshot;
	const dispatch = createEventDispatcher<{
		saved: { completed: boolean; deferred: boolean; changedCount: number };
	}>();
	let answers: Record<string, IntakeAnswer> = {};
	let original: Record<string, IntakeAnswer> = {};
	let revision = 1;
	let groupIndex = 0;
	let expanded = false;
	let chiefCount = 1;
	let busy = false;
	let error = '';
	let conflict = false;
	let ready = false;
	let draftKey = '';
	$: groups = data.catalogue.groups.filter((group) => !group.followup_only || !!data.active_plan);
	$: group = groups[groupIndex] ?? groups[0];
	$: sections = group.sections?.filter(
		(section) =>
			(!section.followup_only ||
				!!data.active_plan ||
				section.fields.some((field) => !!answers[field.key])) &&
			(!section.female_only ||
				answer('profile.sex', answers).value === 'female' ||
				section.fields.some((field) => !!answers[field.key]))
	) ?? [{ id: group.id, title: '', fields: group.fields }];
	$: retainedFields = (data.catalogue.additional_fields ?? []).filter(
		(field) =>
			!!answers[field.key] &&
			(!!answers[field.key].value || answers[field.key].state !== 'reported')
	);
	$: completedCount = Object.values(answers).filter(
		(answer) => answer.value?.trim() || answer.state !== 'reported'
	).length;
	const normalized = (answer?: IntakeAnswer) =>
		JSON.stringify({
			value: answer?.value ?? '',
			state: answer?.state ?? 'reported',
			reason: answer?.reason ?? '',
			selected_options: answer?.selected_options ?? null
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
				const hasEdits = Object.keys(draft.answers ?? {}).some(
					(key) => normalized(draft.answers[key]) !== normalized(draft.original?.[key])
				);
				if (Date.now() - draft.saved_at < 86400000 && hasEdits) {
					answers = draft.answers;
					original = draft.original;
					revision = draft.revision;
					groupIndex = Math.max(
						0,
						groups.findIndex(
							(item) =>
								item.id ===
								(['basics', 'chief-safety', 'clinical'].includes(draft.group_id)
									? draft.group_id
									: 'clinical')
						)
					);
					if (revision !== data.revision) {
						conflict = true;
						error = '团队资料已有更新，已保留当前输入，请读取最新资料后核对。';
					}
				} else {
					sessionStorage.removeItem(draftKey);
				}
			}
		} catch {
			/* Saved server data remains available when local storage is unavailable. */
		}
		ready = true;
		chiefCount = answers['chief_complaint.3'] ? 3 : answers['chief_complaint.2'] ? 2 : 1;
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
			if (
				!Object.keys(answers).some((key) => normalized(answers[key]) !== normalized(original[key]))
			) {
				sessionStorage.removeItem(draftKey);
				return;
			}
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

	function pickerDate(value: string) {
		if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return '';
		const date = new Date(value + 'T00:00:00Z');
		return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value ? value : '';
	}

	function change(key: string, values: Partial<IntakeAnswer>) {
		answers = { ...answers, [key]: { ...answer(key), ...values } };
		retainDraft();
	}

	function displayAnswer(field: IntakeField, source = answers): IntakeAnswer {
		const keys = field.merged_source_keys ?? [field.key];
		const values = keys
			.map((key) => answer(key, source))
			.filter((item) => item.state === 'reported' && item.value?.trim());
		return values.length
			? {
					...answer(field.key, source),
					state: 'reported',
					value: [...new Set(values.map((item) => item.value))].join('\n')
				}
			: answer(field.key, source);
	}

	function changeField(field: IntakeField, values: Partial<IntakeAnswer>) {
		if (
			field.key === 'profile.calendar_type' &&
			values.value !== undefined &&
			values.value !== answer(field.key, answers).value
		) {
			change('profile.is_leap_lunar_month', { value: '', state: 'reported', reason: '' });
		}
		// Consolidation is an explicit edit, never an automatic rewrite on load/save.
		for (const key of (field.merged_source_keys ?? []).slice(1))
			change(key, { value: '', state: 'reported', reason: '' });
		change(field.key, { ...displayAnswer(field), ...values });
	}

	function visible(
		field: IntakeField,
		source: Record<string, IntakeAnswer>,
		limit: number,
		showOptional: boolean
	) {
		if (field.key === 'profile.is_leap_lunar_month')
			return answer('profile.calendar_type', source).value === 'lunar';
		if (field.key.startsWith('chief_complaint.')) return Number(field.key.split('.')[1]) <= limit;
		return showOptional || !field.optional || !!source[field.key];
	}

	function chooseScreening(field: IntakeField, id: string | null) {
		const previous = answer(field.key, answers).selected_options ?? [];
		const ids =
			id === null
				? []
				: previous.includes(id)
					? previous.filter((value) => value !== id)
					: [...previous, id];
		const labels =
			field.screening_options
				?.filter((option) => ids.includes(option.id))
				.map((option) => option.label) ?? [];
		changeField(field, {
			state: 'reported',
			selected_options: ids,
			value: ids.length ? `已勾选：${labels.join('、')}` : id === null ? '以上情况均无' : '',
			reason: ''
		});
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
						reason: value.reason ?? '',
						...(value.selected_options !== undefined
							? { selected_options: value.state === 'reported' ? value.selected_options : null }
							: {})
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
			const pendingChanges = changes();
			const changedCount = Object.keys(pendingChanges).length;
			const result = await saveIntake(residentId, revision, pendingChanges, {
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
			dispatch('saved', { completed, deferred, changedCount });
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
		{#if group.id === 'basics'}<p class="identity-summary">
				客户姓名：{data.client?.name}　客户编号：{data.client?.number}
			</p>{/if}
		{#each sections as section (section.id)}
			{#if section.title}<div class="section-heading">
					<h5>{section.title}</h5>
					<p>{section.description?.replaceAll('患者', '客户')}</p>
				</div>{/if}
			<div class="fields">
				{#each section.fields.filter( (field) => visible(field, answers, chiefCount, expanded) ) as field (field.key)}
					<div
						class:wide={!field.key.startsWith('profile.') ||
							['profile.current_residence', 'profile.birthplace', 'profile.residence_history'].includes(
								field.key
							)}
						class="field"
						data-key={field.key}
					>
						<div class="field-heading">
							<label for={'intake-' + residentId + '-' + field.key}>{field.label}</label>
							<select
								aria-label={field.label + '记录状态'}
								value={displayAnswer(field, answers).state}
								on:change={(event) =>
									changeField(field, { state: event.currentTarget.value as IntakeAnswer['state'] })}
							>
								<option value="reported">记录情况</option><option value="unknown">不清楚</option
								><option value="deferred">稍后补充</option><option value="not_applicable"
									>不适用</option
								><option value="unavailable">暂时无法取得</option><option value="declined"
									>暂不提供</option
								>
							</select>
						</div>
						{#if displayAnswer(field, answers).state !== 'reported'}
							<input
								id={'intake-' + residentId + '-' + field.key}
								aria-label={field.label + '补充说明'}
								value={displayAnswer(field, answers).reason ?? ''}
								maxlength="1000"
								placeholder="可补充说明"
								on:input={(event) => changeField(field, { reason: event.currentTarget.value })}
							/>
						{:else if field.screening_options?.length}
							<p class="screening-intro">
								请勾选目前正在出现的情况，可多选；均未出现时再选择“以上情况均无”。不清楚时保留待核实。
							</p>
							{#if displayAnswer(field, answers).value && displayAnswer(field, answers).selected_options === undefined}<p
									class="legacy-risk"
								>
									此前记录：{displayAnswer(field, answers)
										.value}。更改选项后保存将更新本项，原文保留在变更记录中。
								</p>{/if}
							<div class="screening-options">
								{#each field.screening_options as option}<label
										><input
											type="checkbox"
											data-risk-id={option.id}
											checked={displayAnswer(field, answers).selected_options?.includes(
												option.id
											) ?? false}
											on:change={() => chooseScreening(field, option.id)}
										/>{option.label}</label
									>{/each}
							</div>
							<button
								type="button"
								class="screening-none"
								aria-pressed={displayAnswer(field, answers).value === '以上情况均无'}
								on:click={() => chooseScreening(field, null)}>以上情况均无</button
							>
							{#if displayAnswer(field, answers).selected_options?.length}<p
									class="risk-notice"
									role="alert"
								>
									已记录需优先留意的情况，请先由医护人员核实与处理，再考虑康养方案。此记录不代表已经完成安全评估。
								</p>{/if}
							<input
								aria-label="重点情况补充说明"
								maxlength="1000"
								placeholder="发生时间、当前状态及已采取的处理（选填）"
								value={displayAnswer(field, answers).reason ?? ''}
								on:input={(event) => changeField(field, { reason: event.currentTarget.value })}
							/>
						{:else if field.options?.length}
							<select
								id={'intake-' + residentId + '-' + field.key}
								value={displayAnswer(field, answers).value}
								on:change={(event) => changeField(field, { value: event.currentTarget.value })}
							>
								<option value="">请选择</option>{#each field.options as option}<option
										value={option.value}>{option.label}</option
									>{/each}
							</select>
						{:else if field.key === 'profile.current_residence'}
							<CareResidenceField
								id={'intake-' + residentId + '-' + field.key}
								value={displayAnswer(field, answers).value}
								on:change={(event) => changeField(field, { value: event.detail })}
							/>
						{:else if field.key === 'profile.birth_date'}
							<div class="birth-date-control">
								<input
									id={'intake-' + residentId + '-' + field.key}
									value={displayAnswer(field, answers).value}
									type="text"
									maxlength="3000"
									placeholder="YYYY-MM-DD，例如 1980-06-15"
									on:input={(event) => changeField(field, { value: event.currentTarget.value })}
								/>
								<input
									type="date"
									class="calendar-picker"
									aria-label="出生日期日历"
									title="打开日历选择出生日期"
									value={pickerDate(displayAnswer(field, answers).value)}
									on:click={(event) => {
										try {
											event.currentTarget.showPicker?.();
										} catch {
											/* Native icon remains available. */
										}
									}}
									on:input={(event) => changeField(field, { value: event.currentTarget.value })}
								/>
							</div>
						{:else if field.key.startsWith('profile.')}
							<input
								id={'intake-' + residentId + '-' + field.key}
								value={displayAnswer(field, answers).value}
								type="text"
								maxlength="3000"
								placeholder="记录已知情况"
								on:input={(event) => changeField(field, { value: event.currentTarget.value })}
							/>
						{:else}
							<textarea
								id={'intake-' + residentId + '-' + field.key}
								rows={field.key.startsWith('chief_complaint.') ? 3 : 2}
								value={displayAnswer(field, answers).value}
								maxlength="3000"
								placeholder={field.key.startsWith('chief_complaint.')
									? '主要情况、具体表现和持续时间；没有不适可记录本次健康关注'
									: '记录已知情况'}
								on:input={(event) => changeField(field, { value: event.currentTarget.value })}
							></textarea>
						{/if}
						{#if field.guidance}<details class="help">
								<summary>填写提示</summary>
								<p>{field.guidance}</p>
							</details>{/if}
						{#if displayAnswer(field, answers).recorded_by}<small
								>{displayAnswer(field, answers).recorded_by} · {new Date(
									(displayAnswer(field, answers).recorded_at ?? 0) * 1000
								).toLocaleString('zh-CN')}</small
							>{/if}
					</div>
				{/each}
			</div>
		{/each}
		{#if group.id === 'chief-safety' && chiefCount < 3}<button
				type="button"
				class="optional add-chief"
				on:click={() => (chiefCount += 1)}>增加一项主诉</button
			>{/if}
		{#if group.id === 'clinical' && retainedFields.length}<details class="retained-fields">
				<summary>此前已补充的其他资料（{retainedFields.length} 项）</summary>
				<p>原记录继续保留，不会自动合并或改写。</p>
				<dl>
					{#each retainedFields as field}<dt>{field.label.replaceAll('患者', '客户')}</dt>
						<dd>{answers[field.key].value || answers[field.key].reason || '待补充'}</dd>{/each}
				</dl>
			</details>{/if}
		{#if group.id === 'basics' && group.fields.some((field) => field.optional)}<button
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
		box-sizing: border-box;
		width: calc(100% - 1rem);
		max-width: 57rem;
		margin: 0.75rem auto;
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
	.identity-summary {
		margin-bottom: 1rem;
		font-size: 0.85rem;
		color: #52675b;
	}
	.section-heading {
		margin: 1.4rem 0 0.8rem;
		padding-top: 1rem;
		border-top: 1px solid #e1e9e4;
	}
	.section-heading h5 {
		font-weight: 650;
	}
	.section-heading p,
	.screening-intro {
		color: #61766a;
		font-size: 0.8rem;
		margin: 0.35rem 0 0.75rem;
	}
	.screening-options {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 0.65rem;
		margin: 0.8rem 0;
	}
	.screening-options label {
		display: flex;
		align-items: flex-start;
		gap: 0.5rem;
		font-size: 0.82rem;
	}
	.screening-options input {
		appearance: auto;
		width: 1rem;
		height: 1rem;
		margin-top: 0.15rem;
		padding: 0;
		flex: 0 0 auto;
		accent-color: #245e4b;
	}
	.screening-none {
		margin-bottom: 0.8rem;
	}
	.screening-none[aria-pressed='true'] {
		background: #e9f1ec;
		border-color: #87ad9a;
	}
	.risk-notice,
	.legacy-risk {
		padding: 0.7rem;
		margin: 0.6rem 0;
		background: #fff4e7;
		font-size: 0.82rem;
		color: #835820;
	}
	.retained-fields {
		margin-top: 1.5rem;
		font-size: 0.85rem;
	}
	.retained-fields dt {
		font-weight: 600;
		margin-top: 0.8rem;
	}
	.retained-fields dd {
		white-space: pre-wrap;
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
	.birth-date-control {
		display: flex;
		gap: 0.35rem;
	}
	.birth-date-control > input:first-child {
		flex: 1;
		min-width: 0;
	}
	.birth-date-control .calendar-picker {
		flex: 0 0 2.75rem;
		width: 2.75rem;
		cursor: pointer;
	}
	.calendar-picker::-webkit-datetime-edit {
		display: none;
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
		align-items: center;
		min-height: 1.9rem;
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
		nav {
			display: grid;
			grid-template-columns: repeat(3, minmax(0, 1fr));
			overflow: visible;
		}
		nav button {
			min-width: 0;
			white-space: normal;
			padding: 0.45rem 0.3rem;
			font-size: 0.75rem;
		}
		.screening-options {
			grid-template-columns: 1fr;
		}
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
