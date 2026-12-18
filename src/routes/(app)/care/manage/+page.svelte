<script lang="ts">
	import { onMount } from 'svelte';
	import { platformRequest as api } from '$lib/apis/carePlatform';
	import { userSignOut } from '$lib/apis/auths';
	import { APP_NAME, CARE_PRODUCT_VERSION } from '$lib/constants';
	import CareRetainedHistory from '$lib/components/admin/CareRetainedHistory.svelte';
	import CareUsageDashboard from '$lib/components/admin/CareUsageDashboard.svelte';
	let data: any = null;
	let error = '', notice = '', tab = 'overview', busy = false;
	let account: any = null;
	let organization: any = null;
	let query = '', directory: any = null, audit: any[] = [];
	let accountQuery = '';
	const labels: Record<string, string> = { approved: '已审核', pending: '待审核', rejected: '已退回', disabled: '已停用' };
	onMount(() => { void load(); });
	async function load() {
		try { data = await api('/overview'); error = ''; }
		catch (e) { error = e instanceof Error ? e.message : '读取失败'; }
	}
	async function selectTab(value: string) {
		tab = value; notice = ''; error = '';
		try {
			if (tab === 'directory') directory = await api('/directory?q=' + encodeURIComponent(query));
			if (tab === 'audit') audit = await api('/audit');
		} catch (e) { error = e instanceof Error ? e.message : '读取失败'; }
	}
	async function searchDirectory(page = 1) {
		try { directory = await api('/directory?' + new URLSearchParams({ q: query, page: String(page) })); error = ''; }
		catch (e) { error = e instanceof Error ? e.message : '查询失败'; }
	}
	function editAccount(row: any = null) {
		account = row ? { ...row, hospital_ids: [...row.hospital_ids], expert_hospital_ids: [...row.expert_hospital_ids], maintainer_hospital_ids: [...row.maintainer_hospital_ids], decision_note: row.application?.decision_note ?? '' } : {
			id: '', name: '', mobile: '', status: 'pending', decision_note: '', is_platform_admin: false, hospital_ids: [], expert_hospital_ids: [], maintainer_hospital_ids: [] };
		error = ''; notice = '';
	}
	async function saveAccount() {
		busy = true; error = '';
		try {
			const body: any = { revision: data.revision, name: account.name, status: account.status,
				is_platform_admin: account.is_platform_admin, hospital_ids: account.hospital_ids, decision_note: account.decision_note,
				expert_hospital_ids: account.expert_hospital_ids.filter((id: string) => account.hospital_ids.includes(id)),
				maintainer_hospital_ids: account.maintainer_hospital_ids.filter((id: string) => account.hospital_ids.includes(id)) };
			if (account.mobile?.trim()) body.mobile = account.mobile;
			const result = await api('/accounts' + (account.id ? '/' + account.id : ''), account.id ? 'PUT' : 'POST', body);
			account = null;
			if (result.reauthenticate) { await userSignOut().catch(() => {}); localStorage.removeItem('token'); location.href = '/auth'; return; }
			notice = '账号及机构权限已保存。权限变更后，该账号需重新登录。'; await load();
		} catch (e) { error = e instanceof Error ? e.message : '保存失败'; }
		finally { busy = false; }
	}
	async function saveOrganization() {
		busy = true; error = '';
		try {
			await api('/organizations' + (organization.id ? '/' + organization.id : ''), organization.id ? 'PUT' : 'POST',
				{ name: organization.name, revision: data.revision });
			organization = null; notice = '机构已保存。'; await load();
		} catch (e) { error = e instanceof Error ? e.message : '保存失败'; }
		finally { busy = false; }
	}
	$: filteredAccounts = data?.users.filter((row: any) => (row.name + row.mobile_hint + (row.application?.organization ?? '') + (row.source_approval?.organization ?? '')).toLowerCase().includes(accountQuery.toLowerCase())) ?? [];
</script>

<svelte:head><title>平台管理 · {APP_NAME}</title></svelte:head>
<div class="management">
	<header><a href="/care">← 返回客户工作台</a><strong>{APP_NAME} · 平台管理 · {CARE_PRODUCT_VERSION}</strong><a href="/admin/settings">高级系统设置</a><button on:click={load}>刷新</button></header>
	{#if data}
		<p class="scope">平台超级管理员 · 查看全部机构与账号；进入档案后仍按其所属机构使用资料。</p>
		<nav aria-label="平台管理导航">
			{#each [['overview', '总览'], ['organizations', '机构管理'], ['accounts', '账号审核与权限'], ['directory', '全部档案'], ['usage', '用量与成本'], ['retained', '受限历史存档'], ['audit', '操作记录']] as [id, label]}
				<button class:active={tab === id} on:click={() => selectTab(id)}>{label}</button>
			{/each}
		</nav>
	{/if}
	{#if error}<p role="alert" class="error">{error}</p>{/if}
	{#if notice}<p role="status" class="notice">{notice}</p>{/if}
	{#if !data && !error}<p>正在读取平台信息…</p>{/if}
	{#if data && tab === 'usage'}<section><CareUsageDashboard organizations={data.organizations} /></section>{/if}
	{#if data && tab === 'overview'}
		<div class="metrics">{#each [['机构', data.totals.organizations], ['账号', data.totals.users], ['待审核', data.totals.pending], ['档案（含回收站）', data.totals.archives]] as [label, value]}
			<div><span>{label}</span><strong>{value}</strong></div>{/each}</div>
		<section><h1>验收与管理入口</h1><p>从机构进入共享工作台，检查采集、对话、分析与方案、专家复核、历史档案和回收站。账号审核、机构分配及平台权限在本页集中管理。</p>
			<p>未归属机构的档案：<strong>{data.unassigned_archives}</strong> 份</p>
			<div class="rows">{#each data.organizations as item}<div class="row"><div><strong>{item.name}</strong><small>{item.active_archives} 份在用档案 · 共 {item.archives} 份 · {item.members} 位成员</small></div><a class="button" href={'/care?hospital=' + item.id}>进入机构</a></div>{/each}</div>
		</section>
	{:else if data && tab === 'organizations'}
		<section><div class="heading"><h1>机构管理</h1><button on:click={() => organization = { id: '', name: '' }}>新建机构</button></div>
			{#each data.organizations as item}<div class="row"><div><strong>{item.name}</strong><small>档案 {item.archives} · 成员 {item.members}</small></div><button on:click={() => organization = { ...item }}>编辑名称</button></div>{/each}
		</section>
	{:else if data && tab === 'accounts'}
		<section><div class="heading"><h1>账号审核与权限</h1><button on:click={() => editAccount()}>新建账号</button></div>
			<input aria-label="搜索账号" placeholder="搜索姓名、手机号尾号或申请机构" bind:value={accountQuery} />
			{#each filteredAccounts as item}<div class="row"><div><strong>{item.name} <span class="badge">{item.is_platform_admin ? '平台超级管理员' : labels[item.status]}</span></strong><small>{item.mobile_hint || '未绑定手机号'}</small>{#if item.application}<small>申请：{item.application.organization} · {item.application.department}</small>{/if}<small>{item.is_platform_admin ? '全部机构' : item.hospital_ids.map((id: string) => data.organizations.find((o: any) => o.id === id)?.name).join('、') || '待分配机构'}</small></div><button on:click={() => editAccount(item)}>{item.status === 'pending' ? '审核与分配' : '编辑权限'}</button></div>{/each}
		</section>
	{:else if data && tab === 'directory'}
		<section><h1>全部机构档案</h1><form class="search" on:submit|preventDefault={() => searchDirectory()}><input aria-label="搜索全部档案" placeholder="姓名、编号或机构" bind:value={query} /><button>搜索</button></form>
			{#if directory}<p>共 {directory.total} 份，包含回收站记录</p>{#each directory.items as item}<div class="row"><div><strong>{item.name} {item.deleted ? '（回收站）' : ''}</strong><small>{item.number} · 所属机构：{item.hospital_name}</small></div><a class="button" href={'/care?hospital=' + item.hospital_id + (item.deleted ? '&recycle=1' : '&resident=' + item.id)}>{item.deleted ? '进入机构回收站' : '打开档案'}</a></div>{/each}<div class="heading"><button disabled={directory.page <= 1} on:click={() => searchDirectory(directory.page - 1)}>上一页</button><span>第 {directory.page} 页</span><button disabled={directory.page * 40 >= directory.total} on:click={() => searchDirectory(directory.page + 1)}>下一页</button></div>{/if}
		</section>
	{:else if data && tab === 'retained'}
		<CareRetainedHistory />
	{:else if data && tab === 'audit'}
		<section><h1>最近的管理操作</h1>{#if !audit.length}<p>暂无操作记录</p>{/if}{#each audit as item}<details><summary>{new Date(item.created_at * 1000).toLocaleString('zh-CN')} · {item.action} · 版本 {item.revision}</summary><pre>{JSON.stringify(item.details, null, 2)}</pre><small>操作者：{data.users.find((u: any) => u.id === item.actor_id)?.name ?? item.actor_id}</small></details>{/each}</section>
	{/if}
	{#if account || organization}<div class="shade"><div class="editor" role="dialog" aria-modal="true" aria-label={account ? '编辑账号权限' : '编辑机构'}>
		{#if account}<h2>{account.id ? '编辑账号与权限' : '新建账号'}</h2><form on:submit|preventDefault={saveAccount}>
			<label>姓名<input bind:value={account.name} required maxlength="100" /></label>
			{#if !account.id || !account.mobile_hint}<label>手机号<input type="tel" bind:value={account.mobile} required={!account.id} pattern={'1[3-9][0-9]{9}'} /></label>{#if account.id}<p>仅在已核对本人身份后补充手机号，不会按姓名合并账号。</p>{/if}{:else}<p>{account.mobile_hint}</p>{/if}{#if account.application}<p>申请机构：{account.application.organization}；科室或岗位：{account.application.department}</p>{/if}
			{#if account.source_approval}<p>原平台授权：{account.source_approval.original_decision === 'approved' ? '已通过专业审核' : labels[account.source_approval.original_decision] ?? account.source_approval.original_decision}；原机构：{account.source_approval.organization || '未记录'}。机构访问范围仍以本次明确分配为准。</p>{/if}
			<label>审核状态<select bind:value={account.status}><option value="pending">待审核</option><option value="approved">审核通过 / 启用</option><option value="rejected">退回申请</option><option value="disabled">停用</option></select></label>
			<label>审核说明<textarea rows="3" bind:value={account.decision_note} maxlength="1000"></textarea></label>
			<label class="check"><input type="checkbox" bind:checked={account.is_platform_admin} />平台超级管理员（可访问全部机构及管理账号）</label>
			<fieldset><legend>所属机构（可多选）</legend>{#each data.organizations.filter((o: any) => o.active) as item}<label class="check"><input type="checkbox" value={item.id} bind:group={account.hospital_ids} />{item.name}</label>{/each}</fieldset>
			{#if account.hospital_ids.length}<fieldset><legend>机构内的附加权限</legend>{#each data.organizations.filter((o: any) => account.hospital_ids.includes(o.id)) as item}<strong>{item.name}</strong><label class="check"><input type="checkbox" value={item.id} bind:group={account.expert_hospital_ids} />接收专家复核</label><label class="check"><input type="checkbox" value={item.id} bind:group={account.maintainer_hospital_ids} />确认发布机构经验</label>{/each}</fieldset>{/if}
			<p>普通账号审核通过前须选择机构。保存权限后，原登录会话将失效。</p>
			{#if error}<p role="alert" class="error">{error}</p>{/if}<div class="heading"><button type="button" disabled={busy} on:click={() => account = null}>取消</button><button class="primary" disabled={busy}>{busy ? '保存中…' : '保存账号与权限'}</button></div>
		</form>{:else}<h2>{organization.id ? '编辑机构名称' : '新建机构'}</h2><form on:submit|preventDefault={saveOrganization}><label>机构名称<input bind:value={organization.name} required maxlength="100" /></label>{#if error}<p role="alert" class="error">{error}</p>{/if}<div class="heading"><button type="button" disabled={busy} on:click={() => organization = null}>取消</button><button class="primary" disabled={busy}>保存机构</button></div></form>{/if}
	</div></div>{/if}
</div>

<style>
	.management{position:fixed;inset:0;width:100%;height:100dvh;overflow:auto;background:#f5f8f6;color:#17332b;padding:24px;box-sizing:border-box}header,.heading,.row,.search{display:flex;align-items:center;justify-content:space-between;gap:16px}header{max-width:1200px;margin:auto;padding-bottom:20px;border-bottom:1px solid #dce7e0;flex-wrap:wrap}header a{color:#28614f}.scope,nav,section,.metrics,.error,.notice{max-width:1200px;margin:20px auto}nav{display:flex;gap:8px;flex-wrap:wrap}button,.button{border:1px solid #cbdcd2;border-radius:10px;padding:10px 14px;background:white;color:#245746;cursor:pointer;text-align:center}button.active,.primary{background:#245f4e;color:white}button:disabled{opacity:.45;cursor:default}section,.editor{background:white;border:1px solid #e0e9e3;border-radius:18px;padding:24px}h1,h2{font-size:22px;font-weight:650;margin:0 0 16px}.row{padding:18px 0;border-bottom:1px solid #edf1ee}.row div{min-width:0;overflow-wrap:anywhere}small{display:block;font-size:13px;color:#60766b;margin-top:6px}.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}.metrics div{padding:20px;background:white;border-radius:14px}.metrics strong{display:block;font-size:30px}.metrics span{font-size:14px}input:not([type=checkbox]),select,textarea{border:1px solid #cbdcd2;border-radius:9px;width:100%;padding:10px;box-sizing:border-box;background:white}textarea{resize:vertical;line-height:1.5}label{display:block;margin:16px 0}label input,label select,label textarea{margin-top:7px}.check{display:flex;align-items:center;gap:10px}.check input{margin:0;width:16px;height:16px}.badge{font-size:12px;background:#eaf2ed;padding:4px 7px;border-radius:6px}.error{color:#9b3026}.notice{background:#e4f1e9;padding:12px;border-radius:10px}.shade{position:fixed;inset:0;background:#11271d66;display:flex;align-items:center;justify-content:center;padding:16px;z-index:100}.editor{width:580px;max-height:90dvh;overflow:auto;margin:0}fieldset{border:1px solid #dce7e0;border-radius:8px;padding:12px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}details{padding:14px 0;border-bottom:1px solid #e0e9e3}p{line-height:1.7}.search{margin-bottom:16px}.search input{flex:1;min-width:0}.row button,.row .button{flex-shrink:0}
	@media(max-width:640px){.management{padding:14px}.metrics{grid-template-columns:repeat(2,1fr)}section,.editor{padding:16px}header{font-size:14px}.row{align-items:flex-start;gap:8px}.row button,.row .button{font-size:12px;padding:8px}.scope{font-size:13px}nav button{font-size:13px;padding:9px}.heading{flex-wrap:wrap}}
</style>
