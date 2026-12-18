<script lang="ts">
	import { onMount, onDestroy } from 'svelte';
	import { v4 as uuidv4 } from 'uuid';
	import { hospitalRequest } from '$lib/apis/hospital';
	import Modal from '$lib/components/common/Modal.svelte';
	import Markdown from '$lib/components/chat/Messages/Markdown.svelte';
	export let residentId: string;
	export let hospitalId: string;
	let show = false, loading = false, sending = false, error = '', notice = '';
	let targets: {id: string; name: string; aliases: string[]}[] = [];
	let items: any[] = [], targetId = '', question = '', includeAssistant = true, commandId = uuidv4();
	let notes: Record<string, string> = {};
	let disposed = false;
	let timer: ReturnType<typeof setInterval>;
	const status: Record<string, string> = {pending:'等待专家处理', in_review:'专家处理中', delivery_queued:'意见已确认，等待写回', delivered:'意见已回传', cancelled:'已撤销'};
	const when = (seconds: number) => new Date(seconds*1000).toLocaleString('zh-CN');
	async function load() {
		if (loading || disposed) return;
		loading = true;
		try {
			const result = await hospitalRequest<any[]>(`/care/${residentId}/expert-reviews`);
			if (!disposed) { items = result; error = ''; }
		} catch (e) { if (!disposed) error = e instanceof Error ? e.message : '复核状态暂未同步'; }
		finally { loading = false; }
	}
	onMount(() => {
		void hospitalRequest<typeof targets>(`/workspaces/${hospitalId}/experts`).then(rows => {
			if (!disposed) { targets = rows; targetId = rows[0]?.id ?? ''; }
		}).catch(() => {});
		timer = setInterval(() => { if (show && document.visibilityState === 'visible') void load(); }, 5000);
	});
	onDestroy(() => { disposed = true; clearInterval(timer); });
	async function open() { show = true; await load(); }
	async function submit() {
		if (sending || !targetId || !question.trim()) return;
		sending = true; error = ''; notice = '';
		try {
			await hospitalRequest(`/care/${residentId}/expert-reviews`, 'POST', {target_id: targetId, question,
				include_assistant_messages: includeAssistant, command_id: commandId});
			question = ''; commandId = uuidv4(); notice = '复核已提交，专家可稍后拉取处理。当前档案可继续咨询。'; await load();
		} catch (e) { error = e instanceof Error ? e.message : '提交未完成，可保留内容重试'; }
		finally { sending = false; }
	}
	async function act(item: any, action: string, version?: any) {
		try {
			await hospitalRequest(`/care/${residentId}/expert-reviews/${item.id}`, 'POST',
				{action, expected_revision: item.revision, version: version?.version, note: notes[version?.id] ?? ''});
			await load();
		} catch (e) { error = e instanceof Error ? e.message : '操作未完成'; }
	}
</script>

<button class="expert-entry" type="button" on:click={open}>@ 专家复核</button>
<Modal bind:show size="lg">
	<div class="expert-panel">
		<div class="heading"><h2>专家复核</h2><button type="button" aria-label="关闭" on:click={() => show=false}>✕</button></div>
		<p class="description">选择本院专家，固定提交时的原始档案、已记录资料与附件。专家意见会完整回到当前会话；等待期间可继续咨询。</p>
		{#if targets.length}
			<form on:submit|preventDefault={submit}>
				<label>邀请专家<select bind:value={targetId}>{#each targets as target}<option value={target.id}>@{target.name}</option>{/each}</select></label>
				<label>希望专家重点复核什么<textarea bind:value={question} rows="3" maxlength="4000" placeholder="例如：请复核当前辨证、治疗候选与需要补充的关键资料。"></textarea></label>
				<label class="check"><input type="checkbox" bind:checked={includeAssistant} />同时附上历次智能体回复与分析原文</label>
				<button class="primary" type="submit" disabled={sending || !question.trim()}>{sending ? '正在提交…' : '提交复核'}</button>
			</form>
		{:else}<p class="description">本院暂未配置复核专家，请由管理员绑定专家账号。</p>{/if}
		{#if error}<p role="alert" class="error">{error}</p>{/if}
		{#if notice}<p role="status" class="description">{notice}</p>{/if}
		<div class="review-list">
			{#each items as item (item.id)}
				<article>
					<div class="heading"><strong>{status[item.status] ?? item.status}</strong><small>{when(item.created_at)}</small></div>
					<p>{item.requester_name}：{item.question}</p>
					{#if ['pending','in_review','delivery_queued'].includes(item.status)}<button type="button" on:click={() => act(item,'cancel')}>撤销此次复核</button>{/if}
					{#each item.versions as version (version.id)}
						<section class="opinion">
							<strong>第 {version.version} 版{version.delivered_at ? ' · 已回传' : ' · 专家私有草稿'}</strong>
							{#if version.delivered_at}
								<p class="description">{version.comparison === 'matched' ? '已人工核对与 ChatGPT 定稿一致' : version.comparison === 'mismatch' ? '已标记传输内容待核对' : '待核实与 ChatGPT 定稿一致'} · {version.clinical_use === 'selected' ? '已记录临床采用范围' : version.clinical_use === 'declined' ? '已记录不采用' : '待医生决定临床采用'}</p>
							{/if}
							<Markdown content={version.body} />
							{#if version.delivered_at}
								<div class="actions"><button type="button" on:click={() => act(item,'match',version)}>与定稿一致</button><button type="button" on:click={() => act(item,'mismatch',version)}>内容需核对</button></div>
								<label>临床采用记录<textarea bind:value={notes[version.id]} rows="2" placeholder="记录采用哪些意见，或不采用的原因"></textarea></label>
								<div class="actions"><button type="button" on:click={() => act(item,'use',version)}>记录采用范围</button><button type="button" on:click={() => act(item,'decline',version)}>记录不采用</button></div>
								{#if version.clinical_note}<p>{version.clinical_note}</p>{/if}
							{/if}
							<details><summary>回传校验信息</summary><small class="digest">SHA256：{version.body_digest}</small></details>
						</section>
					{/each}
				</article>
			{/each}
			{#if !items.length}<p class="description">当前档案还没有提交专家复核。</p>{/if}
		</div>
	</div>
</Modal>

<style>
	.expert-entry{border:1px solid #dbe7df;border-radius:.85rem;background:white;padding:.7rem .9rem;white-space:nowrap;color:#245e4c;font-size:.88rem}.expert-panel{padding:1.5rem;max-height:85vh;overflow:auto;color:#263d33}.heading{display:flex;justify-content:space-between;align-items:center;gap:1rem}h2{font-size:1.35rem;font-weight:650}.description{color:#77877e;font-size:.87rem;line-height:1.65;margin:.65rem 0}form{border:1px solid #dce7df;border-radius:1rem;padding:1rem}label{display:block;font-size:.88rem;margin:.7rem 0}select,textarea{display:block;width:100%;border:1px solid #d1dfd5;border-radius:.65rem;padding:.65rem;margin-top:.4rem;background:white}.check{display:flex;align-items:center;gap:.5rem}.primary{background:#245e4c;color:white;border-radius:.65rem;padding:.65rem 1rem}.primary:disabled{opacity:.5}.review-list article{border-top:1px solid #dce7df;margin-top:1.4rem;padding-top:1rem}.review-list p{margin:.65rem 0}.opinion{border:1px solid #dce7df;border-radius:.8rem;padding:1rem;margin-top:.8rem}.actions{display:flex;gap:.6rem;flex-wrap:wrap;margin:.8rem 0}.actions button,article>button{border:1px solid #d1dfd5;border-radius:.6rem;padding:.4rem .65rem;font-size:.85rem}.digest{word-break:break-all}.error{color:#a24b3d;margin-top:.8rem}small{font-size:.78rem;color:#77877e}@media(max-width:640px){.expert-entry{padding:.6rem;font-size:.8rem}.expert-panel{padding:1rem}}
</style>
