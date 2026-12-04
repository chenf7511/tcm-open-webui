<script lang="ts">
	import { browser } from '$app/environment';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { onDestroy, onMount, tick } from 'svelte';
	import { v4 as uuidv4 } from 'uuid';
	import Chat from '$lib/components/chat/Chat.svelte';
	import CareCompanion from '$lib/components/chat/CareCompanion.svelte';
	import CareTeamTasks from '$lib/components/chat/CareTeamTasks.svelte';
	import CareHospitalKnowledge from '$lib/components/chat/CareHospitalKnowledge.svelte';
	import CareQueueStatus from '$lib/components/chat/CareQueueStatus.svelte';
	import CareExpertReview from '$lib/components/chat/CareExpertReview.svelte';
	import CareLegacyHistory from '$lib/components/chat/CareLegacyHistory.svelte';
	import { startCareConversation } from '$lib/apis/customerCare';
	import Modal from '$lib/components/common/Modal.svelte';
	import { models, user, showSettings } from '$lib/stores';
	import { APP_NAME, CARE_PRODUCT_VERSION } from '$lib/constants';
	import { platformRequest } from '$lib/apis/carePlatform';
	import { userSignOut } from '$lib/apis/auths';
	let platformAdmin = false;
	$: currentOrganization = hospitals.find(item => item.id === (selected?.hospital_id || activeHospital));
	async function switchAccount() {
		try { await userSignOut(); } finally { localStorage.removeItem('token'); location.href = '/auth'; }
	}
	import {
		searchResidents,
		listHospitalWorkspaces,
		type HospitalWorkspace,
		readResident,
		openOrCreateResident,
		saveResidentSummary,
		saveResidentFeedback,
		recycleResident,
		readRecycleBin,
		permanentlyDeleteResident,
		emptyRecycleBin,
		type Resident,
		type ResidentDetail
	} from '$lib/apis/hospital';

	let residents: Resident[] = [];
	let hospitals: HospitalWorkspace[] = [];
	let activeHospital = '';
	let showHospitalKnowledge = false;
	let hospitalReady = false;
	let directoryPoll: ReturnType<typeof setInterval>;
	let selected: ResidentDetail | null = null;
	let query = '';
	let listError = '';
	let detailError = '';
	let notice = '';
	let loadingDirectory = true;
	let loadingDetail = false;
	let directoryEpoch = 0;
	let detailEpoch = 0;
	let searchTimer: ReturnType<typeof setTimeout>;
	let selectionLoaded = '';
	let mobileDirectory = false;
	let showCreate = false;
	let showRecord = false;
	let showTrash = false;
	let trash: Resident[] = [];
	let trashLoading = false;
	let trashError = '';
	let trashSnapshot = '';
	let trashNotice = '';
	let purgeTarget: {
		record: Resident | null;
		snapshot: string;
		count: number;
		requestId: string;
	} | null = null;
	let purgeAcknowledged = false;
	let purgePhrase = '';
	let purging = false;
	let purgeError = '';
	let recycleTarget: Resident | null = null;
	let recycleRestore = false;
	let recycleReason = '';
	let recycleError = '';
	let recycling = false;
	let name = '';
	let number = '';
	let candidates: Resident[] = [];
	let createError = '';
	let recordError = '';
	let creating = false;
	let saving = false;
	let summary = '';
	let feedback = '';
	let recordView: 'summary' | 'feedback' = 'summary';
	let searchInput: HTMLInputElement;
	let nameInput: HTMLInputElement;
	const dateFormatter = new Intl.DateTimeFormat('zh-CN', {
		dateStyle: 'medium',
		timeStyle: 'short'
	});

	$: selectedId = $page.url.searchParams.get('resident') ?? '';
	$: urlHospital = $page.url.searchParams.get('hospital') ?? '';
	$: if (browser && hospitalReady && urlHospital && urlHospital !== activeHospital) {
		void followHospitalHistory(urlHospital);
	}
	$: if (browser && hospitalReady && selectedId !== selectionLoaded) {
		selectionLoaded = selectedId;
		void loadResident(selectedId);
	}

	onMount(() => {
		void platformRequest('/me').then(result => platformAdmin = result.is_platform_admin).catch(() => {});
		void initializeHospitals();
		directoryPoll = setInterval(() => {
			if (hospitalReady && document.visibilityState === 'visible' && !loadingDirectory) void refreshDirectory(query);
		}, 15000);
	});
	onDestroy(() => {
		clearInterval(directoryPoll);
		clearTimeout(searchTimer);
		directoryEpoch++;
		detailEpoch++;
	});

	function carePath(id = '') {
		const params = new URLSearchParams();
		if (activeHospital) params.set('hospital', activeHospital);
		if (id) params.set('resident', id);
		return '/care?' + params.toString();
	}

	async function initializeHospitals() {
		try {
			hospitals = await listHospitalWorkspaces();
			const deepId = $page.url.searchParams.get('resident');
			let hospitalId = $page.url.searchParams.get('hospital') ?? '';
			if (deepId && !hospitalId) hospitalId = (await readResident(deepId)).hospital_id;
			activeHospital = hospitals.find(item => item.id === hospitalId)?.id ?? hospitals[0]?.id ?? '';
			if (!activeHospital) throw new Error('当前账号尚未加入医院工作空间');
			await goto(carePath(deepId ?? ''), { replaceState: true, noScroll: true });
			hospitalReady = true;
			await refreshDirectory('');
			if ($page.url.searchParams.get('recycle') === '1') { showTrash = true; await loadTrash(); }
		} catch (e) { listError = errorText(e); loadingDirectory = false; }
	}

	async function switchHospital(id: string) {
		if (id === activeHospital) return;
		hospitalReady = false;
		activeHospital = id; selected = null; residents = []; query = ''; showTrash = false; showHospitalKnowledge = false;
		await goto(carePath(), { noScroll: true });
		hospitalReady = true; loadingDirectory = true;
		await refreshDirectory('');
	}

	async function followHospitalHistory(id: string) {
		hospitalReady = false;
		directoryEpoch++; detailEpoch++; selectionLoaded = '';
		selected = null; residents = []; query = ''; showTrash = false; showHospitalKnowledge = false;
		if (!hospitals.some(item => item.id === id)) {
			listError = '当前账号无法访问所选医院';
			return;
		}
		activeHospital = id;
		await refreshDirectory('');
		hospitalReady = true;
	}

	function errorText(error: unknown) {
		return error instanceof Error ? error.message : '操作失败，请重试';
	}

	async function refreshDirectory(value: string, epoch = ++directoryEpoch) {
		try {
			const results = await searchResidents(value);
			if (epoch !== directoryEpoch) return;
			residents = results;
			listError = '';
		} catch (error) {
			if (epoch === directoryEpoch) listError = errorText(error);
		} finally {
			if (epoch === directoryEpoch) loadingDirectory = false;
		}
	}

	function scheduleSearch(event: Event) {
		query = (event.currentTarget as HTMLInputElement).value;
		const epoch = ++directoryEpoch;
		const value = query;
		clearTimeout(searchTimer);
		loadingDirectory = true;
		searchTimer = setTimeout(() => void refreshDirectory(value, epoch), 180);
	}

	async function loadResident(id: string, retainDraft = false) {
		const epoch = ++detailEpoch;
		detailError = '';
		if (!retainDraft) {
			selected = null;
			showRecord = false;
			recordError = '';
			summary = '';
			feedback = '';
		}
		loadingDetail = !!id && !retainDraft;
		if (!id) return;
		try {
			await startCareConversation(id);
			const result = await readResident(id);
			if (epoch !== detailEpoch) return;
			selected = result;
			if (!retainDraft) summary = result.summary;
		} catch (error) {
			if (epoch === detailEpoch) detailError = errorText(error);
		} finally {
			if (epoch === detailEpoch) loadingDetail = false;
		}
	}

	async function openResident(row: Resident, message = '') {
		mobileDirectory = false;
		showCreate = false;
		notice = message;
		await goto(carePath(row.id), { noScroll: true });
	}

	async function beginCreate() {
		if (!activeHospital) { listError = '请先选择所属机构'; return; }
		name = '';
		number = '';
		candidates = [];
		createError = '';
		showCreate = true;
		await tick();
		nameInput?.focus();
	}

	async function create(confirmDistinct = false) {
		if (creating) return;
		creating = true;
		createError = '';
		try {
			const result = await openOrCreateResident(name, number, confirmDistinct);
			if (result.resident) {
				if (result.resident.deleted_at != null) {
					showCreate = false;
					beginRecycle(result.resident, true);
					return;
				}
				const sameName = result.resident.name === name.trim();
				const message = result.created
					? '已建档，可以开始记录。'
					: sameName
						? '已打开现有档案和会话。'
						: '该编号已有档案，请先核对姓名再记录。';
				await openResident(result.resident, message);
				query = '';
				void refreshDirectory('');
			} else candidates = result.candidates ?? [];
		} catch (error) {
			createError = errorText(error);
		} finally {
			creating = false;
		}
	}

	async function loadTrash() {
		trashLoading = true;
		trashError = '';
		try {
			const result = await readRecycleBin();
			trash = result.records;
			trashSnapshot = result.snapshot;
			return true;
		} catch (error) {
			trashError = errorText(error);
			return false;
		} finally {
			trashLoading = false;
		}
	}

	function beginPurge(record: Resident | null = null) {
		purgeTarget = {
			record: record ? { ...record } : null,
			snapshot: trashSnapshot,
			count: record ? 1 : trash.length,
			requestId: uuidv4()
		};
		purgeAcknowledged = false;
		purgePhrase = '';
		purgeError = '';
	}

	async function reloadPurgeTarget() {
		if (!purgeTarget || purging) return;
		const target = purgeTarget;
		purging = true;
		try {
			if (!(await loadTrash())) {
				purgeError = trashError;
				return;
			}
			const current = target.record ? trash.find((row) => row.id === target.record?.id) : null;
			if ((target.record && !current) || (!target.record && !trash.length)) {
				purgeTarget = null;
				trashNotice = '列表已更新，原目标已被其他成员处理。';
				return;
			}
			beginPurge(current ?? null);
			purgeError = '已刷新列表，请重新核对并确认。';
		} finally {
			purging = false;
		}
	}

	async function confirmPurge() {
		if (!purgeTarget || purging || !purgeAcknowledged) return;
		if (!purgeTarget.record && purgePhrase !== '清空回收站') return;
		purging = true;
		purgeError = '';
		const target = purgeTarget;
		try {
			const result = target.record
				? await permanentlyDeleteResident(target.record, target.requestId)
				: await emptyRecycleBin(target.snapshot, target.requestId);
			purgeTarget = null;
			trashNotice =
				`已彻底删除 ${result.purged_count} 份档案。` +
				(result.files_pending ? `另有 ${result.files_pending} 个附件正在后台清理。` : '');
			notice = trashNotice;
			if (
				selectedId &&
				(target.record?.id === selectedId || trash.some((row) => row.id === selectedId))
			) {
				await goto(carePath(), { noScroll: true });
			}
			await loadTrash();
			await refreshDirectory(query);
			window.dispatchEvent(new Event('care:directory-changed'));
		} catch (error) {
			purgeError = errorText(error);
		} finally {
			purging = false;
		}
	}

	function beginRecycle(record: Resident, restore: boolean) {
		recycleTarget = { ...record };
		recycleRestore = restore;
		recycleReason = '';
		recycleError = '';
	}

	async function confirmRecycle() {
		if (!recycleTarget || recycling) return;
		recycling = true;
		recycleError = '';
		const target = recycleTarget;
		try {
			const result = await recycleResident(target, recycleRestore, recycleReason);
			recycleTarget = null;
			showRecord = false;
			if (recycleRestore) {
				showTrash = false;
				await openResident(result.resident, '档案已恢复，可继续使用原会话和资料。');
			} else {
				if (selectedId === target.id) await goto(carePath(), { noScroll: true });
				notice = '档案已移入回收站，可在回收站恢复。';
			}
			await refreshDirectory(query);
			if (showTrash) await loadTrash();
			window.dispatchEvent(new Event('care:directory-changed'));
		} catch (error) {
			recycleError = errorText(error);
		} finally {
			recycling = false;
		}
	}

	async function reloadRecycleTarget() {
		if (!recycleTarget || recycling) return;
		recycling = true;
		try {
			const records = await searchResidents(recycleTarget.number, recycleRestore);
			const current = records.find((record) => record.id === recycleTarget?.id);
			if (current) {
				recycleTarget = current;
				recycleError = '已读取最新版本，请重新核对后确认。';
			} else recycleError = '档案已被其他成员处理，请关闭面板并刷新目录。';
		} catch (error) {
			recycleError = errorText(error);
		} finally {
			recycling = false;
		}
	}

	async function saveSummary() {
		if (!selected || saving) return;
		const current = selected;
		saving = true;
		recordError = '';
		try {
			const result = await saveResidentSummary(current.id, summary, current.revision);
			if (selected?.id === current.id) {
				selected = { ...selected, ...result };
				summary = result.summary;
				notice = '档案摘要已保存，后续对话会使用新版。';
				void refreshDirectory(query);
			}
		} catch (error) {
			recordError = errorText(error);
		} finally {
			saving = false;
		}
	}

	async function addFeedback() {
		if (!selected || saving) return;
		const id = selected.id;
		saving = true;
		recordError = '';
		try {
			const result = await saveResidentFeedback(id, feedback);
			if (selected?.id === id) {
				selected = { ...selected, feedback: [result, ...selected.feedback] };
				feedback = '';
				notice = '协作反馈已保存。';
			}
		} catch (error) {
			recordError = errorText(error);
		} finally {
			saving = false;
		}
	}
</script>

<svelte:head><title>客户工作台 · {APP_NAME}</title></svelte:head>

<div class="care-shell">
	{#if mobileDirectory}
		<button
			class="shade"
			type="button"
			aria-label="关闭客户目录"
			on:click={() => (mobileDirectory = false)}
		></button>
	{/if}
	<aside class:mobile-open={mobileDirectory} aria-label="客户目录">
		<a href={carePath()} class="brand" aria-label={'返回' + APP_NAME}>
			<img src="/brand/qiyuan.svg" alt="" />
			<span>{APP_NAME}</span>
		</a>
		{#if hospitals.length}
			<label class="hospital-selector"><span>当前所属机构</span><select aria-label="当前所属机构" value={activeHospital} on:change={(event) => switchHospital(event.currentTarget.value)}>
				{#each hospitals as hospital}<option value={hospital.id}>{hospital.name}</option>{/each}
			</select></label>
		{/if}
		{#if platformAdmin}<a class="hospital-knowledge-entry" href="/care/manage">平台管理 · 全部机构与账号</a>{/if}
		{#if activeHospital}<button type="button" class="hospital-knowledge-entry" on:click={() => showHospitalKnowledge = true}>医院说明与经验</button>{/if}

		<div class="directory-heading">
			<h2>客户目录</h2>
			<button
				type="button"
				class="icon-button"
				title="新建档案"
				aria-label="新建档案"
				on:click={beginCreate}
			>
				<span aria-hidden="true">＋</span>
			</button>
		</div>
		<label class="search">
			<span aria-hidden="true">⌕</span>
			<input
				bind:this={searchInput}
				value={query}
				on:input={scheduleSearch}
				aria-label="搜索客户"
				placeholder="搜索姓名或客户编号"
				maxlength="80"
			/>
		</label>
		<CareTeamTasks />
		<div class="directory-list" aria-busy={loadingDirectory}>
			{#if listError}
				<p class="subtle" role="status">{listError}</p>
			{:else if !residents.length}
				<p class="subtle">
					{loadingDirectory
						? '正在读取目录…'
						: query.trim()
							? '没有找到匹配的档案'
							: '还没有客户档案'}
				</p>
			{:else}
				{#each residents as row (row.id)}
					<a
						class="resident-row"
						class:current={selectedId === row.id}
						aria-current={selectedId === row.id ? 'page' : undefined}
						href={carePath(row.id)}
						on:click={() => {
							mobileDirectory = false;
							notice = '';
						}}
					>
						<span class="avatar" aria-hidden="true">{Array.from(row.name)[0]}</span>
						<span class="resident-label"
							><strong>{row.name}</strong><small>{row.number}</small></span
						>
					</a>
				{/each}
			{/if}
		</div>
		<button
			type="button"
			class="trash-entry"
			on:click={() => {
				showTrash = true;
				void loadTrash();
			}}>回收站</button
		>
		<div class="directory-footer">
			<span class="presence" aria-hidden="true"></span>
			<div>
				{#if $user?.name}<strong>{$user.name}</strong>{/if}
				<span>{platformAdmin ? '平台超级管理员' : '机构成员 · 团队共享'}</span>
				<button type="button" on:click={switchAccount}>切换账号</button>
				<button type="button" on:click={() => showSettings.set(true)}>账号设置</button>
				<small>版本 {CARE_PRODUCT_VERSION}</small>
			</div>
		</div>
	</aside>

	<section class="conversation" aria-label="客户工作台">
		<header class="workspace-header">
			<button
				type="button"
				class="icon-button mobile-toggle"
				aria-label="打开客户目录"
				aria-expanded={mobileDirectory}
				on:click={async () => {
					mobileDirectory = !mobileDirectory;
					await tick();
					if (mobileDirectory) searchInput?.focus();
				}}>☰</button
			>
			<div class="conversation-title">
				<h1>{selected?.name ?? '客户工作台'}</h1>
				{#if selected}<p>{selected.number} <span aria-hidden="true">·</span> 所属机构：{currentOrganization?.name ?? '正在读取机构'}</p>{:else if currentOrganization}<p>所属机构：{currentOrganization.name}</p>{/if}
			</div>
			{#if selected}
				<div class="workspace-actions">
				{#key selected.id}<CareExpertReview residentId={selected.id} hospitalId={selected.hospital_id} />{/key}
				{#key selected.id}<CareLegacyHistory residentId={selected.id} />{/key}
				<button
					type="button"
					class="outline-button"
					on:click={() => {
						showRecord = true;
						recordError = '';
					}}>档案与反馈</button
				>
				<button
					type="button"
					class="icon-button delete-record"
					aria-label="删除当前档案"
					title="删除档案"
					on:click={() => selected && beginRecycle(selected, false)}
				>
					<svg
						aria-hidden="true"
						width="18"
						height="18"
						viewBox="0 0 24 24"
						fill="none"
						stroke="currentColor"
						stroke-width="1.6"
						><path
							d="M4 6h16M9 6V4h6v2M6 6l1 14h10l1-14M10 10v6m4-6v6"
							stroke-linecap="round"
							stroke-linejoin="round"
						/></svg
					>
				</button>
				</div>
			{/if}
		</header>
		{#if selected}{#key selected.id}<CareQueueStatus residentId={selected.id} />{/key}{/if}

		{#if notice}<div class="notice" role="status">
				<span>{notice}</span><button
					type="button"
					aria-label="关闭提示"
					on:click={() => (notice = '')}>×</button
				>
			</div>{/if}

		{#if selected}
			{#key selected.chat_id}
				<div class="chat-pane">
					{#if $models !== null}
						<Chat
							embedded
							tabbed
							allowFork={false}
							draftStorageScope={'care-' + $user?.id}
							chatIdProp={selected.chat_id}
						>
							<svelte:fragment slot="guidance" let:conversationId let:responseDone>
								<CareCompanion residentId={selected.id} {conversationId} {responseDone} />
							</svelte:fragment>
						</Chat>
					{:else}
						<p class="subtle" role="status">正在读取可用模型…</p>
					{/if}
				</div>
			{/key}
		{:else}
			<div class="welcome">
				<div class="welcome-content">
					<div class="welcome-mark" aria-hidden="true">
						<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6">
							<path d="M4 7a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2Z" />
							<path d="M12 10v6m-3-3h6" stroke-linecap="round" />
						</svg>
					</div>
					<h2>
						{detailError ? '暂时无法打开档案' : loadingDetail ? '正在打开档案' : '打开一份客户档案'}
					</h2>
					<p>
						{detailError ||
							listError ||
							(loadingDetail
								? '正在读取共享会话。'
								: '按姓名或客户编号查找，继续对话、补充档案或添加反馈。')}
					</p>
					{#if !loadingDetail && !listError}
						<div class="welcome-actions">
							<button
								type="button"
								class="primary-button"
								on:click={async () => {
									mobileDirectory = true;
									await tick();
									searchInput?.focus();
								}}>查找档案</button
							>
							<button type="button" class="outline-button" on:click={beginCreate}>新建档案</button>
						</div>
					{/if}
				</div>
			</div>
		{/if}
	</section>
</div>

<Modal bind:show={showHospitalKnowledge} size="lg" ariaLabel="医院说明与经验">
	{#if showHospitalKnowledge && activeHospital}{#key activeHospital}<CareHospitalKnowledge hospitalId={activeHospital} />{/key}{/if}
</Modal>

<Modal bind:show={showCreate} size="sm" ariaLabel="新建档案">
	<div class="care-dialog">
		<div class="dialog-heading">
			<h2>新建档案</h2>
			<button
				type="button"
				class="icon-button"
				aria-label="关闭"
				on:click={() => (showCreate = false)}>×</button
			>
		</div>
		<form on:submit|preventDefault={() => create()}>
			<p class="field-hint">所属机构：<strong>{currentOrganization?.name}</strong></p>
			<label
				>姓名<input
					bind:this={nameInput}
					bind:value={name}
					on:input={() => (candidates = [])}
					required
					maxlength="80"
				/></label
			>
			<label
				>客户编号<input
					bind:value={number}
					on:input={() => (candidates = [])}
					required
					maxlength="40"
					aria-describedby="customer-number-hint"
				/></label
			>
			<p id="customer-number-hint" class="field-hint">使用机构内唯一的编号，可沿用现有编号。</p>
			{#if candidates.length}
				<p class="warning" role="status">已有同名档案，请核对客户编号。</p>
				{#each candidates as row (row.id)}
					<button
						class="candidate"
						type="button"
						on:click={() => {
							if (row.deleted_at != null) {
								showCreate = false;
								beginRecycle(row, true);
							} else void openResident(row);
						}}>{row.deleted_at != null ? '恢复' : '打开'} {row.name} · {row.number}</button
					>
				{/each}
			{/if}
			{#if createError}<p class="error" role="alert">{createError}</p>{/if}
			<div class="dialog-actions">
				{#if candidates.length}
					<button
						type="button"
						class="primary-button"
						disabled={creating}
						on:click={() => create(true)}>确认是另一位客户</button
					>
				{:else}<button type="submit" class="primary-button" disabled={creating}
						>{creating ? '正在查找…' : '查找或建档'}</button
					>{/if}
			</div>
		</form>
	</div>
</Modal>

<Modal bind:show={showTrash} size="md" ariaLabel="回收站">
	<div class="care-dialog">
		<div class="dialog-heading">
			<h2>回收站</h2>
			<button
				class="icon-button"
				type="button"
				aria-label="关闭回收站"
				on:click={() => (showTrash = false)}>×</button
			>
		</div>
		<p class="subtle">已删除的档案保留原会话和资料，恢复后可继续使用。</p>
		<div class="trash-toolbar">
			<span>{trashLoading ? '正在读取…' : `共 ${trash.length} 份档案`}</span>
			<button
				class="outline-button empty-trash"
				type="button"
				disabled={trashLoading || !!trashError || !trash.length}
				on:click={() => beginPurge()}>清空回收站</button
			>
		</div>
		{#if trashNotice}<p class="subtle" role="status">{trashNotice}</p>{/if}
		{#if trashError}<p class="error" role="alert">{trashError}</p>{/if}
		<div class="trash-list">
			{#if trashLoading}<p role="status">正在读取…</p>{:else if !trash.length}<p>
					回收站为空。
				</p>{/if}
			{#each trash as row (row.id)}
				<div class="trash-row" id={'trash-' + row.id}>
					<div>
						<strong>{row.name}</strong><small
							>{row.number} · {row.deleted_at
								? dateFormatter.format(row.deleted_at * 1000)
								: ''}</small
						>
					</div>
					<div class="trash-actions">
						<button class="outline-button" type="button" on:click={() => beginRecycle(row, true)}
							>恢复</button
						>
						<button
							class="outline-button purge-record"
							type="button"
							on:click={() => beginPurge(row)}>彻底删除</button
						>
					</div>
				</div>
			{/each}
		</div>
	</div>
</Modal>

<Modal
	show={purgeTarget !== null}
	on:close={() => {
		if (!purging) purgeTarget = null;
	}}
	onRequestClose={() => {
		if (!purging) purgeTarget = null;
	}}
	size="sm"
	ariaLabel={purgeTarget?.record ? '彻底删除档案' : '清空回收站'}
>
	{#if purgeTarget}
		<div class="care-dialog purge-confirm">
			<h2>{purgeTarget.record ? '彻底删除这份档案？' : '清空回收站？'}</h2>
			<strong
				>{purgeTarget.record
					? `${purgeTarget.record.name} · ${purgeTarget.record.number}`
					: `将彻底删除 ${purgeTarget.count} 份档案`}</strong
			>
			<p>
				此操作对整个团队生效，且无法在回收站恢复。档案、原会话、采集、方案、反馈和专属附件将被删除；仍被其他内容引用的附件保留。
			</p>
			<label class="purge-ack"
				><input
					type="checkbox"
					bind:checked={purgeAcknowledged}
					disabled={purging}
				/>我已核对，确认这些内容不再需要，并知悉删除后不可恢复。</label
			>
			{#if !purgeTarget.record}
				<label
					>请输入“清空回收站”以确认<input
						class="purge-phrase"
						bind:value={purgePhrase}
						disabled={purging}
						autocomplete="off"
					/></label
				>
			{/if}
			{#if purgeError}
				<p class="error" role="alert">{purgeError}</p>
				<button class="outline-button" type="button" disabled={purging} on:click={reloadPurgeTarget}
					>刷新列表并重新核对</button
				>
			{/if}
			<div class="dialog-actions">
				<button
					class="outline-button"
					type="button"
					disabled={purging}
					on:click={() => (purgeTarget = null)}>取消</button
				>
				<button
					class="primary-button danger-button"
					type="button"
					disabled={purging ||
						!purgeAcknowledged ||
						(!purgeTarget.record && purgePhrase !== '清空回收站')}
					on:click={confirmPurge}
					>{purging
						? '正在删除…'
						: purgeTarget.record
							? '彻底删除'
							: `彻底删除 ${purgeTarget.count} 份档案`}</button
				>
			</div>
		</div>
	{/if}
</Modal>

<Modal
	show={recycleTarget !== null}
	on:close={() => {
		if (!recycling) recycleTarget = null;
	}}
	onRequestClose={() => {
		if (!recycling) recycleTarget = null;
	}}
	size="sm"
	ariaLabel={recycleRestore ? '恢复档案' : '删除档案'}
>
	{#if recycleTarget}
		<div class="care-dialog recycle-confirm">
			<h2>{recycleRestore ? '恢复这份档案？' : '删除这份档案？'}</h2>
			<strong>{recycleTarget.name} · {recycleTarget.number}</strong>
			<p>
				{recycleRestore
					? '恢复后回到团队目录，原会话、资料及未完成跟进继续使用。'
					: '此操作对整个团队生效。档案将移入回收站，未完成跟进暂停；原会话和资料保留，可恢复。'}
			</p>
			<label>原因（可选）<input bind:value={recycleReason} maxlength="500" /></label>
			{#if recycleError}<p class="error" role="alert">{recycleError}</p>{/if}
			{#if recycleError}<button
					class="outline-button"
					type="button"
					disabled={recycling}
					on:click={reloadRecycleTarget}>读取最新档案</button
				>{/if}
			<div class="dialog-actions">
				<button
					class="outline-button"
					type="button"
					disabled={recycling}
					on:click={() => (recycleTarget = null)}>取消</button
				><button
					class:danger-button={!recycleRestore}
					class="primary-button"
					type="button"
					disabled={recycling}
					on:click={confirmRecycle}>{recycleRestore ? '恢复档案' : '移入回收站'}</button
				>
			</div>
		</div>
	{/if}
</Modal>

<Modal bind:show={showRecord} size="sm" ariaLabel="档案与反馈">
	{#if selected}
		<div class="care-dialog">
			<div class="dialog-heading">
				<h2>档案与反馈</h2>
				<button
					type="button"
					class="icon-button"
					aria-label="关闭"
					on:click={() => (showRecord = false)}>×</button
				>
			</div>
			<div class="record-switch" aria-label="档案内容">
				<button
					type="button"
					aria-pressed={recordView === 'summary'}
					on:click={() => {
						recordView = 'summary';
						recordError = '';
					}}>档案摘要</button
				>
				<button
					type="button"
					aria-pressed={recordView === 'feedback'}
					on:click={() => {
						recordView = 'feedback';
						recordError = '';
					}}>协作反馈</button
				>
			</div>
			{#if recordView === 'summary'}
				<form on:submit|preventDefault={saveSummary}>
					<label
						>已核实的档案信息<textarea
							bind:value={summary}
							rows="7"
							maxlength="6000"
							placeholder="填写后续对话需要参考的信息，可注明日期和来源。"
						></textarea></label
					>
					<div class="dialog-actions">
						<button
							type="button"
							class="outline-button"
							disabled={saving}
							on:click={() => {
								if (selected) void loadResident(selected.id, true);
							}}>查看最新原文</button
						>
						<button
							type="submit"
							class="primary-button"
							disabled={saving || summary === selected.summary}>保存摘要</button
						>
					</div>
					{#if summary !== selected.summary}<details class="saved-record">
							<summary>已保存的摘要</summary>
							<p>{selected.summary || '暂无摘要'}</p>
						</details>{/if}
				</form>
			{:else}
				<form on:submit|preventDefault={addFeedback}>
					<label
						>添加署名反馈<textarea
							bind:value={feedback}
							rows="4"
							maxlength="10000"
							placeholder="记录需要后续咨询参考的意见。"
						></textarea></label
					>
					<div class="dialog-actions">
						<button type="submit" class="primary-button" disabled={saving || !feedback.trim()}
							>保存反馈</button
						>
					</div>
				</form>
				{#each selected.feedback as entry (entry.id)}
					<article class="feedback-item">
						<div>
							<strong>{entry.author}</strong><time
								datetime={new Date(entry.created_at * 1000).toISOString()}
								>{dateFormatter.format(entry.created_at * 1000)}</time
							>
						</div>
						<p>{entry.body}</p>
					</article>
				{/each}
			{/if}
			{#if recordError || detailError}<p class="error" role="alert">
					{recordError || detailError}
				</p>{/if}
			{#if notice}<p class="save-message" role="status">{notice}</p>{/if}
		</div>
	{/if}
</Modal>

<style>
	.hospital-selector { margin: 0 1.4rem .7rem; color: #446359; font-size: .88rem; display:grid; gap:.4rem; }
	.hospital-selector select { background: white; padding: .55rem; border:1px solid #d0dfd6; border-radius:.65rem; width:100%; }
	.hospital-knowledge-entry { margin:0 1.4rem 1rem; text-align:left; color:#2c6752; font-size:.9rem; }

	.trash-entry {
		margin: 0.4rem 1rem;
		padding: 0.6rem;
		text-align: left;
		color: var(--care-muted);
		border-radius: 0.6rem;
	}
	.trash-entry:hover {
		background: var(--care-soft);
	}
	.delete-record {
		color: #a1463d;
		flex: 0 0 auto;
	}
	.danger-button {
		background: #a8463b !important;
		border-color: #a8463b !important;
	}
	.trash-list {
		max-height: 60dvh;
		overflow-y: auto;
	}
	.trash-toolbar,
	.trash-actions {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		flex-wrap: wrap;
	}
	.trash-toolbar {
		justify-content: space-between;
		margin: 0.75rem 0;
	}
	.trash-actions {
		flex: 0 0 auto;
		justify-content: flex-end;
	}
	.purge-record,
	.empty-trash {
		color: #a1463d;
	}
	.purge-confirm {
		line-height: 1.65;
	}
	.care-dialog label.purge-ack {
		display: flex;
		align-items: flex-start;
		gap: 0.6rem;
	}
	.care-dialog .purge-ack input {
		appearance: auto;
		accent-color: #a8463b;
		width: 1.1rem;
		height: 1.1rem;
		padding: 0;
		border-radius: 0.2rem;
		flex: 0 0 auto;
		margin-top: 0.4rem;
	}
	.trash-row {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 0.7rem;
		flex-wrap: wrap;
		padding: 0.8rem 0;
		border-bottom: 1px solid var(--care-line);
	}
	.trash-row small {
		display: block;
		color: var(--care-muted);
		margin-top: 0.3rem;
	}
	.trash-row > div {
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.recycle-confirm {
		line-height: 1.65;
	}
	.recycle-confirm h2,
	.purge-confirm h2 {
		font-size: 1.16rem;
		font-weight: 650;
	}
	.care-shell {
		--care-rail: #f6f8f6;
		--care-accent: #235d49;
		--care-surface: #fff;
		--care-soft: #e8f0ea;
		--care-line: #e4ebe6;
		--care-muted: #5a6a61;
		display: grid;
		grid-template-columns: 17.5rem minmax(0, 1fr);
		width: 100%;
		min-width: 0;
		height: 100%;
		background: var(--care-surface);
		color: #162a22;
	}
	:global(.dark) .care-shell {
		--care-rail: #191f1c;
		--care-accent: #8fd5b3;
		--care-surface: #121715;
		--care-soft: #293b32;
		--care-line: #34433b;
		--care-muted: #a7bbb0;
		color: #e7f1eb;
	}
	aside {
		min-height: 0;
		display: flex;
		flex-direction: column;
		gap: 1rem;
		padding: 1.15rem 0.95rem;
		background: var(--care-rail);
		border-right: 1px solid var(--care-line);
	}
	.brand {
		display: flex;
		align-items: center;
		gap: 0.6rem;
		padding: 0.25rem 0.5rem 0.65rem;
		font-size: 0.95rem;
		font-weight: 650;
	}
	.brand img {
		width: 1.45rem;
		height: 1.45rem;
		border-radius: 0.45rem;
	}
	.directory-heading {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 0 0.4rem;
	}
	.directory-heading h2 {
		font-size: 0.9rem;
		font-weight: 650;
	}
	.icon-button {
		display: grid;
		place-items: center;
		width: 2rem;
		height: 2rem;
		border-radius: 0.58rem;
		font-size: 1.16rem;
		flex: none;
	}
	.icon-button:hover,
	.resident-row:hover {
		background: var(--care-soft, #e8f0ea);
	}
	.search {
		display: flex;
		align-items: center;
		gap: 0.55rem;
		padding: 0.55rem 0.65rem;
		border: 1px solid var(--care-line);
		background: var(--care-surface);
		border-radius: 0.7rem;
		color: var(--care-muted);
	}
	.search input {
		width: 100%;
		min-width: 0;
		outline: none;
		background: transparent;
		color: inherit;
		font-size: 0.84rem;
	}
	.search:focus-within {
		outline: 2px solid var(--care-accent);
		outline-offset: 1px;
	}
	.directory-list {
		flex: 1;
		min-height: 0;
		overflow: auto;
	}
	.resident-row {
		display: flex;
		align-items: center;
		gap: 0.65rem;
		padding: 0.6rem 0.5rem;
		border-radius: 0.68rem;
	}
	.resident-row.current {
		background: var(--care-soft);
		box-shadow: inset 3px 0 var(--care-accent);
	}
	.avatar {
		display: grid;
		place-items: center;
		width: 2.1rem;
		height: 2.1rem;
		border-radius: 0.65rem;
		flex: none;
		background: var(--care-soft);
		color: var(--care-accent);
		font-weight: 600;
	}
	.resident-label {
		min-width: 0;
		display: grid;
		gap: 0.12rem;
		line-height: 1.25;
	}
	.resident-label strong {
		font-size: 0.88rem;
		font-weight: 600;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.resident-label small,
	.directory-footer,
	.subtle {
		color: var(--care-muted);
		font-size: 0.76rem;
	}
	.subtle {
		padding: 0.65rem 0.5rem;
	}
	.directory-footer {
		border-top: 1px solid var(--care-line);
		padding: 0.9rem 0.45rem 0.15rem;
		display: flex;
		gap: 0.46rem;
		align-items: center;
	}
	.directory-footer div {
		display: grid;
		gap: 0.16rem;
	}
	.directory-footer strong {
		color: var(--care-accent);
		font-weight: 650;
	}
	.presence {
		width: 0.45rem;
		height: 0.45rem;
		border-radius: 100%;
		background: #398361;
	}
	.conversation {
		display: flex;
		min-width: 0;
		min-height: 0;
		flex-direction: column;
	}
	.workspace-header {
		min-height: 4.4rem;
		display: flex;
		align-items: center;
		gap: 0.7rem;
		padding: 0.65rem 1.35rem;
		border-bottom: 1px solid var(--care-line);
	}
	.workspace-actions {display:flex;align-items:center;gap:.6rem;}
	.conversation-title {
		min-width: 0;
		flex: 1;
	}
	.conversation-title h1 {
		font-size: 1.04rem;
		font-weight: 650;
		text-overflow: ellipsis;
		overflow: hidden;
		white-space: nowrap;
	}
	.conversation-title p {
		margin-top: 0.16rem;
		color: var(--care-muted);
		font-size: 0.76rem;
	}
	.conversation-title p span {
		margin: 0 0.28rem;
	}
	.outline-button,
	.primary-button {
		padding: 0.58rem 0.88rem;
		border-radius: 0.65rem;
		font-size: 0.85rem;
		font-weight: 580;
		line-height: 1.3;
		white-space: nowrap;
	}
	.outline-button {
		border: 1px solid var(--care-line, #dce7df);
	}
	.outline-button:hover {
		background: var(--care-soft, #e8f0ea);
	}
	.primary-button {
		background: #235d49;
		border: 1px solid #235d49;
		color: white;
	}
	.primary-button:hover:not(:disabled) {
		background: #194735;
	}
	button:disabled {
		opacity: 0.52;
	}
	.notice {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.6rem;
		padding: 0.5rem 1rem;
		font-size: 0.82rem;
		background: var(--care-soft);
		color: var(--care-accent);
	}
	.notice button {
		font-size: 1.2rem;
		padding: 0 0.35rem;
	}
	.chat-pane {
		min-height: 0;
		flex: 1;
		position: relative;
	}
	.welcome {
		display: grid;
		flex: 1;
		min-height: 0;
		overflow: auto;
		place-items: center;
		padding: 1.2rem;
		text-align: center;
	}
	.welcome-content {
		max-width: 29rem;
		display: grid;
		justify-items: center;
		gap: 0.9rem;
		padding-bottom: 4vh;
	}
	.welcome-mark {
		width: 3.85rem;
		height: 3.85rem;
		display: grid;
		place-items: center;
		border-radius: 1.25rem;
		background: var(--care-soft);
		color: var(--care-accent);
	}
	.welcome-mark svg {
		width: 1.9rem;
		height: 1.9rem;
	}
	.welcome h2 {
		font-size: clamp(1.65rem, 4vw, 2.15rem);
		line-height: 1.2;
		font-weight: 650;
		letter-spacing: -0.035em;
	}
	.welcome p {
		color: var(--care-muted);
		line-height: 1.65;
		font-size: 0.94rem;
	}
	.welcome-actions {
		display: flex;
		justify-content: center;
		flex-wrap: wrap;
		gap: 0.55rem;
		margin-top: 0.3rem;
	}
	.mobile-toggle,
	.shade {
		display: none;
	}
	.care-dialog {
		padding: 1.2rem;
		display: grid;
		max-height: 80dvh;
		overflow: auto;
		gap: 0.85rem;
	}
	.dialog-heading {
		display: flex;
		justify-content: space-between;
		align-items: center;
	}
	.dialog-heading h2 {
		font-size: 1.16rem;
		font-weight: 650;
	}
	.care-dialog form {
		display: grid;
		gap: 0.7rem;
	}
	.care-dialog label {
		display: grid;
		gap: 0.35rem;
		font-size: 0.85rem;
	}
	.field-hint {
		margin-top: -0.35rem;
		font-size: 0.76rem;
		line-height: 1.45;
	}
	.care-dialog input,
	.care-dialog textarea {
		width: 100%;
		min-width: 0;
		border: 1px solid #bccbc3;
		border-radius: 0.6rem;
		padding: 0.62rem 0.68rem;
		background: transparent;
	}
	.care-dialog textarea {
		resize: vertical;
		line-height: 1.5;
	}
	.dialog-actions {
		display: flex;
		gap: 0.45rem;
		flex-wrap: wrap;
		justify-content: flex-end;
	}
	.record-switch {
		display: flex;
		gap: 0.4rem;
	}
	.record-switch button,
	.candidate {
		padding: 0.48rem 0.65rem;
		border-radius: 0.55rem;
		text-align: left;
		font-size: 0.84rem;
		border: 1px solid #bccbc3;
	}
	.record-switch button[aria-pressed='true'] {
		background: #235d49;
		border-color: #235d49;
		color: white;
	}
	.warning,
	.error,
	.save-message,
	.saved-record {
		font-size: 0.82rem;
		line-height: 1.5;
	}
	.error {
		color: #b54235;
	}
	.save-message {
		color: #32715a;
	}
	.feedback-item {
		border-top: 1px solid #cfdad3;
		padding-top: 0.65rem;
		font-size: 0.86rem;
	}
	.feedback-item div {
		display: flex;
		justify-content: space-between;
		gap: 0.35rem;
		flex-wrap: wrap;
	}
	.feedback-item time {
		font-size: 0.75rem;
		opacity: 0.75;
	}
	.feedback-item p,
	.saved-record p {
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		margin-top: 0.25rem;
	}
	@media (max-width: 767px) {
		.care-shell {
			grid-template-columns: minmax(0, 1fr);
		}
		aside {
			position: fixed;
			z-index: 55;
			inset: 0 auto 0 0;
			width: min(18rem, 86vw);
			visibility: hidden;
			transform: translateX(-100%);
			transition:
				transform 150ms,
				visibility 150ms;
		}
		aside.mobile-open {
			transform: translateX(0);
			visibility: visible;
		}
		.shade {
			display: block;
			position: fixed;
			z-index: 54;
			inset: 0;
			background: #101b1790;
		}
		.mobile-toggle {
			display: grid;
		}
		.workspace-header {
			min-height: 3.75rem;
			padding: 0.55rem 0.75rem;
			flex-wrap: wrap;
		}
		.workspace-actions {width:100%;display:grid;grid-template-columns:repeat(3,minmax(0,1fr)) 2rem;gap:.4rem;}
	}
</style>
