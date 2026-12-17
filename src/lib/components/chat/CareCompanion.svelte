<script lang="ts">
	import { onDestroy, onMount } from 'svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import CareIntakeCard from './CareIntakeCard.svelte';
	import Markdown from '$lib/components/chat/Messages/Markdown.svelte';
	import CareWorkflowState from './CareWorkflowState.svelte';
	import { getChatContext } from './context';
	import {
		readCare,
		saveCareReply,
		adoptCarePlan,
		updateCareTask,
		recordCareNote,
		dismissFollowupCandidate,
		type CareSnapshot,
		type CareDocument,
		type CareTask,
		type FollowupCandidate
	} from '$lib/apis/customerCare';

	export let residentId: string;
	export let conversationId: string | null = null;
	export let responseDone = true;
	const chat = getChatContext();
	let mounted = false;
	let seenConversation: string | null = null;
	let data: CareSnapshot | null = null;
	let error = '';
	let refreshError = '';
	let refreshPromise: Promise<void> | null = null;
	let notice = '';
	let collapsedInitial = false;
	let busy = false;
	let loading = true;
	let destroyed = false;
	let timer: ReturnType<typeof setTimeout>;
	let mode: 'intake' | 'plan' | 'followup' | 'record' | null = null;
	let selectedDocument: CareDocument | null = null;
	let selectedTask: CareTask | null = null;
	let sourceCandidate: FollowupCandidate | null = null;
	let selectedRecord: CareDocument | null = null;
	let editedRecord = '';
	let recordReviewed = false;
	let editedPlan = '';
	let showOriginalPlan = false;
	let reviewed = false;
	let followupAt = '';
	let followupQuestion = '';
	let response = '';
	let nextAt = '';
	const formatDate = (seconds: number) => new Date(seconds * 1000).toLocaleString('zh-CN');
	const message = (value: unknown) =>
		value instanceof Error ? value.message : '操作未完成，请重试';

	let guidanceSubmittedResident = '';
	$: needsInitial = !data?.collection?.completed && !data?.active_plan;
	$: inlineIntakeVisible = !!data && needsInitial && !collapsedInitial && mode !== 'intake';
	$: hasIntakeFacts = Object.values(data?.intake ?? {}).some(
		(item) => Boolean(item?.value?.trim()) || (item?.state && item.state !== 'reported')
	);
	$: needsInitialGuidance =
		!!data &&
		!needsInitial &&
		!data.has_live_conversation &&
		!data.has_legacy_sources &&
		hasIntakeFacts &&
		guidanceSubmittedResident !== residentId;
	$: pending = (data?.tasks ?? [])
		.filter((task) => task.status === 'pending')
		.sort((a, b) => a.due_at - b.due_at);
	$: due = pending.find((task) => task.due_at <= (data?.server_time ?? 0));
	$: dueCandidate = data?.followup_candidates?.find((candidate) => candidate.task_id === due?.id);
	$: latestPlan = data?.documents.find((document) => document.kind === 'wellness');
	$: latestRecord = data?.documents.find((document) => document.kind === 'intake');
	$: selectedRecord = selectedRecord
		? (data?.documents.find((document) => document.id === selectedRecord?.id) ?? selectedRecord)
		: null;
	let wasResponseDone = true;
	$: if (mounted) {
		if (
			(conversationId && responseDone && conversationId !== seenConversation) ||
			(!wasResponseDone && responseDone)
		) {
			seenConversation = conversationId;
			void refresh();
		}
		wasResponseDone = responseDone;
	}
	$: selectedDocument = selectedDocument
		? (data?.documents.find((document) => document.id === selectedDocument?.id) ?? selectedDocument)
		: null;

	onMount(() => {
		mounted = true;
		void refresh();
		const focus = () => void refresh();
		window.addEventListener('focus', focus);
		window.addEventListener('care:transcript-refresh', focus);
		return () => {
			window.removeEventListener('focus', focus);
			window.removeEventListener('care:transcript-refresh', focus);
		};
	});
	onDestroy(() => {
		destroyed = true;
		clearTimeout(timer);
	});

	async function refresh(force = false) {
		if (refreshPromise) {
			await refreshPromise;
			if (!force || destroyed) return;
		}
		refreshPromise = refreshData();
		try {
			await refreshPromise;
		} finally {
			refreshPromise = null;
		}
	}

	async function refreshData() {
		clearTimeout(timer);
		try {
			const current = await readCare(residentId);
			if (destroyed) return;
			data = current;
			refreshError = '';
		} catch (value) {
			if (!destroyed)
				refreshError =
					value instanceof Error && value.message.includes('回收站')
						? value.message
						: '暂时无法读取档案，请稍后刷新。已保存的资料仍保留。';
		} finally {
			loading = false;
			if (!destroyed) {
				const generating = !responseDone || data?.generation_pending;
				timer = setTimeout(() => void refresh(), generating ? 2000 : 20000);
			}
		}
	}

	async function submitTask(careTask: 'intake' | 'wellness') {
		if (busy) return;
		busy = true;
		error = '';
		mode = null;
		try {
			if (!chat.submitPrompt) throw new Error('请在档案会话中发起生成');
			const result = await chat.submitPrompt(careTask === 'wellness'
				? '请根据当前档案、历史诊断与方案和本次补充资料，生成完整的中西医诊断与鉴别、康养方案及治疗辅助，供医生审阅。'
				: '请整理本次新增或更正的资料，形成供医护核对的记录草稿。', { careTask });
			if (result && typeof result === 'object' && 'status' in result && result.status !== 'submitted') {
				throw new Error('本次尚未提交，请检查会话状态后重试');
			}
			notice = '将在当前会话中逐步输出，完成后可审阅保存；生成期间可以离开再回来查看。';
			await refresh();
		} catch (value) {
			error = message(value);
		} finally {
			busy = false;
		}
	}

	async function reviewReply() {
		if (busy || !data?.latest_reply?.can_review) return;
		busy = true;
		error = '';
		try {
			const kind = data.latest_reply.kind === 'intake' ? 'intake' : 'wellness';
			const saved = await saveCareReply(residentId, data.latest_reply.id, kind);
			await refresh();
			if (kind === 'intake') {
				selectedRecord = saved;
				recordReviewed = false;
				editedRecord = '';
				mode = 'record';
			} else openPlan(saved);
		} catch (value) {
			error = message(value);
		} finally {
			busy = false;
		}
	}

	async function openRecord(retry = false) {
		if (!latestRecord || retry) return submitTask('intake');
		if (busy) return;
		busy = true;
		error = '';
		recordReviewed = false;
		editedRecord = '';
		mode = 'record';
		try {
			selectedRecord = latestRecord;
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
		} catch (value) {
			error = message(value);
		} finally {
			busy = false;
		}
	}

	function openIntake() {
		error = '';
		mode = 'intake';
	}

	const hasRecordedFacts = (snapshot: CareSnapshot | null) =>
		Object.values(snapshot?.intake ?? {}).some(
			(item) => Boolean(item?.value?.trim()) || (item?.state && item.state !== 'reported')
		);

	async function submitGuidance(updated = false) {
		if (busy || data?.generation_pending) return;
		busy = true;
		error = '';
		mode = null;
		if (!updated) guidanceSubmittedResident = residentId;
		try {
			if (!chat.submitPrompt) throw new Error('请在档案会话中发起问诊引导');
			for (let attempt = 0; attempt < 25 && (!conversationId || !responseDone) && !destroyed; attempt++) {
				await new Promise((resolve) => setTimeout(resolve, 120));
			}
			const promptText = updated
				? '已在资料卡片补充更新档案信息，请结合新增资料继续跟进关键问诊或说明对当前判断的影响。'
				: '已完成首次资料收集，请开始问诊引导。';
			const result = await chat.submitPrompt(promptText);
			if (result && typeof result === 'object' && 'status' in result && result.status !== 'submitted') {
				throw new Error('本次尚未提交，请点击上方「开始问诊引导」继续');
			}
			notice = '已结合录入资料发起关键问诊引导，可直接按下方问题继续补充或追问。';
			await refresh(true);
		} catch (value) {
			if (!updated) guidanceSubmittedResident = '';
			error = message(value);
		} finally {
			busy = false;
		}
	}

	async function intakeSaved(
		event: CustomEvent<{ completed: boolean; deferred: boolean; changedCount?: number }>
	) {
		const wasInitial = needsInitial;
		await refresh(true);
		if (event.detail.completed || event.detail.deferred) {
			mode = null;
			collapsedInitial = true;
			window.dispatchEvent(new CustomEvent('care:intake-completed'));
			notice = event.detail.completed
				? '本次已知资料已保存，可继续补充或进入分析与方案。'
				: '已暂存采集进度，可以随时继续。';
		}
		if (
			event.detail.completed &&
			!event.detail.deferred &&
			!data?.generation_pending
		) {
			const factsReady = hasRecordedFacts(data) || wasInitial;
			const firstTurnReady =
				!data?.has_live_conversation && !data?.has_legacy_sources && factsReady;
			const followupUpdateReady =
				!!data?.has_live_conversation && (event.detail.changedCount ?? 0) > 0;
			if (firstTurnReady) {
				await submitGuidance(false);
			} else if (followupUpdateReady) {
				await submitGuidance(true);
			}
		}
	}

	function openPlan(document: CareDocument | undefined | null) {
		selectedDocument = document ?? null;
		showOriginalPlan = false;
		editedPlan = document?.adopted_body ?? document?.body ?? '';
		reviewed = false;
		followupAt = '';
		followupQuestion = '';
		error = '';
		mode = 'plan';
	}

	async function generatePlan(retry = false) {
		await submitTask('wellness');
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

<div class="companion" class:initial-hidden={inlineIntakeVisible && !error && !refreshError}>
	<div class="companion-heading">
		<strong>中医辅助</strong>
		<div class="actions">
			{#if data?.has_legacy_sources}
				<button
					type="button"
					on:click={() =>
						window.dispatchEvent(new CustomEvent('care-legacy-open', { detail: residentId }))}
					>历史诊断与方案</button
				>
			{/if}
			{#if data?.has_unrecorded_conversation || latestRecord}
				<button type="button" disabled={busy || data?.generation_pending} on:click={() => submitTask('intake')}
					>整理本次记录</button
				>
			{/if}
			<button type="button" disabled={!data} on:click={openIntake}
				>{needsInitial ? '继续信息收集' : '补充资料'}</button
			>
			{#if needsInitialGuidance}
				<button
					type="button"
					class="primary"
					disabled={busy || data?.generation_pending || !responseDone}
					on:click={() => submitGuidance(false)}>开始问诊引导</button
				>
			{/if}
			<button
				type="button"
				disabled={!data || busy || data?.generation_pending}
				on:click={() => submitTask('wellness')}>生成完整方案</button
			>
			{#if data?.latest_reply?.can_review}
				<button type="button" disabled={busy} on:click={reviewReply}>
					{data.latest_reply.kind === 'intake' ? '核对本次记录' : '审阅本轮回复'}</button>
			{/if}
			{#if latestPlan}
				<button
					type="button"
					on:click={() =>
						openPlan(
							latestPlan?.is_current && !latestPlan?.adopted_at
								? latestPlan
								: (data?.active_plan ?? latestPlan)
						)}>方案与跟进</button
				>
			{/if}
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
	{:else if needsInitial}
		<p>请先在信息收集卡片记录基本资料、主诉和本次健康目标，再按组补充已知情况。</p>
	{:else if needsInitialGuidance && !data?.generation_pending && responseDone}
		<p class="guide-text">
			首次采集资料已就绪，点击「开始问诊引导」由中医辅助主动发问补齐关键辨证线索，或直接点击「生成完整方案」。
		</p>
	{:else}
		<p class="guide-text">
			可以直接继续讨论或要求分析与方案。新内容将在会话中逐步输出，历史结果和医生采用记录持续保留。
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
	{#if refreshError && !mode}<p class="error" role="alert">{refreshError}</p>{/if}
</div>

{#if data && inlineIntakeVisible}
	<CareIntakeCard {residentId} {data} on:saved={intakeSaved} />
{/if}

{#if data?.workflow_state && !inlineIntakeVisible}
	<div class="workflow-inline"><CareWorkflowState state={data.workflow_state} /></div>
{/if}

<Modal
	show={mode !== null}
	on:close={() => (mode = null)}
	onRequestClose={() => (mode = null)}
	size="lg"
	ariaLabel="中医辅助"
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
			<CareIntakeCard {residentId} {data} on:saved={intakeSaved} />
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
				{:else if selectedRecord.is_current === false}
					<div class="stale-draft-notice" role="status">
						<p>生成此条记录草稿后，会话或档案已有新补充（上方草稿仍保留供查阅）。</p>
						<p class="muted">为避免漏记后续沟通内容，请基于最新对话重新整理后再确认保存。</p>
						<button type="button" class="primary" disabled={busy} on:click={() => openRecord(true)}
							>基于最新对话重新整理记录</button
						>
					</div>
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
						<label class="check"
							><input
								type="checkbox"
								bind:checked={recordReviewed}
							/>已核对报告来源、未知项及内容</label
						>
						<div class="form-actions">
							<button type="button" disabled={busy} on:click={() => openRecord(true)}
								>在会话中重新整理</button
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
					on:click={() => generatePlan()}>在会话中更新方案</button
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
								verbatim={true}
								allowHtml={false}
								allowRemoteContent={false}
								editCodeBlock={false}
							/>
						</div>
					</details>{/if}
				<button type="button" on:click={() => generatePlan(true)}>重试本次整理</button>
			{:else if selectedDocument}
				{#if selectedDocument.adopted_body != null && selectedDocument.adopted_body !== selectedDocument.body}
					<div class="actions" aria-label="方案正文版本">
						<button type="button" aria-pressed={!showOriginalPlan} on:click={() => (showOriginalPlan = false)}>本次采用正文</button>
						<button type="button" aria-pressed={showOriginalPlan} on:click={() => (showOriginalPlan = true)}>原始完整稿</button>
					</div>
					<p class="muted">{showOriginalPlan ? '以下保留原生成内容；仅供追溯，不代表其中全部内容获采用或已执行。' : '以下仅为医护当时选定的正文；原始完整稿独立保留。'}</p>
				{/if}
				<p class="muted">
					{showOriginalPlan ? '原始生成稿' : selectedDocument.adopted_at ? '已采用方案' : '待复核草稿'} · {formatDate(
						selectedDocument.created_at
					)}
				</p>
				<div class="document prose dark:prose-invert max-w-none">
					{#key showOriginalPlan ? selectedDocument.body : selectedDocument.adopted_body ?? selectedDocument.body}
						<Markdown
							content={showOriginalPlan ? selectedDocument.body : selectedDocument.adopted_body ?? selectedDocument.body}
							verbatim={true}
							allowHtml={false}
							allowRemoteContent={false}
							editCodeBlock={false}
						/>
					{/key}
				</div>
				{#if selectedDocument.workflow_state}
					<CareWorkflowState state={selectedDocument.workflow_state} historical={true} />
				{/if}
				{#if selectedDocument.adopted_at}
					<p class="muted">
						{selectedDocument.adopted_by} · {formatDate(selectedDocument.adopted_at)} 记录采用
					</p>
				{:else if selectedDocument.is_current === false}
					<div class="stale-draft-notice" role="status">
						<p>生成此版方案草稿后，会话或档案已有新补充（上方完整草稿仍保留供查阅参考）。</p>
						<p class="muted">为确保正式采用并安排跟进的方案覆盖最新情况，请基于最新资料更新方案后再复核采用。</p>
						<button
							type="button"
							class="primary"
							disabled={busy || latestPlan?.status === 'generating'}
							on:click={() => generatePlan(true)}>基于最新资料更新方案</button
						>
					</div>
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
	.initial-hidden {
		display: none;
	}
	.companion {
		box-sizing: border-box;
		margin: 0.7rem auto 0.4rem;
		width: calc(100% - 1rem);
		max-width: 57rem;
		border: 1px solid #dce7df;
		border-radius: 1rem;
		padding: 0.8rem 1rem;
		background: #f6f9f6;
		color: #213c2f;
		font-size: 0.86rem;
		flex: none;
	}
	.workflow-inline {
		box-sizing: border-box;
		width: calc(100% - 1rem);
		max-width: 57rem;
		margin: 0 auto 0.35rem;
		flex: none;
	}
	.care-sheet :global(.intake-card) {
		width: 100%;
		max-width: none;
		margin: 0;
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
		white-space: nowrap;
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
	.actions {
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
	.emphasis {
		background: #235d49;
		color: white;
		border-color: #235d49;
	}
	.primary:hover,
	.emphasis:hover {
		background: #194735;
	}
	.muted {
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
	.care-sheet form {
		display: grid;
		gap: 0.6rem;
		padding-bottom: 0.5rem;
	}
	.care-sheet label {
		display: grid;
		gap: 0.4rem;
		font-size: 0.85rem;
	}

	textarea,
	input:not([type='checkbox']) {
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

	.check {
		display: flex !important;
		align-items: flex-start;
		gap: 0.55rem;
		cursor: pointer;
	}
	.check input {
		appearance: auto;
		accent-color: #235d49;
		width: 1.05rem;
		height: 1.05rem;
		padding: 0;
		margin: 0.2rem 0 0;
		flex: 0 0 auto;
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
	.stale-draft-notice {
		border: 1px solid #d5e3da;
		border-radius: 0.75rem;
		padding: 0.85rem 1rem;
		background: #f5f9f6;
		display: grid;
		gap: 0.45rem;
		justify-items: start;
	}
	:global(.dark) .stale-draft-notice {
		background: #1b2821;
		border-color: #3b5445;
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
	:global(.dark) .muted {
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
	@media (max-height: 560px) {
		.companion {
			margin: 0.2rem auto;
			padding: 0.35rem 0.55rem;
			border-radius: 0.65rem;
		}
		.companion-heading {
			align-items: center;
			gap: 0.4rem;
		}
		.companion strong {
			font-size: 0.8rem;
		}
		.companion-heading .actions {
			flex-wrap: nowrap;
			overflow-x: auto;
			scrollbar-width: none;
			gap: 0.35rem;
		}
		.companion-heading .actions button {
			flex: none;
			white-space: nowrap;
			padding: 0.24rem 0.5rem;
			font-size: 0.74rem;
		}
		.companion > p:not(.error),
		.companion > .task-link,
		.workflow-inline {
			display: none;
		}
	}
</style>
