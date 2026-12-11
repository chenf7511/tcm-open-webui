<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { hospitalRequest } from '$lib/apis/hospital';
	import Modal from '$lib/components/common/Modal.svelte';
	import CareLegacyDocument from './CareLegacyDocument.svelte';
	import {
		careResult,
		historyGroups,
		historyTitles,
		sourceStatus,
		historyDate,
		recordLabel,
		excerpt,
		type LegacyDocument
	} from '$lib/utils/careLegacyCards';
	export let residentId: string;
	let documents: LegacyDocument[] = [];
	let error = '',
		imported = false,
		selectedGroup = '';
	let selectedIds: Record<string, string> = {};
	let readerOpen = false,
		readerId = '',
		readerGroup = '',
		readerKind = '',
		raw = false;
	let section: HTMLElement;
	let destroyed = false;
	let loading: Promise<void> | null = null;
	$: groups = historyGroups(documents);
	$: group = groups.find((item) => item.key === selectedGroup) ?? groups[0];
	$: readerRecords =
		groups.find((item) => item.key === readerGroup)?.cards.find((item) => item.kind === readerKind)
			?.records ?? [];
	$: readerDocument = readerRecords.find((item) => item.id === readerId);
	$: readerVisit = groups.find((item) => item.key === readerGroup);
	$: if (readerOpen && !readerDocument) readerOpen = false;
	const key = (kind: string) => `${group?.key}:${kind}`;
	const current = (card: any, ids: Record<string, string>, groupKey: string) =>
		card.records.find((item: LegacyDocument) => item.id === ids[`${groupKey}:${card.kind}`]) ??
		card.records[0];
	async function load() {
		if (loading) return loading;
		loading = (async () => {
			try {
				const data = await hospitalRequest<any>(`/care/${residentId}/legacy-conversation`);
				if (destroyed) return;
				documents = data.documents;
				imported = data.has_legacy_sources;
				error = '';
			} catch {
				if (!destroyed) error = '历史诊断与方案暂时无法读取，请刷新重试。';
			}
		})();
		try {
			await loading;
		} finally {
			loading = null;
		}
	}
	function read(card: any) {
		readerId = current(card, selectedIds, group.key).id;
		readerKind = card.kind;
		readerGroup = group.key;
		raw = false;
		readerOpen = true;
	}
	onMount(() => {
		async function open(event: CustomEvent) {
			if (event.detail !== residentId) return;
			await load();
			await tick();
			selectedGroup = groups[0]?.key ?? '';
			await tick();
			const container = section?.closest<HTMLElement>('[data-chat-messages-container]');
			if (container && section)
				container.scrollTo({
					top:
						container.scrollTop +
						section.getBoundingClientRect().top -
						container.getBoundingClientRect().top -
						12,
					behavior: 'smooth'
				});
		}
		void load();
		window.addEventListener('care-legacy-open', open as EventListener);
		window.addEventListener('focus', load);
		return () => {
			destroyed = true;
			window.removeEventListener('care-legacy-open', open as EventListener);
			window.removeEventListener('focus', load);
		};
	});
</script>

{#if documents.length || error || imported}
	<section bind:this={section} class="legacy-conversation" aria-label="岐元笔记历史对话">
		<header class="history-header">
			<div>
				<h2>历史诊断与方案</h2>
				<p class="muted">
					{groups.length}{groups.every((item) => item.visit) ? '次就诊记录' : '组历史记录'} · {documents.length}份结果
				</p>
			</div>
			{#if groups.length}
				<label class="visit-picker"
					><span>选择就诊记录</span><select
						aria-label="选择就诊记录"
						value={group?.key}
						on:change={(event) => (selectedGroup = event.currentTarget.value)}
					>
						{#each groups as visit (visit.key)}<option value={visit.key}
								>{visit.title} · {historyDate(visit.date, true)}</option
							>{/each}
					</select></label
				>
			{/if}
		</header>
		{#if error}<p role="alert" class="muted">{error}</p>{/if}
		{#if group}
			<div class="visit-context">
				<strong>{group.title}</strong><span class="muted">{historyDate(group.date, true)}</span
				>{#if group.trial}<span class="trial-badge">原流程：功能测试</span>{/if}
			</div>
			<div class="history-cards">
				{#each group.cards as card (card.kind)}
					{@const item = current(card, selectedIds, group.key)}
					{@const result = careResult(item.content, item.kind)}
					<article class="history-card" data-source-document={item.id}>
						<div class="card-heading">
							<span class="card-icon" aria-hidden="true"
								>{card.kind === 'reasoning'
									? '诊'
									: card.kind === 'wellness'
										? '养'
										: card.kind === 'treatment_assist'
											? '治'
											: '档'}</span
							>
							<h3>{historyTitles[card.kind] ?? item.title}</h3>
						</div>
						<p class="state">{sourceStatus(item)}</p>
						{#if result}<p class="plan-outcome">{result.label}</p>{/if}
						<p class="excerpt" title="原文节选">{excerpt(item)}</p>
						<div class="card-version">
							{#if card.records.length > 1}<label
									><span>{card.records.length}份记录</span><select
										aria-label={`${historyTitles[card.kind] ?? item.title}版本记录`}
										value={item.id}
										on:change={(event) =>
											(selectedIds = {
												...selectedIds,
												[key(card.kind)]: event.currentTarget.value
											})}
									>
										{#each card.records as record (record.id)}<option value={record.id}
												>{recordLabel(record)}</option
											>{/each}
									</select></label
								>
							{:else}<p class="muted">{recordLabel(item)}</p>{/if}
						</div>
						<button class="read-button" type="button" on:click={() => read(card)}
							>查看完整内容 <span aria-hidden="true">↗</span></button
						>
					</article>
				{/each}
			</div>
			<p class="history-footnote">同次就诊的不同版本收在卡片中；原有草稿和确认状态分别保留。</p>
		{:else if imported && !error}<p class="muted">
				原档案中未找到已保存的诊断或方案正文。其他资料仍可从“历史档案”查看。
			</p>{/if}
		<div class="divider">以下为新平台会话</div>
	</section>
{/if}

<Modal bind:show={readerOpen} size="xl" ariaLabel="历史结果阅读" containerClassName="p-2 sm:p-4">
	{#if readerDocument}
		<div class="reader-shell">
			<header class="reader-header">
				<div>
					<p class="eyebrow">
						岐元笔记 · {readerVisit?.title}
						{#if readerVisit?.trial}<span class="trial-badge">原流程：功能测试</span>{/if}
					</p>
					<h2>{readerDocument.title}</h2>
				</div>
				<button
					class="close-reader"
					type="button"
					aria-label="关闭历史结果"
					on:click={() => (readerOpen = false)}>×</button
				>
			</header>
			<div class="reader-toolbar">
				<span class="state">{sourceStatus(readerDocument)}</span>
				{#if readerRecords.length > 1}<select
						aria-label="阅读版本"
						value={readerId}
						on:change={(event) => {
							readerId = event.currentTarget.value;
							selectedIds = { ...selectedIds, [`${readerGroup}:${readerKind}`]: readerId };
						}}
					>
						{#each readerRecords as record (record.id)}<option value={record.id}
								>{recordLabel(record)}</option
							>{/each}
					</select>{:else}<span class="muted">{recordLabel(readerDocument)}</span>{/if}
				<div class="reader-modes" aria-label="阅读方式">
					<button
						type="button"
						aria-pressed={!raw}
						class:active={!raw}
						on:click={() => (raw = false)}>阅读内容</button
					><button type="button" aria-pressed={raw} class:active={raw} on:click={() => (raw = true)}
						>来源与原始内容</button
					>
				</div>
			</div>
			{#if readerDocument.confirmations.length || readerDocument.source_disclaimers?.length}
				<div class="reader-notices">
					{#each readerDocument.confirmations as confirmation}<p>
							{confirmation.clinical === false ||
							confirmation.scope === 'functional_trial_draft_selection'
								? '原系统功能测试选定草稿（非临床确认）'
								: confirmation.scope === 'doctor_confirmed_current_model' ||
									  confirmation.clinical === true
									? '原系统医生确认记录'
									: '原系统选定记录（临床确认状态未记录）'}
							· {historyDate(confirmation.confirmed_at ?? confirmation.selected_at)} · 原有效期：{historyDate(
								confirmation.valid_until
							)}
						</p>{/each}
					{#each readerDocument.source_disclaimers ?? [] as disclaimer}<p>{disclaimer}</p>{/each}
				</div>
			{/if}
			<div class="reader-content" class:source-view={raw}>
				{#if raw}<dl class="source-metadata">
						<dt>来源</dt>
						<dd>{readerDocument.source}</dd>
						<dt>原档案快照版本</dt>
						<dd>{readerDocument.source_revision}</dd>
						<dt>原记录位置</dt>
						<dd>{readerDocument.source_path}</dd>
						<dt>原状态值</dt>
						<dd>{readerDocument.source_status}</dd>
						<dt>正文校验</dt>
						<dd>{readerDocument.content_sha256}</dd>
					</dl>
					<pre>{readerDocument.raw_output ?? JSON.stringify(readerDocument.content, null, 2)}</pre>
				{:else}{#key readerDocument.id}<CareLegacyDocument
							value={readerDocument.content}
							kind={readerDocument.kind}
							navigation={true}
						/>{/key}{/if}
			</div>
		</div>
	{/if}
</Modal>

<style>
	.plan-outcome {
		font-size: 0.8rem;
		font-weight: 600;
		color: #68724f;
		background: #f5f6ed;
		padding: 0.3rem 0.45rem;
		border-radius: 0.4rem;
	}
	:global(.dark) .plan-outcome {
		background: #353d2b;
		color: #d4e2b6;
	}
	.legacy-conversation {
		box-sizing: border-box;
		width: calc(100% - 1rem);
		max-width: 57rem;
		margin: 0 auto;
		padding: 1rem 0 0;
		color: #243e34;
		flex-shrink: 0;
	}
	.history-header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 1rem;
	}
	h2 {
		margin: 0;
		font-size: 1.08rem;
		font-weight: 650;
		line-height: 1.5;
	}
	p {
		margin: 0;
	}
	.muted,
	.eyebrow {
		font-size: 0.8rem;
		line-height: 1.65;
		color: #667b70;
	}
	.visit-picker {
		display: flex;
		flex-direction: column;
		gap: 0.3rem;
		min-width: 17rem;
		font-size: 0.75rem;
		color: #667b70;
	}
	select {
		width: 100%;
		max-width: 100%;
		min-width: 0;
		height: 2.6rem;
		border: 1px solid #d6e2da;
		border-radius: 0.7rem;
		background: #fff;
		padding: 0 0.6rem;
		color: #294b3d;
		font-size: 0.85rem;
	}
	.visit-context {
		display: flex;
		align-items: center;
		gap: 0.65rem;
		flex-wrap: wrap;
		margin: 1rem 0 0.9rem;
		font-size: 0.86rem;
	}
	.trial-badge {
		color: #6b7158;
		background: #f4f4e9;
		border-radius: 0.35rem;
		padding: 0.16rem 0.4rem;
		font-size: 0.72rem;
	}
	.history-cards {
		display: grid;
		grid-template-columns: repeat(3, minmax(0, 1fr));
		gap: 0.8rem;
	}
	.history-card {
		min-width: 0;
		padding: 1.1rem;
		border: 1px solid #dbe6df;
		border-radius: 1rem;
		background: #fff;
		display: flex;
		flex-direction: column;
		gap: 0.65rem;
	}
	.card-heading {
		display: flex;
		align-items: center;
		gap: 0.65rem;
	}
	h3 {
		margin: 0;
		font-size: 1rem;
		font-weight: 650;
	}
	.card-icon {
		width: 2rem;
		height: 2rem;
		border-radius: 0.6rem;
		display: grid;
		place-items: center;
		background: #edf4ef;
		color: #25624d;
		font-weight: 650;
		font-size: 0.85rem;
		flex-shrink: 0;
	}
	.state {
		font-size: 0.77rem;
		color: #62796c;
		line-height: 1.6;
	}
	.excerpt {
		font-size: 0.86rem;
		line-height: 1.7;
		color: #4e6559;
		display: -webkit-box;
		-webkit-line-clamp: 3;
		-webkit-box-orient: vertical;
		overflow: hidden;
		overflow-wrap: anywhere;
		min-height: 4.4em;
	}
	.card-version {
		margin-top: auto;
		min-height: 3rem;
		display: flex;
		align-items: flex-end;
	}
	.card-version label {
		width: 100%;
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		font-size: 0.73rem;
		color: #667b70;
	}
	.card-version select {
		font-size: 0.78rem;
		height: 2.25rem;
	}
	.read-button {
		width: 100%;
		min-height: 2.5rem;
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.5rem;
		border-radius: 0.65rem;
		border: 1px solid #cbded0;
		background: #f4f8f5;
		color: #245e4c;
		font-size: 0.85rem;
		padding: 0.5rem 0.7rem;
	}
	.read-button:hover {
		background: #eaf3ed;
		border-color: #a9c5b3;
	}
	.history-footnote {
		font-size: 0.76rem;
		line-height: 1.65;
		color: #718377;
		margin: 0.75rem 0;
	}
	.divider {
		margin: 1rem 0 0.25rem;
		text-align: center;
		border-top: 1px solid #e5ece7;
		padding-top: 0.85rem;
		font-size: 0.75rem;
		color: #718377;
	}
	.reader-shell {
		display: flex;
		flex-direction: column;
		height: min(84dvh, 56rem);
		color: #243e34;
		padding: 1.3rem;
		min-width: 0;
	}
	.reader-header {
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 1rem;
		flex-shrink: 0;
	}
	.eyebrow {
		font-size: 0.76rem;
		margin-bottom: 0.25rem;
	}
	.close-reader {
		border: 1px solid #dce6df;
		border-radius: 0.6rem;
		width: 2.2rem;
		height: 2.2rem;
		font-size: 1.4rem;
		color: #587163;
		flex-shrink: 0;
	}
	.reader-toolbar {
		display: flex;
		gap: 0.7rem;
		align-items: center;
		flex-wrap: wrap;
		padding: 0.9rem 0;
		border-bottom: 1px solid #e1eae4;
		flex-shrink: 0;
	}
	.reader-toolbar > select {
		width: auto;
		max-width: 24rem;
	}
	.reader-modes {
		display: flex;
		margin-left: auto;
		padding: 0.2rem;
		gap: 0.2rem;
		border-radius: 0.65rem;
		background: #f0f5f1;
	}
	.reader-modes button {
		border-radius: 0.5rem;
		padding: 0.4rem 0.65rem;
		font-size: 0.8rem;
		color: #5b7466;
		white-space: nowrap;
	}
	.reader-modes button.active {
		background: white;
		box-shadow: 0 1px 4px #17382412;
		color: #245e4c;
	}
	.reader-notices {
		padding: 0.55rem 0.7rem;
		margin-top: 0.6rem;
		border-radius: 0.5rem;
		background: #f6f7ef;
		color: #6c715a;
		font-size: 0.73rem;
		line-height: 1.65;
		flex-shrink: 0;
		max-height: 6rem;
		overflow: auto;
	}
	.reader-content {
		flex: 1;
		min-height: 0;
		overflow: hidden;
		padding-top: 1rem;
	}
	.reader-content.source-view {
		overflow: auto;
		font-size: 0.8rem;
	}
	.source-metadata {
		display: grid;
		grid-template-columns: 8rem minmax(0, 1fr);
		gap: 0.4rem 1rem;
		margin-bottom: 1rem;
		font-size: 0.78rem;
		line-height: 1.6;
		overflow-wrap: anywhere;
	}
	.source-metadata dt {
		color: #718377;
	}
	.source-metadata dd {
		margin: 0;
	}
	pre {
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		background: #f5f8f6;
		border-radius: 0.65rem;
		padding: 1rem;
		font-size: 0.78rem;
	}
	button:focus-visible,
	select:focus-visible {
		outline: 2px solid #35785b;
		outline-offset: 3px;
	}
	:global(.dark) .legacy-conversation,
	:global(.dark) .reader-shell {
		color: #deebe2;
	}
	:global(.dark) .history-card,
	:global(.dark) select,
	:global(.dark) .reader-modes button.active {
		background: #1b2d22;
		border-color: #3e5648;
		color: #deebe2;
	}
	:global(.dark) .card-icon,
	:global(.dark) .reader-modes,
	:global(.dark) pre {
		background: #243c2e;
		color: #c6e1d0;
	}
	:global(.dark) .muted,
	:global(.dark) .state,
	:global(.dark) .excerpt,
	:global(.dark) .eyebrow {
		color: #adc1b4;
	}
	:global(.dark) .read-button {
		background: #294433;
		border-color: #4a6a55;
		color: #c6e1d0;
	}
	@media (max-width: 900px) {
		.history-cards {
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
	}
	@media (max-width: 640px) {
		.legacy-conversation {
			padding: 1rem 0.85rem 0;
		}
		.history-header {
			align-items: stretch;
			flex-direction: column;
			gap: 0.65rem;
		}
		.visit-picker {
			min-width: 0;
		}
		.visit-picker select,
		.reader-toolbar select {
			font-size: 1rem;
			height: 2.75rem;
		}
		.history-cards {
			grid-template-columns: 1fr;
		}
		.history-card {
			padding: 1rem;
		}
		.excerpt {
			min-height: 0;
			-webkit-line-clamp: 2;
		}
		.card-version {
			min-height: 0;
		}
		.card-version select {
			font-size: 1rem;
		}
		.read-button {
			min-height: 2.75rem;
		}
		.reader-shell {
			height: 88dvh;
			padding: 1rem;
		}
		.reader-toolbar {
			gap: 0.4rem;
		}
		.reader-toolbar > select {
			width: 100%;
			max-width: none;
		}
		.reader-modes {
			margin-left: 0;
		}
		.reader-content {
			padding-top: 0.75rem;
		}
		.source-metadata {
			grid-template-columns: 1fr;
			gap: 0.2rem;
		}
	}
</style>
