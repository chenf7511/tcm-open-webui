<script lang="ts">
	import { page } from '$app/stores';
	import { user } from '$lib/stores';
	import { APP_NAME } from '$lib/constants';
	let busy = false, error = '';
	const labels: Record<string,string> = {'expert:read':'读取明确分配给您的复核资料与原件', 'expert:write':'保存您的意见草稿', 'expert:push':'在您明确要求时回传所选版本', 'expert:confirm':'在您明确要求时回传所选版本，并保持连接（兼容原正式连接）', offline_access:'保持连接，以便稍后继续处理'};
	$: parameters = Object.fromEntries($page.url.searchParams.entries());
	$: scopes = (parameters.scope ?? '').split(' ').filter(Boolean);
	async function confirm(approved: boolean) {
		busy=true; error='';
		try {
			const response=await fetch('/expert-review/oauth/consent', {method:'POST', headers:{'Content-Type':'application/json', Authorization:`Bearer ${localStorage.token}`},body:JSON.stringify({parameters,approved})});
			let result: any = {};
			try { result = await response.json(); } catch { throw new Error('服务响应异常，请稍后重试'); }
			if(!response.ok) throw new Error(typeof result.detail==='string'?result.detail:'连接未完成');
			window.location.assign(result.redirect);
		} catch(e) { error=e instanceof Error?e.message:'连接未完成'; }
		finally { busy=false; }
	}
</script>

<svelte:head><title>连接专家复核 · {APP_NAME}</title></svelte:head>
<div class="expert-connect">
	<section>
		<div class="mark">岐</div><h1>连接专家复核</h1>
		<p>当前登录：{$user?.name}。连接后，ChatGPT 可处理医院明确提交给您的复核请求。</p>
		<ul>{#each scopes as scope}<li>{labels[scope] ?? scope}</li>{/each}</ul>
		<p>医院成员与档案权限在每次读取时检查。保存草稿不会回传；您明确要求推送的版本才会进入原档案，随后由医院医生决定采用。</p>
		{#if error}<p role="alert" class="error">{error}</p>{/if}
		<div class="actions"><button disabled={busy} on:click={()=>confirm(false)}>取消</button><button class="primary" disabled={busy} on:click={()=>confirm(true)}>{busy?'正在连接…':'同意连接'}</button></div>
	</section>
</div>

<style>
	.expert-connect{min-height:100vh;display:grid;place-items:center;background:#f4f8f5;padding:1.5rem;color:#243f33}section{max-width:36rem;background:white;border:1px solid #dfebe3;border-radius:1.5rem;padding:2rem}.mark{display:grid;place-items:center;width:3rem;height:3rem;border-radius:1rem;background:#245e4c;color:white;font-size:1.4rem}h1{font-size:1.6rem;font-weight:650;margin:1.1rem 0}p,li{font-size:.95rem;line-height:1.8}p{margin:1rem 0}ul{list-style:disc;padding-left:1.2rem}.actions{display:flex;justify-content:flex-end;gap:.8rem;margin-top:1.5rem}button{border:1px solid #d1dfd5;border-radius:.7rem;padding:.65rem 1.2rem}.primary{background:#245e4c;color:white}.error{color:#a24b3d}button:disabled{opacity:.5}
</style>
