<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { hospitalRequest } from '$lib/apis/hospital';
	import CareLegacyDocument from './CareLegacyDocument.svelte';
	export let residentId: string;
	let documents: any[] = [];
	let error = '';
	let imported = false;
	let expanded: Record<string, boolean> = {};
	let section: HTMLElement;
	const statuses: Record<string, string> = {
		draft: '原方案草稿',
		not_recorded: '原采用状态未记录',
		adopted: '原系统标记已采用',
		approved: '原系统标记已批准',
		superseded: '原系统标记已替代',
		withdrawn: '原系统标记已撤回',
		rejected: '原系统标记未采用',
		confirmed: '原系统标记已确认'
	};
	function date(value: string) {
		if (!value) return '原时间未记录';
		const parsed = new Date(value);
		return Number.isNaN(parsed.getTime())
			? value
			: parsed.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' });
	}
	onMount(() => {
		let destroyed = false;
		async function load() {
			try {
				const data = await hospitalRequest<any>(`/care/${residentId}/legacy-conversation`);
				if (destroyed) return;
				documents = data.documents;
				imported = data.has_legacy_sources;
				error = '';
			} catch {
				if (!destroyed) {
					error = '历史诊断与方案暂时无法读取，请刷新重试。';
				}
			}
		}
		async function open(event: CustomEvent) {
			if (event.detail !== residentId) return;
			await load();
			const latest = documents.at(-1)?.encounter_id;
			expanded = Object.fromEntries(
				documents.filter((item) => item.encounter_id === latest).map((item) => [item.id, true])
			);
			await tick();
			const first = documents.find((item) => item.encounter_id === latest);
			const target = Array.from(section?.querySelectorAll<HTMLElement>('article') ?? []).find(
				(element) => element.dataset.sourceDocument === first?.id
			);
			const container = section?.closest<HTMLElement>('[data-chat-messages-container]');
			if (container && (target ?? section)) {
				container.scrollTo({
					top:
						container.scrollTop +
						(target ?? section).getBoundingClientRect().top -
						container.getBoundingClientRect().top -
						12,
					behavior: 'smooth'
				});
			}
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
		<header>
			<h2>岐元笔记 · 历史诊断与方案</h2>
			<span>{documents.length} 条记录</span>
		</header>
		<p class="description">按原记录时间排列，正文与原状态保留。历史草稿不自动成为当前采用方案。</p>
		{#if error}<p role="alert">{error}</p>{/if}
		{#each documents as item (item.id)}
			<article data-source-document={item.id}>
				<div class="author">
					<img src="/brand/qiyuan.svg" alt="" /><span>岐元笔记 · {item.title}</span>
				</div>
				<div class="metadata">
					<time datetime={item.created_at}>{date(item.created_at)}</time><span
						>{statuses[item.source_status] ?? `原状态：${item.source_status}`}</span
					>
				</div>
				<details bind:open={expanded[item.id]}>
					<summary>查看{item.title}原文</summary>
					{#if expanded[item.id]}
						<div class="document prose dark:prose-invert max-w-none">
							<CareLegacyDocument value={item.content} />
						</div>
						{#each item.source_disclaimers ?? [] as disclaimer}<p class="description">
								{disclaimer}
							</p>{/each}
						{#each item.confirmations as confirmation}
							<p class="description">
								{confirmation.clinical === false ||
								confirmation.scope === 'functional_trial_draft_selection'
									? '原系统功能测试选定草稿（非临床确认）'
									: confirmation.scope === 'doctor_confirmed_current_model' ||
										  confirmation.clinical === true
										? '原系统医生确认记录'
										: '原系统选定记录（临床确认状态未记录）'}
								· {date(confirmation.confirmed_at ?? confirmation.selected_at)}
								· 原有效期：{date(confirmation.valid_until)}。当前采用情况请另行核对。
							</p>
						{/each}
						<details class="provenance">
							<summary>来源与原始内容</summary>
							<p>来源：{item.source} · 原版本 {item.source_revision}</p>
							<p>原记录位置：{item.source_path}</p>
							{#if item.report_type}<p>原报告类型：{item.report_type}</p>{/if}
							<p>正文校验：{item.content_sha256}</p>
							<pre>{item.raw_output ?? JSON.stringify(item.content, null, 2)}</pre>
						</details>
					{/if}
				</details>
			</article>
		{/each}
		{#if imported && !documents.length && !error}<p class="description">
				原档案中未找到已保存的诊断或方案正文。其他资料仍可从“历史档案”查看。
			</p>{/if}
		<div class="divider">以下为新平台会话</div>
	</section>
{/if}

<style>
	.legacy-conversation {
		width: 100%;
		max-width: 64rem;
		margin: 0 auto;
		padding: 1rem 1.5rem 0;
		color: #243e34;
		flex-shrink: 0;
		scroll-margin-top: 1rem;
	}
	header {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		gap: 0.7rem;
	}
	h2 {
		font-size: 0.95rem;
		font-weight: 650;
	}
	header > span,
	.description,
	.metadata {
		color: #708178;
		font-size: 0.8rem;
		line-height: 1.7;
	}
	.description {
		margin: 0.5rem 0 1rem;
	}
	article {
		padding: 1.2rem 0;
		border-top: 1px solid #e5ece7;
	}
	.author {
		display: flex;
		align-items: center;
		gap: 0.7rem;
		font-size: 0.95rem;
		font-weight: 600;
	}
	.author img {
		height: 1.9rem;
		width: 1.9rem;
		border-radius: 50%;
	}
	.metadata {
		display: flex;
		flex-wrap: wrap;
		gap: 0.7rem;
		padding: 0.4rem 0 0.6rem 2.6rem;
	}
	details {
		margin-left: 2.6rem;
	}
	summary {
		cursor: pointer;
		font-size: 0.88rem;
		color: #245e4c;
		padding: 0.3rem 0;
	}
	.document {
		margin-top: 0.9rem;
		overflow-wrap: anywhere;
		font-size: 0.95rem;
	}
	.provenance {
		margin: 1rem 0 0;
		font-size: 0.75rem;
		color: #708178;
		overflow-wrap: anywhere;
	}
	pre {
		white-space: pre-wrap;
		max-height: 24rem;
		overflow: auto;
		background: #f5f8f6;
		padding: 0.8rem;
		border-radius: 0.5rem;
	}
	.divider {
		margin: 1.5rem 0 0.3rem;
		text-align: center;
		font-size: 0.78rem;
		color: #708178;
		border-top: 1px solid #e5ece7;
		padding-top: 1rem;
	}
	@media (max-width: 640px) {
		.legacy-conversation {
			padding: 1rem;
		}
		details {
			margin-left: 0;
		}
		.metadata {
			padding-left: 0;
		}
	}
	:global(.dark) .legacy-conversation {
		color: #e0ebe4;
	}
	:global(.dark) .legacy-conversation summary {
		color: #a9d6bf;
	}
	:global(.dark) .description,
	:global(.dark) .metadata,
	:global(.dark) header > span {
		color: #adc1b4;
	}
	:global(.dark) article,
	:global(.dark) .divider {
		border-color: #35483b;
	}
	:global(.dark) pre {
		background: #1b2c22;
		color: #d5e6db;
	}
</style>
