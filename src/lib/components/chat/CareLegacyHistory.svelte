<script lang="ts">
	import { hospitalRequest } from '$lib/apis/hospital';
	import { user } from '$lib/stores';
	import Modal from '$lib/components/common/Modal.svelte';
	import CareLegacyTree from './CareLegacyTree.svelte';
	export let residentId: string;
	let show=false,items:any[]=[],error='',loading=false;
	const names:Record<string,string>={identity:'原始基本资料',current:'当前就诊资料',encounters:'历次就诊',previous_sessions:'原系统历史快照',events:'原始资料与核实记录',reports:'历史报告',creation_provenance:'建档来源',patient_text:'原始描述'};
	async function open() {
		show=true;loading=true;error='';
		try {items=await hospitalRequest(`/care/${residentId}/legacy`);}
		catch(e){error=e instanceof Error?e.message:'历史档案暂不可用';}
		finally{loading=false;}
	}
	async function download(versionId:string) {
		try {
			const response=await fetch(`/api/v1/hospital/care/${residentId}/legacy/${versionId}/original`,{headers:{Authorization:`Bearer ${localStorage.token}`}});
			if(!response.ok)throw new Error('历史原始版本暂不可下载');
			const url=URL.createObjectURL(await response.blob());const link=document.createElement('a');link.href=url;link.download='岐元笔记历史原文.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
		}catch(e){error=e instanceof Error?e.message:'下载未完成';}
	}
</script>

<button type="button" class="entry" on:click={open}>历史档案</button>
<Modal bind:show size="lg">
	<div class="history"><div class="heading"><h2>岐元笔记历史档案</h2><button aria-label="关闭" on:click={()=>show=false}>✕</button></div>
		<p class="description">原始资料、历次分析与核实状态随档案保留。历史草稿不会自动成为已采用方案，新的会话可继续补充和更正。</p>
		{#if loading}<p>正在读取…</p>{/if}{#if error}<p role="alert">{error}</p>{/if}
		{#each items as item(item.id)}
			<article><p class="description">来源：岐元笔记 · 原版本 {item.source_revision} · 更新于 {item.source_updated_at}</p>
				{#each Object.entries(names) as [key,label]}
					{#if item.sections[key] && JSON.stringify(item.sections[key])!=='[]' && JSON.stringify(item.sections[key])!=='{}'}
						<details open={key==='current'}><summary>{label}</summary><CareLegacyTree value={item.sections[key]} labels={item.field_labels ?? {}} /></details>
					{/if}
				{/each}
				{#if $user?.role==='admin'}<details><summary>完整原始版本与迁移校验</summary>{#each item.versions as version}<p class="digest">原版本 {version.source_revision} · SHA256 {version.source_digest}</p><button on:click={()=>download(version.id)}>下载完整原始版本</button>{/each}</details>{/if}
			</article>
		{/each}
		{#if !loading&&!items.length}<p class="description">当前档案没有岐元笔记迁移记录。</p>{/if}
	</div>
</Modal>

<style>
	.entry{border:1px solid #dbe7df;border-radius:.85rem;background:white;padding:.7rem .9rem;white-space:nowrap;color:#245e4c;font-size:.88rem}.history{padding:1.5rem;max-height:85vh;overflow:auto;color:#263d33}.heading{display:flex;justify-content:space-between;align-items:center}h2{font-size:1.35rem;font-weight:650}.description{font-size:.86rem;color:#74867a;line-height:1.65;margin:.8rem 0}details{border-top:1px solid #dce7df;padding:1rem 0}summary{cursor:pointer;font-weight:550}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;font-size:.86rem;line-height:1.75;margin-top:1rem}.digest{font-size:.78rem;overflow-wrap:anywhere;margin:.5rem 0}@media(max-width:640px){.entry{padding:.6rem;font-size:.8rem}.history{padding:1rem}}
</style>
