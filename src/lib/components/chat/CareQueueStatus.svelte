<script lang="ts">
	import { onMount } from 'svelte';
	import { user } from '$lib/stores';
	import { readCareQueue, changeCareQueue, type CareQueuedRequest } from '$lib/apis/customerCare';
	export let residentId: string;
	let active: CareQueuedRequest[] = [], failures: CareQueuedRequest[] = [];
	let error = '', loading = false, disposed = false;
	let lastState = '';
	async function load() {
		if (loading || disposed) return;
		loading = true;
		try {
			const result = await readCareQueue(residentId);
			if (!disposed) {
				const state=JSON.stringify(result.items.map(row=>[row.id,row.status,row.updated_at]));
				if (lastState && lastState!==state) window.dispatchEvent(new Event('care:transcript-refresh'));
				lastState=state;
				const latestCompletedSeq = result.items.reduce(
					(max, row) => (row.status === 'completed' ? Math.max(max, Number((row as any).sequence ?? 0)) : max),
					0
				);
				const latestCompletedAt = result.items.reduce(
					(max, row) => (row.status === 'completed' ? Math.max(max, row.updated_at || row.created_at || 0) : max),
					0
				);
				active = result.active;
				failures = result.items
					.filter((row) => {
						if (row.status !== 'failed' || row.created_at <= Date.now() / 1000 - 900) return false;
						const seq = Number((row as any).sequence ?? 0);
						if (seq > 0 && latestCompletedSeq > 0) return seq > latestCompletedSeq;
						return (row.updated_at || row.created_at) > latestCompletedAt;
					})
					.slice(-2);
				error = '';
			}
		} catch (e) { if (!disposed) error = '排队状态暂未同步，已发送内容会保留，请稍后刷新查看。'; }
		finally { loading = false; }
	}
	onMount(() => {
		void load();
		const timer = setInterval(() => { if (document.visibilityState === 'visible') void load(); }, 2000);
		window.addEventListener('focus', load);
		return () => { disposed = true; clearInterval(timer); window.removeEventListener('focus', load); };
	});
	async function act(entry: CareQueuedRequest, action: 'cancel' | 'recover') {
		try { await changeCareQueue(residentId, entry.id, action); await load(); }
		catch (e) { error = e instanceof Error ? e.message : '操作未完成'; }
	}
</script>

{#if active.length || failures.length || error}
	<div class="care-queue" aria-label="本档案请求状态" aria-live="polite">
		{#each active as entry (entry.id)}
			<div class="queue-row">
				<div>
					<strong>{entry.actor_name}</strong>
					{#if entry.status === 'queued'}<span>已排队，前面还有 {entry.waiting_ahead ?? 0} 条请求</span>
					{:else if entry.status === 'waiting_approval'}<span>等待发起人确认工具操作</span>
					{:else if entry.status === 'recovery_required'}<span>本次生成中断，等待恢复</span>
					{:else}<span>{entry.kind === 'document' ? '正在整理分析' : '正在生成回复'}</span>{/if}
					{#if entry.status === 'queued'}<small>轮到后自动处理，可离开页面稍后查看。</small>{/if}
					{#if entry.content}<small>{entry.content}</small>{/if}
				</div>
				{#if entry.actor_id === $user?.id || $user?.role === 'admin'}
					{#if entry.status === 'queued'}<button type="button" on:click={() => act(entry, 'cancel')}>取消排队</button>
					{:else if ['running','waiting_approval','resume_queued'].includes(entry.status)}<button type="button" on:click={() => act(entry, 'cancel')}>停止本次请求</button>
					{:else if entry.status === 'recovery_required'}<button type="button" on:click={() => act(entry, 'recover')}>确认旧执行已结束并恢复</button>{/if}
				{/if}
			</div>
		{/each}
		{#each failures as entry (entry.id)}<p class="failure">{entry.actor_name}：{entry.error || '本次生成未完成，已保存资料仍可使用。'}</p>{/each}
		{#if error}<p class="failure">{error}</p>{/if}
	</div>
{/if}

<style>
	.care-queue{padding:.6rem 1.4rem;background:#f2f7f4;color:#355c4c;font-size:.88rem;border-bottom:1px solid #dfebe3}.queue-row{display:flex;justify-content:space-between;align-items:center;gap:1rem;padding:.3rem 0}.queue-row strong{margin-right:.65rem}.queue-row small{display:block;color:#73857c;margin-top:.2rem}.queue-row button{font-size:.8rem;white-space:nowrap;border:1px solid #c4d8cc;border-radius:.6rem;padding:.4rem .65rem;background:white}.failure{color:#8a6443;margin:.2rem 0}
</style>
