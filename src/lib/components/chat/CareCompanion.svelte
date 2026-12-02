<script lang="ts">
	import { onDestroy, onMount } from 'svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import Markdown from '$lib/components/chat/Messages/Markdown.svelte';
	import {
		readCare,
		saveIntake,
		prepareCareDocument,
		adoptCarePlan,
		updateCareTask,
		recordCareNote,
		dismissFollowupCandidate,
		type CareSnapshot,
		type CareDocument,
		type CareTask,
		type IntakeAnswer,
		type FollowupCandidate
	} from '$lib/apis/customerCare';

	export let residentId: string;
	export let conversationId: string | null = null;
	export let responseDone = true;
	let mounted = false;
	let seenConversation: string | null = null;
	let data: CareSnapshot | null = null;
	let error = '';
	let notice = '';
	let busy = false;
	let loading = true;
	let destroyed = false;
	let timer: ReturnType<typeof setTimeout>;
	let mode: 'intake' | 'plan' | 'followup' | 'record' | null = null;
	let groupIndex = 0;
	let answers: Record<string, IntakeAnswer> = {};
	let originalAnswers: Record<string, IntakeAnswer> = {};
	let intakeRevision = 1;
	let selectedDocument: CareDocument | null = null;
	let selectedTask: CareTask | null = null;
	let sourceCandidate: FollowupCandidate | null = null;
	let selectedRecord: CareDocument | null = null;
	let editedRecord = '';
	let recordReviewed = false;
	let editedPlan = '';
	let reviewed = false;
	let followupAt = '';
	let followupQuestion = '';
	let response = '';
	let nextAt = '';
	const formatDate = (seconds: number) => new Date(seconds * 1000).toLocaleString('zh-CN');
	const message = (value: unknown) =>
		value instanceof Error ? value.message : '操作未完成，请重试';

	$: pending = (data?.tasks ?? [])
		.filter((task) => task.status === 'pending')
		.sort((a, b) => a.due_at - b.due_at);
	$: due = pending.find((task) => task.due_at <= (data?.server_time ?? 0));
	$: dueCandidate = data?.followup_candidates?.find((candidate) => candidate.task_id === due?.id);
	$: guidance = data?.documents.find(
		(document) => document.kind === 'guidance' && document.id === data?.current_guidance_id
	);
	$: latestPlan = data?.documents.find((document) => document.kind === 'wellness');
	$: latestRecord = data?.documents.find((document) => document.kind === 'intake');
	$: selectedRecord = selectedRecord
		? (data?.documents.find((document) => document.id === selectedRecord?.id) ?? selectedRecord)
		: null;
	$: if (mounted && conversationId && responseDone && conversationId !== seenConversation) {
		seenConversation = conversationId;
		void refresh();
	}
	$: selectedDocument = selectedDocument
		? (data?.documents.find((document) => document.id === selectedDocument?.id) ?? selectedDocument)
		: null;

	onMount(() => {
		mounted = true;
		void initialise();
		const focus = () => void refresh();
		window.addEventListener('focus', focus);
		return () => window.removeEventListener('focus', focus);
	});
	onDestroy(() => {
		destroyed = true;
		clearTimeout(timer);
	});

	async function refresh() {
		clearTimeout(timer);
		try {
			const current = await readCare(residentId);
			if (destroyed) return;
			data = current;
		} catch (value) {
			if (!destroyed) error = message(value);
		} finally {
			loading = false;
			if (!destroyed) {
				const generating = data?.documents.some((document) => document.status === 'generating');
				timer = setTimeout(() => void refresh(), generating ? 2000 : 20000);
			}
		}
	}

	async function initialise() {
		await refresh();
		if (!destroyed && data?.has_context) {
			try {
				await prepareCareDocument(residentId, 'guidance');
				if (!destroyed) await refresh();
			} catch (value) {
				if (!destroyed) error = message(value);
			}
		}
	}

	async function openRecord(retry = false) {
		if (busy) return;
		busy = true;
		error = '';
		recordReviewed = false;
		editedRecord = '';
		mode = 'record';
		try {
			selectedRecord =
				data?.has_unrecorded_conversation || retry
					? await prepareCareDocument(residentId, 'intake', retry)
					: (latestRecord ?? null);
			await refresh();
		} catch (value) {
			error = message(value);
		} finally {
			busy = false;
		}
	}

	async function saveRecord() {
		if (!selectedRecord || !recordReviewed || busy) return;
		busy = true;
		error = '';
		try {
			await recordCareNote(residentId, selectedRecord.id, editedRecord || selectedRecord.body);
			await refresh();
			mode = null;
			notice = '本次记录已保存，后续咨询会沿用。可以继续补充，或更新分析与方案。';
			await prepareCareDocument(residentId, 'guidance');
			await refresh();
		} catch (value) {
			error = message(value);
		} finally {
			busy = false;
		}
	}

	function openIntake() {
		if (!data) return;
		answers = structuredClone(data.intake);
		originalAnswers = structuredClone(data.intake);
		intakeRevision = data.revision;
		groupIndex = 0;
		error = '';
		mode = 'intake';
	}

	function answerFor(key: string) {
		return answers[key] ?? { value: '', state: 'reported' as const };
	}

	async function saveGroup(continueNext = false) {
		if (!data || busy) return;
		busy = true;
		error = '';
		try {
			const changedAnswers = Object.fromEntries(
				Object.entries(answers)
					.filter(
						([key, answer]) =>
							answer.value !== originalAnswers[key]?.value ||
							answer.state !== originalAnswers[key]?.state
					)
					.map(([key, answer]) => [key, { value: answer.value, state: answer.state }])
			);
			if (Object.keys(changedAnswers).length)
				await saveIntake(residentId, intakeRevision, changedAnswers);
			await refresh();
			if (data) {
				intakeRevision = data.revision;
				originalAnswers = structuredClone(data.intake);
			}
			if (continueNext && groupIndex < data.catalogue.groups.length - 1) groupIndex++;
			else {
				mode = null;
				notice = '本组信息已保存，可以随时继续补充。';
				await prepareCareDocument(residentId, 'guidance');
				await refresh();
			}
		} catch (value) {
			error = message(value);
		} finally {
			busy = false;
		}
	}

	function openPlan(document: CareDocument | undefined | null) {
		selectedDocument = document ?? null;
		editedPlan = document?.adopted_body ?? document?.body ?? '';
		reviewed = false;
		followupAt = '';
		followupQuestion = '';
		error = '';
		mode = 'plan';
	}

	async function generatePlan(retry = false) {
		if (busy) return;
		busy = true;
		error = '';
		try {
			selectedDocument = await prepareCareDocument(residentId, 'wellness', retry);
			editedPlan = '';
			await refresh();
		} catch (value) {
			error = message(value);
		} finally {
			busy = false;
		}
	}

	async function adopt() {
		if (!selectedDocument || !reviewed || busy) return;
		busy = true;
		error = '';
		try {
			await adoptCarePlan(
				residentId,
				selectedDocument.id,
				editedPlan || selectedDocument.body,
				new Date(followupAt).toISOString(),
				followupQuestion
			);
			await refresh();
			mode = null;
			notice = '方案和跟进安排已保存。到期会在会话中提醒团队。';
			await prepareCareDocument(residentId, 'guidance');
			await refresh();
		} catch (value) {
			error = message(value);
		} finally {
			busy = false;
		}
	}

	function openFollowup(task: CareTask) {
		selectedTask = task;
		sourceCandidate =
			data?.followup_candidates?.find((candidate) => candidate.task_id === task.id) ?? null;
		response = sourceCandidate?.body ?? '';
		nextAt = '';
		error = '';
		mode = 'followup';
	}

	async function act(action: 'respond' | 'snooze' | 'cancel') {
		if (!selectedTask || busy) return;
		busy = true;
		error = '';
		try {
			await updateCareTask(
				residentId,
				selectedTask,
				action,
				response,
				nextAt ? new Date(nextAt).toISOString() : undefined,
				action === 'respond' ? sourceCandidate?.id : undefined
			);
			await refresh();
			mode = null;
			notice =
				action === 'respond'
					? '已记录这次反馈，可以根据本次变化更新分析与方案。'
					: '跟进安排已更新。';
			if (action === 'respond') {
				await prepareCareDocument(residentId, 'guidance');
				await refresh();
			}
		} catch (value) {
			error = message(value);
		} finally {
			busy = false;
		}
	}

	async function dismissReply() {
		if (!sourceCandidate || busy) return;
		busy = true;
		error = '';
		try {
			await dismissFollowupCandidate(residentId, sourceCandidate.id);
			await refresh();
			mode = null;
			notice = '这段回复继续保存在会话中。';
		} catch (value) {
			error = message(value);
		} finally {
			busy = false;
		}
	}
</script>

<div class="companion">
	<div class="companion-heading">
		<strong>康养管家</strong>
		<div class="actions">
			{#if data?.has_unrecorded_conversation || latestRecord}
				<button type="button" disabled={busy} on:click={() => openRecord()}
					>{data?.has_unrecorded_conversation ? '整理本次记录' : '查看会话记录'}</button
				>
			{/if}
			<button type="button" disabled={!data} on:click={openIntake}>补充档案</button>
			<button
				type="button"
				disabled={!data}
				on:click={() => openPlan(data?.active_plan ?? latestPlan)}>分析与方案</button
			>
		</div>
	</div>
	{#if loading}
		<p role="status">正在了解这份档案…</p>
	{:else if due}
		<div class="actions">
			<span class="muted">约定跟进 {formatDate(due.due_at)}</span>
			<button class="emphasis" type="button" on:click={() => openFollowup(due)}
				>{dueCandidate ? '核对聊天回复' : '记录执行反馈'}</button
			>
		</div>
	{:else if !data?.has_context}
		<p>直接回复下面的问题，或上传已有档案。也可以用「补充档案」分次记录已知情况。</p>
	{:else}
		<p class="guide-text">
			{guidance?.status === 'ready'
				? guidance.body
				: '可以继续记录近况，或补充档案信息。我会结合已有记录和采用的方案持续跟进。'}
		</p>
		{#if pending[0]}
			<button class="task-link" type="button" on:click={() => openFollowup(pending[0])}
				>下次跟进 {formatDate(pending[0].due_at)}</button
			>
		{/if}
	{/if}
	{#if data?.needs_plan_review}
		<p class="muted">采用方案后有了新资料，可结合本次变化更新分析与方案。</p>
	{/if}
	{#if notice}<p class="muted" role="status">{notice}</p>{/if}
	{#if error && !mode}<p class="error" role="alert">{error}</p>{/if}
</div>

<Modal
	show={mode !== null}
	on:close={() => (mode = null)}
	onRequestClose={() => (mode = null)}
	size="lg"
	ariaLabel="康养管家"
>
	<div class="care-sheet">
		<header>
			<h2>
				{mode === 'intake'
					? '了解客户情况'
					: mode === 'record'
						? '本次会话记录'
						: mode === 'followup'
							? '康养跟进'
							: '健康分析与康养方案'}
			</h2>
			<button type="button" aria-label="关闭管家面板" on:click={() => (mode = null)}>×</button>
		</header>
		{#if mode === 'intake' && data}
			<nav aria-label="采集分组">
				{#each data.catalogue.groups as group, index}
					<button
						type="button"
						class:chosen={index === groupIndex}
						on:click={() => (groupIndex = index)}>{group.title}</button
					>
				{/each}
			</nav>
			<p class="muted">按已知情况记录，已有档案可以继续从对话框上传。</p>
			<form on:submit|preventDefault={() => saveGroup(false)}>
				{#each data.catalogue.groups[groupIndex].fields as field (field.key)}
					<div class="question">
						<label for={'care-answer-' + field.key}>{field.label}</label>
						<select
							aria-label={field.label + '记录状态'}
							value={answerFor(field.key).state}
							on:change={(event) => {
								answers = {
									...answers,
									[field.key]: {
										...answerFor(field.key),
										state: event.currentTarget.value as IntakeAnswer['state']
									}
								};
							}}
						>
							<option value="reported">记录情况</option>
							<option value="unknown">不清楚</option>
							<option value="deferred">稍后补充</option>
						</select>
						<textarea
							id={'care-answer-' + field.key}
							rows="2"
							maxlength="3000"
							value={answerFor(field.key).value}
							on:input={(event) => {
								answers = {
									...answers,
									[field.key]: { ...answerFor(field.key), value: event.currentTarget.value }
								};
							}}
						></textarea>
						{#if answerFor(field.key).recorded_by}<small
								>{answerFor(field.key).recorded_by} · {formatDate(
									answerFor(field.key).recorded_at ?? 0
								)}</small
							>{/if}
					</div>
				{/each}
				<div class="form-actions">
					<button type="submit" disabled={busy}>保存，稍后继续</button>
					{#if groupIndex < data.catalogue.groups.length - 1}
						<button type="button" class="primary" disabled={busy} on:click={() => saveGroup(true)}
							>保存并继续</button
						>
					{:else}
						<button type="submit" class="primary" disabled={busy}>保存本组</button>
					{/if}
				</div>
				{#if error}<button
						type="button"
						on:click={async () => {
							await refresh();
							if (data) intakeRevision = data.revision;
							error = '已读取最新版本，请核对输入后再保存。';
						}}>读取最新版本</button
					>{/if}
			</form>
		{:else if mode === 'record'}
			{#if selectedRecord?.status === 'generating'}
				<p role="status">正在整理本次对话，完成后请核对来源和内容。可以关闭面板继续咨询。</p>
			{:else if selectedRecord?.status === 'failed'}
				<p role="status">本次整理未完整完成，可以重试。</p>
				{#if selectedRecord.body}<details>
						<summary>查看本次保留的正文</summary>
						<div class="document prose dark:prose-invert max-w-none">
							<Markdown
								content={selectedRecord.body}
								allowHtml={false}
								allowRemoteContent={false}
								editCodeBlock={false}
							/>
						</div>
					</details>{/if}
				<button type="button" disabled={busy} on:click={() => openRecord(true)}>重试整理</button>
			{:else if selectedRecord}
				<p class="muted">
					{selectedRecord.adopted_at ? '已核对保存的报告记录' : '待核对草稿'}，后续资料可继续补充。
				</p>
				<div class="document prose dark:prose-invert max-w-none">
					<Markdown
						content={selectedRecord.adopted_body ?? selectedRecord.body}
						allowHtml={false}
						allowRemoteContent={false}
						editCodeBlock={false}
					/>
				</div>
				<details>
					<summary>查看引用的对话和档案</summary>
					{#each selectedRecord.source_replies ?? [] as original (original.id)}
						<article class="source-reply">
							<small>{original.author || '团队成员'} · {formatDate(original.timestamp)}</small>
							<p>{original.content}</p>
						</article>
					{/each}
					{#each selectedRecord.source_files ?? [] as file (file.id)}<p>{file.name}</p>{/each}
				</details>
				{#if selectedRecord.adopted_at}
					<p class="muted">
						{selectedRecord.adopted_by} · {formatDate(selectedRecord.adopted_at)} 核对保存
					</p>
				{:else}
					<form on:submit|preventDefault={saveRecord}>
						<details>
							<summary>修订记录正文</summary>
							<label
								>核对并修订记录<textarea
									rows="8"
									maxlength="20000"
									value={editedRecord || selectedRecord.body}
									on:input={(event) => (editedRecord = event.currentTarget.value)}
								></textarea></label
							>
						</details>
						<label class="checkbox"
							><input
								type="checkbox"
								bind:checked={recordReviewed}
							/>已核对报告来源、未知项及内容</label
						>
						<div class="form-actions">
							<button type="button" disabled={busy} on:click={() => openRecord()}
								>根据最新资料整理</button
							>
							<button type="submit" class="primary" disabled={busy || !recordReviewed}
								>确认保存记录</button
							>
						</div>
					</form>
				{/if}
			{:else}<p>直接对话后可以在这里整理本次记录。</p>{/if}
		{:else if mode === 'plan'}
			<div class="actions">
				<button
					type="button"
					class="primary"
					disabled={busy || latestPlan?.status === 'generating'}
					on:click={() => generatePlan()}>根据最新档案生成</button
				>
				{#if data?.active_plan}<button type="button" on:click={() => openPlan(data?.active_plan)}
						>查看采用的方案</button
					>{/if}
				{#each (data?.documents ?? [])
					.filter((document) => document.kind === 'wellness')
					.slice(0, 5) as document}
					<button type="button" on:click={() => openPlan(document)}
						>{formatDate(document.created_at)}{document.adopted_at ? ' · 已采用' : ''}</button
					>
				{/each}
			</div>
			{#if selectedDocument?.status === 'generating'}
				<p role="status">正在结合档案、历史对话和方法论整理，完成后会保存在这里。</p>
			{:else if selectedDocument?.status === 'failed'}
				<p role="status">本次整理未完整完成，可以重试。</p>
				{#if selectedDocument.body}<details>
						<summary>查看本次保留的正文</summary>
						<div class="document prose dark:prose-invert max-w-none">
							<Markdown
								content={selectedDocument.body}
								allowHtml={false}
								allowRemoteContent={false}
								editCodeBlock={false}
							/>
						</div>
					</details>{/if}
				<button type="button" on:click={() => generatePlan(true)}>重试本次整理</button>
			{:else if selectedDocument}
				<p class="muted">
					{selectedDocument.adopted_at ? '已采用方案' : '待复核草稿'} · {formatDate(
						selectedDocument.created_at
					)}
				</p>
				<div class="document prose dark:prose-invert max-w-none">
					<Markdown
						content={selectedDocument.adopted_body ?? selectedDocument.body}
						allowHtml={false}
						allowRemoteContent={false}
						editCodeBlock={false}
					/>
				</div>
				{#if selectedDocument.adopted_at}
					<p class="muted">
						{selectedDocument.adopted_by} · {formatDate(selectedDocument.adopted_at)} 记录采用
					</p>
				{:else}
					<form on:submit|preventDefault={adopt}>
						<details>
							<summary>采用前修订正文</summary>
							<textarea
								aria-label="修订方案正文"
								rows="12"
								maxlength="100000"
								value={editedPlan || selectedDocument.body}
								on:input={(event) => (editedPlan = event.currentTarget.value)}
							></textarea>
						</details>
						<label
							>下次跟进时间<input type="datetime-local" bind:value={followupAt} required /></label
						>
						<label
							>到时需要问什么<textarea
								rows="3"
								bind:value={followupQuestion}
								maxlength="1600"
								placeholder="例如记录实际执行情况、观察变化和遇到的困难。"
								required
							></textarea></label
						>
						<label class="check"
							><input
								type="checkbox"
								bind:checked={reviewed}
								required
							/>确认已由专业人员复核，并采用这版康养安排</label
						>
						<button type="submit" class="primary" disabled={busy || !reviewed}
							>采用并安排跟进</button
						>
					</form>
				{/if}
			{:else}<p>根据已记录的信息整理分析与康养建议，团队复核后可安排持续跟进。</p>{/if}
		{:else if mode === 'followup' && selectedTask}
			<p>{selectedTask.question}</p>
			<p class="muted">约定时间 {formatDate(selectedTask.due_at)}</p>
			{#if sourceCandidate}
				<p>已带入本次提醒之后的聊天回复，核对后可记录为执行反馈。</p>
				<details>
					<summary>查看引用的聊天原文</summary>
					{#each sourceCandidate.messages as original (original.id)}
						<article class="source-reply">
							<small>{original.author} · {formatDate(original.timestamp)}</small>
							<p>{original.content}</p>
						</article>
					{/each}
				</details>
			{/if}
			<form on:submit|preventDefault={() => act('respond')}>
				<label
					>实际执行和变化<textarea
						rows="5"
						bind:value={response}
						maxlength="10000"
						placeholder="记录做了什么、观察到什么变化，以及困难或不适。"
						required
					></textarea></label
				>
				<label>下次跟进时间（可选）<input type="datetime-local" bind:value={nextAt} /></label>
				<div class="form-actions">
					{#if sourceCandidate}<button type="button" disabled={busy} on:click={dismissReply}
							>暂不记录</button
						>{/if}
					<button type="button" disabled={busy || !nextAt} on:click={() => act('snooze')}
						>改期提醒</button
					>
					<button type="button" disabled={busy} on:click={() => act('cancel')}>结束此项跟进</button>
					<button type="submit" class="primary" disabled={busy}
						>{sourceCandidate ? '确认并记录反馈' : '保存反馈'}</button
					>
				</div>
			</form>
		{/if}
		{#if error}<p class="error" role="alert">{error}</p>{/if}
	</div>
</Modal>

<style>
	.companion {
		margin: 0.7rem auto;
		width: calc(100% - 2rem);
		max-width: 54rem;
		border: 1px solid #dce7df;
		border-radius: 1rem;
		padding: 0.8rem 1rem;
		background: #f6f9f6;
		color: #213c2f;
		font-size: 0.86rem;
		flex: none;
	}
	.companion-heading,
	header,
	.form-actions {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.6rem;
	}
	.companion strong {
		font-size: 0.88rem;
	}
	.companion p {
		margin: 0.5rem 0;
		line-height: 1.55;
	}
	.guide-text {
		max-height: 5rem;
		overflow-y: auto;
		white-space: pre-wrap;
	}
	.actions,
	nav {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.5rem;
	}
	button {
		border: 1px solid #c9d8ce;
		border-radius: 0.6rem;
		padding: 0.4rem 0.65rem;
		font-size: 0.8rem;
	}
	button:hover {
		background: #e4eee7;
	}
	button:disabled {
		opacity: 0.5;
		cursor: default;
	}
	.primary,
	.emphasis,
	.chosen {
		background: #235d49;
		color: white;
		border-color: #235d49;
	}
	.primary:hover,
	.emphasis:hover,
	.chosen:hover {
		background: #194735;
	}
	.muted,
	.question small {
		color: #63766a;
		font-size: 0.76rem;
	}
	.task-link {
		border: none;
		padding-left: 0;
		color: #235d49;
		text-decoration: underline;
	}
	.care-sheet {
		padding: 1.25rem;
		display: grid;
		gap: 1rem;
		max-height: 84dvh;
		overflow-y: auto;
	}
	.care-sheet h2 {
		font-size: 1.1rem;
		font-weight: 650;
	}
	.care-sheet form,
	.question {
		display: grid;
		gap: 0.6rem;
	}
	.care-sheet label {
		display: grid;
		gap: 0.4rem;
		font-size: 0.85rem;
	}
	.question {
		grid-template-columns: 1fr auto;
		align-items: center;
		margin-bottom: 0.65rem;
	}
	.question textarea,
	.question small {
		grid-column: 1 / -1;
	}
	textarea,
	input,
	select {
		padding: 0.55rem 0.65rem;
		border: 1px solid #b9c9bf;
		border-radius: 0.55rem;
		background: transparent;
		width: 100%;
	}
	textarea {
		resize: vertical;
		line-height: 1.55;
	}
	select {
		width: auto;
		font-size: 0.76rem;
	}
	.check {
		display: flex !important;
		align-items: flex-start;
	}
	.check input {
		width: auto;
		margin-top: 0.2rem;
	}
	.document {
		overflow-wrap: anywhere;
	}
	.document :global(h1) {
		font-size: 1.35rem;
		line-height: 1.4;
	}
	.document :global(h2) {
		font-size: 1.15rem;
		line-height: 1.45;
	}
	.source-reply {
		margin-top: 0.6rem;
		padding: 0.6rem;
		border-left: 2px solid #83a38e;
	}
	.source-reply p {
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	.error {
		color: #b23e31;
		font-size: 0.85rem;
	}
	:global(.dark) .companion {
		background: #1b2821;
		color: #d6eade;
		border-color: #3b5445;
	}
	:global(.dark) .muted,
	:global(.dark) .question small {
		color: #a4bbae;
	}
	@media (max-width: 600px) {
		.companion {
			width: calc(100% - 1rem);
			padding: 0.65rem;
			margin: 0.4rem auto;
		}
		.companion-heading {
			align-items: flex-start;
		}
		.guide-text {
			max-height: 4rem;
		}
		.care-sheet {
			padding: 1rem;
		}
		.form-actions {
			flex-wrap: wrap;
		}
	}
</style>
