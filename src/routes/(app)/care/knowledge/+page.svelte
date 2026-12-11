<script lang="ts">
 import { onMount } from 'svelte';
 import { page } from '$app/stores';
 import { hospitalRequest } from '$lib/apis/hospital';
 import CareLegacyDocument from '$lib/components/chat/CareLegacyDocument.svelte';
 let query='', data:any=null, detail:any=null, error='', busy=false;
 $: hospital=$page.url.searchParams.get('hospital') ?? '';
 async function search(pageNumber=1){try{data=await hospitalRequest('/source-knowledge?'+new URLSearchParams({q:query,page:String(pageNumber)}));error='';}catch(e){error=String(e);}}
 async function read(item:any){busy=true;error='';try{
  let text='',offset=0;
  for(let calls=0;calls<100;calls++){
   const part:any=await hospitalRequest('/source-knowledge/'+encodeURIComponent(item.id)+'?'+new URLSearchParams({sha256:item.sha256,offset:String(offset),limit:'20000'}));
   text+=part.content;if(part.complete){detail=JSON.parse(text);return;}offset=part.next_offset;
  }
  throw new Error('此资料较长，请分段查看原始版本');
 }catch(e){error=String(e);}finally{busy=false;}}
 onMount(()=>{void search();});
</script>
<svelte:head><title>知识资料库 · 岐元中医智能体</title></svelte:head>
<main>
 <header><a href={'/care?hospital='+hospital}>← 返回工作台</a><h1>知识资料库</h1></header>
 <p>保留原系统已发布、允许专业人员查阅的知识版本。知识资料供诊疗参考，应用时仍需结合当前档案与适用条件。</p>
 {#if error}<p role="alert">{error}</p>{/if}
 <form on:submit|preventDefault={()=>search()}><input aria-label="查找知识资料" placeholder="输入主题或标题" bind:value={query}/><button>搜索</button></form>
 {#if data}<small>共 {data.total} 条</small>{#each data.items as item}<article><div><h2>{item.title}</h2><p>{item.summary}</p><small>原更新时间：{item.updated_at}</small></div><button disabled={busy} on:click={()=>read(item)}>查看原文</button></article>{/each}
 <nav><button disabled={data.page<=1} on:click={()=>search(data.page-1)}>上一页</button><span>第 {data.page} 页</span><button disabled={data.page*20>=data.total} on:click={()=>search(data.page+1)}>下一页</button></nav>{/if}
</main>
{#if detail}<div class="shade"><div class="reader-dialog" role="dialog" aria-modal="true" aria-label="知识原文"><header><h2>{detail.title}</h2><button on:click={()=>detail=null}>关闭</button></header><p>{detail.boundary}</p><small>原更新时间：{detail.source_updated_at} · 版本：{detail.version_id}</small>{#each detail.blocks as block}<CareLegacyDocument value={block.content} label={block.name}/>{/each}</div></div>{/if}
<style>
 main{position:fixed;inset:0;overflow:auto;background:#f5f8f6;padding:28px;color:#17332b}main>*{max-width:1100px;margin:16px auto}header,form,article,nav{display:flex;align-items:center;justify-content:space-between;gap:20px}h1{font-size:24px;font-weight:650}h2{font-size:18px;font-weight:650}p{line-height:1.8}input{flex:1;min-width:0;background:white;border:1px solid #cbdcd2;border-radius:10px;padding:12px}button{background:white;border:1px solid #cbdcd2;border-radius:10px;padding:10px 14px;color:#245746;cursor:pointer;flex-shrink:0}button:disabled{opacity:.4;cursor:default}article{padding:22px;background:white;border:1px solid #e0e9e3;border-radius:14px;align-items:flex-start}article div{min-width:0}small{font-size:13px;color:#60766b}.shade{position:fixed;inset:0;background:#11271d66;display:flex;align-items:center;justify-content:center;padding:18px;z-index:110}.shade .reader-dialog{background:white;border-radius:18px;padding:26px;width:min(1000px,100%);max-height:92dvh;overflow:auto}[role=alert]{color:#9b3026}@media(max-width:640px){main{padding:16px}header{flex-wrap:wrap}article{padding:16px;gap:8px}.shade{padding:6px}.shade .reader-dialog{padding:18px}}
 main > small{display:block}
</style>
