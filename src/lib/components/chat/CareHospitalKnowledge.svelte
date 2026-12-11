<script lang="ts">
	import { createEventDispatcher, onMount } from 'svelte';
	import { readHospitalKnowledge, proposeHospitalKnowledge, changeHospitalKnowledge,
		hospitalRequest, type HospitalKnowledge } from '$lib/apis/hospital';
	export let hospitalId: string;
	const dispatch = createEventDispatcher<{ close: void }>();
	let entries: HospitalKnowledge[] = [];
	let canPublish = false;
	let title = '', body = '', conditions = '', kind = 'instruction', error = '', notice = '';
	let saving = false;
	let editing: HospitalKnowledge | null = null;
	let histories: Record<string, any[]> = {};
	async function load() {
		try { const result = await readHospitalKnowledge(hospitalId); entries = result.items; canPublish = result.can_publish; }
		catch (e) { error = e instanceof Error ? e.message : '无法读取医院经验'; }
	}
	onMount(() => { void load(); });
	async function save() {
		if (saving) return;
		saving = true; error = ''; notice = '';
		try {
			if (editing) await hospitalRequest(`/workspaces/${hospitalId}/knowledge/${editing.id}`, 'PUT', {
				title, body, conditions, kind, sources: editing.sources, expected_revision: editing.revision
			});
			else await proposeHospitalKnowledge(hospitalId, { title, body, conditions, kind });
			editing = null;
			title = ''; body = ''; conditions = ''; notice = '已保存候选，确认本院适用范围后可供后续会话使用。'; await load();
		} catch (e) { error = e instanceof Error ? e.message : '保存失败'; }
		finally { saving = false; }
	}
	function edit(entry: HospitalKnowledge, previous?: any) {
		const version = previous ?? entry;
		editing = {...entry, sources: version.sources ?? []};
		title = version.title; body = version.body; conditions = version.conditions; kind = version.kind;
		notice = '修改保存为候选，知识维护人员确认后供本院后续会话使用。';
	}
	async function history(entry: HospitalKnowledge) {
		try { histories = {...histories, [entry.id]: await hospitalRequest<any[]>(`/workspaces/${hospitalId}/knowledge/${entry.id}/versions`)}; }
		catch(e) { error = e instanceof Error ? e.message : '版本记录暂不可用'; }
	}
	async function change(entry: HospitalKnowledge, action: 'publish' | 'retire') {
		if (saving) return;
		saving = true; error = '';
		try { await changeHospitalKnowledge(hospitalId, entry, action); await load(); notice = action === 'publish' ? '本院后续会话将使用这版经验。' : '已停用，后续会话不再加载这条经验。'; }
		catch (e) { error = e instanceof Error ? e.message : '操作失败'; }
		finally { saving = false; }
	}
</script>

<section class="hospital-knowledge">
	<div class="heading">
		<h2>医院说明与经验</h2>
		<button type="button" class="close-button" aria-label="关闭" on:click={() => dispatch('close')}>×</button>
	</div>
	<a href={'/care/knowledge?hospital='+encodeURIComponent(hospitalId)}>查阅知识资料库 →</a>
	<p class="hint">供本院共享使用。保留适用条件和来源，个别客户的情况仍留在对应档案。</p>
	{#if error}<p role="alert">{error}</p>{/if}
	{#if notice}<p role="status">{notice}</p>{/if}
	<form on:submit|preventDefault={save}>
		<label>标题<input required maxlength="160" bind:value={title} /></label>
		<label>内容<textarea required rows="4" maxlength="16000" bind:value={body}></textarea></label>
		<div class="fields">
			<label>类型<select bind:value={kind}><option value="instruction">本院工作要求</option><option value="clinical">临床经验</option><option value="reference">参考资料</option></select></label>
			<label>适用条件<input maxlength="2000" bind:value={conditions} placeholder="例如适用人群、场景与例外" /></label>
		</div>
		<button type="submit" disabled={saving || !title.trim() || !body.trim()}>{editing ? '保存修订候选' : '保存候选'}</button>
		{#if editing}<button type="button" on:click={()=>{editing=null; title=''; body=''; conditions='';}}>取消修订</button>{/if}
	</form>
	<div class="entries">
		{#each entries as entry (entry.id)}
			<article>
				<div class="entry-heading"><h3>{entry.title}</h3><span>{entry.status === 'active' ? '本院生效' : entry.status === 'retired' ? '已停用' : '待确认'} · 第{entry.revision}版</span></div>
				<p class="body">{entry.body}</p>
				{#if entry.conditions}<p class="hint">适用条件：{entry.conditions}</p>{/if}
				<small>记录者：{entry.author_name}</small>
				{#if canPublish}<div class="actions">
					<button type="button" disabled={saving} on:click={()=>edit(entry)}>修订</button>
					{#if entry.status !== 'active'}<button type="button" disabled={saving} on:click={() => change(entry, 'publish')}>确认本院适用并生效</button>
					{:else}<button type="button" disabled={saving} on:click={() => change(entry, 'retire')}>停用此版本</button>{/if}
				</div>{/if}
				<details><summary on:click={()=>history(entry)}>历史版本</summary>{#each histories[entry.id] ?? [] as previous}
					<div class="previous"><small>第 {previous.revision} 版</small><p class="body">{previous.document.body}</p>
					{#if canPublish}<button type="button" on:click={()=>edit(entry,previous.document)}>以此版修订</button>{/if}</div>
				{/each}</details>
			</article>
		{:else}<p class="hint">还没有本院共享经验。</p>{/each}
	</div>
</section>

<style>
	.hospital-knowledge{padding:1.5rem 1.5rem 2rem;color:#223d34;max-height:80vh;overflow:auto}.heading{display:flex;align-items:center;justify-content:space-between;gap:1rem;margin-bottom:.6rem}h2{font-size:1.3rem;font-weight:650;margin-bottom:0}.close-button{padding:.25rem .6rem;font-size:1.15rem;line-height:1}.hint,small{color:#6b7f76;font-size:.9rem}.hint{margin-bottom:1rem}form{display:grid;gap:.8rem;margin:1rem 0 1.5rem}label{display:grid;gap:.35rem;font-size:.95rem}input,textarea,select{border:1px solid #cddbd4;border-radius:.7rem;padding:.65rem;background:white;color:#203b32;width:100%}.fields{display:grid;grid-template-columns:1fr 2fr;gap:.8rem}button{border:1px solid #b9cfc3;border-radius:.7rem;padding:.6rem .9rem;background:#edf4ef;color:#235846}button:disabled{opacity:.5}article{padding:1rem 0;border-top:1px solid #e2ebe5}.entry-heading{display:flex;gap:.8rem;align-items:baseline;justify-content:space-between}.entry-heading h3{font-weight:650}.entry-heading span{font-size:.8rem;color:#6b7f76}.body{white-space:pre-wrap;margin:.6rem 0}.actions{margin-top:.8rem}@media(max-width:600px){.fields{grid-template-columns:1fr}.entry-heading{display:block}}
</style>
