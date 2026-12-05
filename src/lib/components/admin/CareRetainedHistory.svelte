<script lang="ts">
 import { onMount } from 'svelte';
 import { platformRequest as api } from '$lib/apis/carePlatform';
 import { WEBUI_API_BASE_URL } from '$lib/constants';
 import CareLegacyDocument from '$lib/components/chat/CareLegacyDocument.svelte';
 let status:any=null, list:any=null, selected:any=null, query='', error='', busy=false, documentId='';
 const base='/retained-history';
 onMount(async()=>{try{status=await api(base+'/status');if(status.installed)await search();}catch(e){error=String(e);}});
 async function search(page=1){try{list=await api(base+'/cases?'+new URLSearchParams({q:query,page:String(page)}));error='';}catch(e){error=String(e);}}
 async function open(id:string){busy=true;try{selected=await api(base+'/cases/'+encodeURIComponent(id));documentId=selected.documents[0]?.id ?? '';error='';}catch(e){error=String(e);}finally{busy=false;}}
 async function download(path:string,filename:string){
  try{const response=await fetch(WEBUI_API_BASE_URL+'/care-platform'+base+path,{cache:'no-store',headers:{Authorization:'Bearer '+localStorage.token}});
   if(!response.ok)throw new Error('原件暂不可用');const url=URL.createObjectURL(await response.blob());
   const link=document.createElement('a');link.href=url;link.download=filename;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }catch(e){error=String(e);}
 }
 $: document=selected?.documents.find((item:any)=>item.id===documentId);
</script>

<section class="retained">
 <h1>受限历史存档</h1>
 <p>仅平台超级管理员可查看。这里保留原始资料、历史诊断与方案；机构归属需另行确认，不会自动加入任何医院。</p>
 {#if error}<p role="alert">{error}</p>{/if}
 {#if status?.installed}
  <small>来源快照：{status.manifest.captured_at} · 档案 {status.counts.tcm_cases ?? 0} 份 · 原文件 {status.files} 份</small>
  {#if status.missing_files}<p>来源中有 {status.missing_files} 个文件引用不可用，已保留引用及缺失状态。</p>{/if}
  <form on:submit|preventDefault={()=>search()}><input aria-label="查找受限历史档案" placeholder="姓名或原档案标识" bind:value={query}/><button>搜索</button></form>
  {#if list}<p>待核对归属 {list.total} 份；另有 {list.already_migrated ?? 0} 份已迁入机构，可从客户工作台查看。</p>{#each list.items as item}<div class="row"><div><strong>{item.name}</strong><small>{item.updated_at} · {item.id}</small></div><button disabled={busy} on:click={()=>open(item.id)}>查看</button></div>{/each}
   <div class="pager"><button disabled={list.page<=1} on:click={()=>search(list.page-1)}>上一页</button><span>第 {list.page} 页</span><button disabled={list.page*30>=list.total} on:click={()=>search(list.page+1)}>下一页</button></div>
  {/if}
 {:else if status}<p>历史存档正在准备，迁移完成后可在这里查看。</p>{/if}
</section>
{#if selected}<div class="shade"><section class="reader" role="dialog" aria-modal="true" aria-label="历史档案详情">
 <header><div><h2>{selected.name}</h2><small>原更新时间：{selected.source_updated_at}</small></div><button on:click={()=>selected=null}>关闭</button></header>
 <p>{selected.boundary}</p>
 <label>查看内容<select bind:value={documentId}><option value="">原始采集资料</option>{#each selected.documents as item}<option value={item.id}>{item.title} · {item.encounter_number ? '第'+item.encounter_number+'次' : '原记录'} · {item.created_at ?? ''}</option>{/each}</select></label>
 {#if document}<CareLegacyDocument value={document.content} kind={document.kind} navigation={true}/>{:else}<CareLegacyDocument value={selected.intake} label="原始采集资料" navigation={true}/>{/if}
 {#if selected.files.length}<h3>原始文件</h3>{#each selected.files as file}<div class="row"><span>{file.filename}</span><button disabled={!file.available} on:click={()=>download('/cases/'+encodeURIComponent(selected.id)+'/files/'+encodeURIComponent(file.id),file.filename)}>{file.available?'下载原件':'来源不可用'}</button></div>{/each}{/if}
 <button on:click={()=>download('/cases/'+encodeURIComponent(selected.id)+'/original','retained-'+selected.id+'.json')}>导出该档案原始记录</button>
</section></div>{/if}

<style>
 .retained{max-width:1200px;margin:20px auto;background:white;border:1px solid #e0e9e3;border-radius:18px;padding:24px}h1,h2{font-size:22px;font-weight:650;margin:0 0 16px}h3{margin-top:24px;font-weight:650}p{line-height:1.8;margin:12px 0}small{display:block;color:#60766b;font-size:13px;overflow-wrap:anywhere}button{background:white;border:1px solid #cbdcd2;border-radius:9px;padding:10px 14px;color:#245746;cursor:pointer;flex-shrink:0}button:disabled{opacity:.4;cursor:default}.row,header,.pager,form{display:flex;align-items:center;justify-content:space-between;gap:12px}.row{padding:16px 0;border-bottom:1px solid #edf1ee}.row div{min-width:0}.pager{margin-top:18px}form{margin-top:20px}input,select{border:1px solid #cbdcd2;border-radius:9px;padding:12px;flex:1;min-width:0;background:white}select{display:block;width:100%;margin:10px 0 20px}.shade{position:fixed;inset:0;background:#11271d66;display:flex;align-items:center;justify-content:center;padding:20px;z-index:110}.reader{width:min(1000px,100%);max-height:90dvh;overflow:auto;background:white;border-radius:18px;padding:26px;color:#17332b}header{align-items:flex-start;margin-bottom:16px}[role=alert]{color:#9b3026}@media(max-width:640px){.retained,.reader{padding:16px}.shade{padding:8px}.row{align-items:flex-start}}
</style>
