<script lang="ts">
	import Markdown from '$lib/components/chat/Messages/Markdown.svelte';
	export let value: any;
	export let label='';
	export let path='';
	export let depth=0;
	export let labels: Record<string,string>={};
	let expanded=depth<2;
	const names:Record<string,string>={intake:'问诊资料',profile:'基本资料',name:'姓名',sex:'性别',gender:'性别',birth_date:'出生日期',calendar_type:'出生历法',current_residence:'常居地',birthplace:'出生地',birth_time:'出生时间',chief_complaints:'主诉',chief_complaint:'主诉',assessment:'分析与补问',clinical_state:'临床资料与判断',clinician_review:'医生修订与方案',constitution_baseline:'体质资料',workflow:'就诊记录',care_plans:'康养与治疗方案',diagnosis_confirmations:'诊断确认',reasoning_models:'诊断与鉴别',questions:'补问',responses:'回答',answers:'回答',content:'正文',body:'正文',text:'原文',reply:'回复',status:'状态',source:'资料来源',created_at:'记录时间',updated_at:'更新时间',occurred_at:'发生时间',review_status:'核实状态',review_note:'核实说明',reviewed_at:'核实时间',encounter_number:'就诊次序',encounter_type:'就诊类型',started_at:'开始时间',closed_at:'结束时间',current_manifestations:'当前表现',past_conditions:'既往情况',current:'当前资料',value:'记录值',reason:'说明',state:'记录状态',author_name:'记录者',author:'记录者',summary:'原有概要',initial_health_profile:'原有健康分析',initial_health_portrait:'原有健康分析',focus_areas:'重点关注',followup_plan:'随访安排',wellness_items:'康养项目',herbal_items:'中药辅助',treatment_order_items:'治疗辅助',document_doctor_snapshot:'医生修订正文',document_ai_snapshot:'原有模型正文',diagnosis_doctor_snapshot:'医生诊断修订',diagnosis_ai_snapshot:'原有诊断分析',observations:'观察记录',facts:'原有事实条目',important_unknowns:'待了解事项',active_problems:'重点问题',decision:'原有判断',quality:'资料质量'};
	$: entries=Array.isArray(value)?value.map((item,index)=>[String(index),item]):value&&typeof value==='object'?Object.entries(value):[];
	const present=(item:any)=>item!==null&&item!==''&&item!==undefined&&JSON.stringify(item)!=='[]'&&JSON.stringify(item)!=='{}';
	const title=(key:string)=>labels[path?path+'.'+key:key]??labels[key]??names[key]??key;
</script>

{#if value!==null && typeof value==='object'}
	{#if label}<details bind:open={expanded}><summary>{label}</summary>{#if expanded}<div class="nested">{#each entries as [key,item]}{#if present(item)}<svelte:self value={item} label={Array.isArray(value)?`第 ${Number(key)+1} 项`:title(key)} path={path?path+'.'+key:key} depth={depth+1} {labels} />{/if}{/each}</div>{/if}</details>
	{:else}{#each entries as [key,item]}{#if present(item)}<svelte:self value={item} label={title(key)} path={key} depth={depth+1} {labels} />{/if}{/each}{/if}
{:else if present(value)}
	<div class="leaf">{#if label}<strong>{label}</strong>{/if}<div><Markdown content={typeof value==='string'?value:String(value)} /></div></div>
{/if}

<style>
	details{padding:.5rem 0;border-top:1px solid #edf2ee}summary{cursor:pointer;font-weight:550;font-size:.9rem}.nested{padding:.5rem 0 .2rem .8rem}.leaf{font-size:.88rem;line-height:1.75;margin:.7rem 0;overflow-wrap:anywhere}.leaf strong{font-size:.8rem;color:#75867c;display:block;font-weight:500;margin-bottom:.2rem}
</style>
