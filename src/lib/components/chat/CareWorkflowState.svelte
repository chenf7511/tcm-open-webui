<script lang="ts">
	import type { CareWorkflowState } from '$lib/apis/customerCare';
	export let state: CareWorkflowState;
	export let historical = false;
	let showAll = false;
	const date = (seconds: number) => new Date(seconds * 1000).toLocaleString('zh-CN');
	$: tasks = showAll ? state.followups : state.followups.slice(0, 5);
	$: opinions = showAll ? state.expert_reviews : state.expert_reviews.slice(0, 5);
</script>

<details class="workflow" data-workflow-sha256={state.sha256}>
	<summary>{historical ? '本次生成时的平台记录' : '当前采用与跟进记录'}<span>原文</span></summary>
	<div class="records">
		<section>
			<h4>采用范围</h4>
			{#if state.adopted_plan}
				<p class="original">{state.adopted_plan.body}</p>
				<p class="metadata">{state.adopted_plan.adopted_by} · {date(state.adopted_plan.adopted_at)}</p>
			{:else}<p class="metadata">尚无平台采用记录。</p>{/if}
		</section>
		<section>
			<h4>跟进回执</h4>
			{#each tasks as task (task.id)}
				<article>
					<p class="metadata">{task.status === 'pending' ? '待跟进' : task.status === 'cancelled' ? '已取消' : task.response?.body ? '反馈已保存' : '已关闭，未见回执'} · {date(task.due_at)}{task.plan_id !== state.adopted_plan?.id ? ' · 历史方案跟进' : ''}</p>
					<p class="original">{task.question}</p>
					{#if task.response?.body}
						<blockquote class="original">{task.response.body}</blockquote>
						<p class="metadata">{task.response.author} · {date(task.response.recorded_at)}</p>
					{/if}
				</article>
			{:else}<p class="metadata">尚无平台跟进记录。</p>{/each}
		</section>
		{#if state.expert_reviews.length}
			<section>
				<h4>专家意见使用记录</h4>
				{#each opinions as opinion (`${opinion.id}:${opinion.version}`)}
					<article>
						<p class="metadata">第{opinion.version}版已回传 · {date(opinion.delivered_at)}</p>
						<p>{opinion.comparison === 'matched' ? '内容已核对' : opinion.comparison === 'mismatch' ? '内容存在差异' : '内容待核对'} · {opinion.clinical_use === 'selected' ? '已记录临床使用范围' : opinion.clinical_use === 'declined' ? '已记录不使用' : '尚无临床使用决定'}</p>
						{#if opinion.clinical_note}<blockquote class="original">{opinion.clinical_note}</blockquote>{/if}
					</article>
				{/each}
			</section>
		{/if}
		{#if !showAll && (state.followups.length > 5 || state.expert_reviews.length > 5)}
			<button type="button" on:click={() => (showAll = true)}>展开全部记录（{state.followups.length}条跟进、{state.expert_reviews.length}条专家意见）</button>
		{/if}
		<p class="metadata">采用与回执分别保留；跟进关闭不表示治疗已完成或疗效成立。</p>
	</div>
</details>

<style>
	.workflow { margin: 0.35rem 0; border: 1px solid #dce7df; border-radius: 0.85rem; background: #fafcfa; color: #213c2f; font-size: 0.86rem; }
	summary { padding: 0.72rem 1rem; cursor: pointer; font-weight: 600; }
	summary span { float: right; font-size: 0.75rem; font-weight: 400; opacity: 0.65; }
	.records { padding: 0 1rem 1rem; display: grid; gap: 1rem; }
	h4 { font-weight: 600; margin-bottom: 0.5rem; }
	article + article { margin-top: 0.75rem; padding-top: 0.75rem; border-top: 1px solid #dce6e1; }
	.original { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 16rem; overflow: auto; }
	blockquote { border-left: 2px solid #a9c3b7; padding-left: 0.75rem; margin: 0.5rem 0; }
	.metadata { opacity: 0.7; font-size: 0.8rem; line-height: 1.5; }
	button { justify-self: start; text-decoration: underline; text-underline-offset: 3px; }
	:global(.dark) .workflow { background: #18231d; color: #d6eade; border-color: #3b5445; }
	:global(.dark) article + article { border-top-color: #3b5445; }
</style>
