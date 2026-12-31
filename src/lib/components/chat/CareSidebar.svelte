<script lang="ts">
	import { createEventDispatcher, tick } from 'svelte';
	import { APP_NAME, CARE_PRODUCT_VERSION } from '$lib/constants';
	import type { HospitalWorkspace, Resident } from '$lib/apis/hospital';
	import Icon from './CareSidebarIcon.svelte';

	export let hospitals: HospitalWorkspace[] = [];
	export let activeHospital = '';
	export let residents: Resident[] = [];
	export let residentTotal: number | null = null;
	export let selectedId = '';
	export let query = '';
	export let loading = false;
	export let error = '';
	export let platformAdmin = false;
	export let userName = '';
	export let mobileOpen = false;
	export let searchInput: HTMLInputElement | undefined = undefined;
	const dispatch = createEventDispatcher<{
		hospital: string;
		search: string;
		select: void;
		create: void;
		knowledge: void;
		trash: void;
		settings: void;
		signout: void;
		close: void;
	}>();
	let accountOpen = false;
	let accountRoot: HTMLDivElement;
	let accountTrigger: HTMLButtonElement;
	let menu: HTMLDivElement;
	$: if (!mobileOpen) accountOpen = false;
	$: accountRole = platformAdmin ? '平台超级管理员' : '机构成员 · 团队共享';
	function path(id = '') {
		const params = new URLSearchParams();
		if (activeHospital) params.set('hospital', activeHospital);
		if (id) params.set('resident', id);
		return '/care' + (params.size ? '?' + params : '');
	}
	function outside(event: PointerEvent) {
		if (accountOpen && event.target instanceof Node && !accountRoot?.contains(event.target))
			accountOpen = false;
	}
	async function focusMenu(last = false) {
		accountOpen = true;
		await tick();
		const items = menu?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]');
		items?.[last ? items.length - 1 : 0]?.focus();
	}
	function menuKeys(event: KeyboardEvent) {
		const items = Array.from(menu?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') || []);
		const index = items.indexOf(document.activeElement as HTMLButtonElement);
		if (
			event.key === 'ArrowDown' ||
			event.key === 'ArrowUp' ||
			event.key === 'Home' ||
			event.key === 'End'
		) {
			event.preventDefault();
			items[
				event.key === 'Home'
					? 0
					: event.key === 'End'
						? items.length - 1
						: (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
			]?.focus();
		}
	}
	function escape(event: KeyboardEvent) {
		if (event.key === 'Escape' && accountOpen) {
			accountOpen = false;
			accountTrigger?.focus();
			event.preventDefault();
		}
	}
</script>

<svelte:window on:pointerdown={outside} on:keydown={escape} />

<aside class:mobile-open={mobileOpen} aria-label="客户目录">
	<div class="sidebar-top">
		<div class="brand-row">
			<a href={path()} class="brand" aria-label={'返回' + APP_NAME}>
				<img src="/brand/qiyuan.svg" alt="" /><span>{APP_NAME}</span>
			</a>
			<button
				type="button"
				class="mobile-close icon-button"
				aria-label="收起客户目录"
				on:click={() => dispatch('close')}><Icon name="close" /></button
			>
		</div>
		{#if hospitals.length}
			<label class="hospital-selector">
				<span class="section-label">当前所属机构</span>
				<span class="select-wrap"
					><Icon name="building" />
					<select
						aria-label="当前所属机构"
						value={activeHospital}
						on:change={(event) => dispatch('hospital', event.currentTarget.value)}
					>
						{#each hospitals as hospital}<option value={hospital.id}>{hospital.name}</option>{/each}
					</select><span class="select-chevron"><Icon name="chevron" /></span>
				</span>
			</label>
		{/if}
		<nav aria-label="机构与平台">
			{#if platformAdmin}<a
					class="nav-row"
					href="/care/manage"
					aria-label="平台管理 · 全部机构与账号"><Icon name="manage" /><span>平台管理</span></a
				>{/if}
			{#if activeHospital}<button
					type="button"
					class="nav-row"
					on:click={() => dispatch('knowledge')}
					><Icon name="book" /><span>医院说明与经验</span></button
				>{/if}
		</nav>
		<div class="directory-heading">
			<h2>客户目录</h2>
			{#if residentTotal !== null && !error}
				<span class="directory-total" title="当前机构的档案总数，不含回收站"
					>共 {residentTotal} 份</span
				>
			{/if}
			<button
				type="button"
				class="icon-button create-button"
				title="新建档案"
				aria-label="新建档案"
				on:click={() => dispatch('create')}><Icon name="plus" /></button
			>
		</div>
		<label class="search"
			><Icon name="search" /><input
				bind:this={searchInput}
				value={query}
				on:input={(event) => dispatch('search', event.currentTarget.value)}
				aria-label="搜索客户"
				placeholder="搜索姓名或客户编号"
				maxlength="80"
			/></label
		>
		<div class="tasks"><slot name="tasks" /></div>
	</div>
	<div class="directory-list" aria-busy={loading} tabindex="-1">
		{#if error}<p class="subtle" role="status">{error}</p>
		{:else if !residents.length}<p class="subtle">
				{loading ? '正在读取目录…' : query.trim() ? '没有找到匹配的档案' : '还没有客户档案'}
			</p>
		{:else}
			{#each residents as row (row.id)}
				<a
					class="resident-row"
					class:current={selectedId === row.id}
					aria-current={selectedId === row.id ? 'page' : undefined}
					href={path(row.id)}
					on:click={() => dispatch('select')}
				>
					<span class="avatar" aria-hidden="true">{Array.from(row.name)[0]}</span><span
						class="resident-label"
						><strong title={row.name}>{row.name}</strong><small title={row.number}
							>{row.number}</small
						></span
					>
				</a>
			{/each}
		{/if}
	</div>
	<footer>
		<button type="button" class="nav-row trash-entry" on:click={() => dispatch('trash')}
			><Icon name="trash" /><span>回收站</span></button
		>
		<div
			class="account"
			bind:this={accountRoot}
			on:focusout={(event) => {
				if (event.relatedTarget instanceof Node && !accountRoot.contains(event.relatedTarget))
					accountOpen = false;
			}}
		>
			{#if accountOpen}
				<div
					id="care-account-menu"
					class="account-menu"
					role="menu"
					tabindex="-1"
					aria-label="账号操作"
					bind:this={menu}
					on:keydown={menuKeys}
				>
					<div class="menu-caption">账号管理</div>
					<button
						type="button"
						role="menuitem"
						on:click={() => {
							accountOpen = false;
							dispatch('settings');
						}}><Icon name="settings" />账号设置</button
					>
					<button
						type="button"
						role="menuitem"
						on:click={() => {
							accountOpen = false;
							dispatch('signout');
						}}><Icon name="switch" />切换账号</button
					>
				</div>
			{/if}
			<button
				type="button"
				class="account-trigger"
				bind:this={accountTrigger}
				aria-label="账号菜单"
				aria-haspopup="menu"
				aria-expanded={accountOpen}
				aria-controls={accountOpen ? 'care-account-menu' : undefined}
				on:click={() => {
					if (accountOpen) accountOpen = false;
					else void focusMenu();
				}}
				on:keydown={(event) => {
					if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
						event.preventDefault();
						void focusMenu(event.key === 'ArrowUp');
					}
				}}
			>
				<span class="account-avatar" aria-hidden="true"
					>{Array.from(userName || '用')[0]}<span class="presence"></span></span
				>
				<span class="account-label"
					><strong title={userName}>{userName || '当前账号'}</strong><small>{accountRole}</small
					></span
				><span class="account-more"><Icon name="more" /></span>
			</button>
		</div>
		<div class="version">版本 {CARE_PRODUCT_VERSION}</div>
	</footer>
</aside>

<style>
	aside {
		min-height: 0;
		min-width: 0;
		display: flex;
		flex-direction: column;
		padding: 1rem 0.875rem 0.625rem;
		background: var(--care-rail, #f6f8f6);
		border-right: 1px solid var(--care-line, #e4ebe6);
		color: inherit;
	}
	.sidebar-top,
	footer {
		flex: none;
	}
	.brand-row {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-bottom: 1.25rem;
	}
	.brand {
		display: flex;
		align-items: center;
		gap: 0.625rem;
		min-width: 0;
		padding: 0.25rem 0.625rem;
		font-size: 0.94rem;
		font-weight: 650;
		letter-spacing: -0.02em;
		text-decoration: none;
	}
	.brand img {
		width: 1.75rem;
		height: 1.75rem;
		flex: none;
		border-radius: 0.5rem;
	}
	.brand span {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.section-label {
		display: block;
		padding: 0 0.625rem;
		color: var(--care-muted);
		font-size: 0.7rem;
		font-weight: 500;
	}
	.hospital-selector {
		display: grid;
		gap: 0.45rem;
		margin-bottom: 0.625rem;
	}
	.select-wrap {
		position: relative;
		display: flex;
		align-items: center;
		height: 2.75rem;
		border: 1px solid var(--care-line);
		border-radius: 0.625rem;
		background: var(--care-surface, white);
		padding: 0 0.625rem;
		gap: 0.625rem;
	}
	.select-wrap > :global(svg) {
		flex: none;
		color: var(--care-muted);
		pointer-events: none;
	}
	select {
		width: 100%;
		height: 100%;
		min-width: 0;
		appearance: none;
		background: transparent;
		outline: none;
		font-size: 0.82rem;
		padding-right: 1.25rem;
		color: inherit;
		text-overflow: ellipsis;
		cursor: pointer;
	}
	.select-chevron {
		position: absolute;
		right: 0.5rem;
		pointer-events: none;
		color: var(--care-muted);
	}
	select option {
		background: var(--care-surface, white);
	}
	nav {
		display: grid;
		gap: 0.125rem;
		margin-bottom: 1.125rem;
	}
	.nav-row {
		display: flex;
		width: 100%;
		min-height: 2.5rem;
		align-items: center;
		gap: 0.625rem;
		padding: 0.5rem 0.625rem;
		border-radius: 0.5rem;
		font-size: 0.82rem;
		color: var(--care-muted);
		text-align: left;
		text-decoration: none;
	}
	.nav-row :global(svg) {
		flex: none;
	}
	.nav-row:hover,
	.icon-button:hover,
	.account-trigger:hover {
		background: var(--care-soft);
		color: var(--care-accent);
	}
	.directory-heading {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 0 0.25rem 0 0.625rem;
		margin-bottom: 0.5rem;
	}
	h2 {
		font-size: 0.8rem;
		font-weight: 650;
		margin: 0;
	}
	.directory-total {
		margin: 0 auto 0 0.5rem;
		color: var(--care-muted);
		font-size: 0.75rem;
		font-variant-numeric: tabular-nums;
	}
	.icon-button {
		display: grid;
		place-items: center;
		width: 2rem;
		height: 2rem;
		flex: none;
		border-radius: 0.5rem;
		color: var(--care-muted);
	}
	.create-button {
		border: 1px solid var(--care-line);
		background: var(--care-surface);
	}
	.mobile-close {
		display: none;
	}
	.search {
		display: flex;
		align-items: center;
		height: 2.5rem;
		gap: 0.625rem;
		padding: 0 0.625rem;
		background: var(--care-surface);
		border: 1px solid var(--care-line);
		border-radius: 0.625rem;
		color: var(--care-muted);
	}
	.search :global(svg) {
		flex: none;
		width: 1rem;
		height: 1rem;
	}
	.search input {
		min-width: 0;
		width: 100%;
		height: 100%;
		padding: 0;
		border: 0;
		background: transparent;
		outline: none;
		color: inherit;
		font-size: 0.8rem;
	}
	.search input::placeholder {
		color: var(--care-muted);
		opacity: 0.78;
	}
	.search:focus-within,
	.select-wrap:focus-within {
		outline: 2px solid var(--care-accent);
		outline-offset: 1px;
	}
	.tasks {
		display: grid;
		margin: 0.5rem 0 0.625rem;
	}
	.directory-list {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		overscroll-behavior: contain;
		scrollbar-width: thin;
		scrollbar-color: #cdd8d0 transparent;
	}
	.resident-row {
		display: flex;
		align-items: center;
		gap: 0.625rem;
		min-height: 3.75rem;
		margin-bottom: 0.125rem;
		padding: 0.625rem;
		border-radius: 0.625rem;
		text-decoration: none;
	}
	.resident-row:hover {
		background: var(--care-soft);
	}
	.resident-row.current {
		background: var(--care-soft);
		box-shadow: inset 2px 0 var(--care-accent);
	}
	.avatar {
		display: grid;
		place-items: center;
		width: 2.125rem;
		height: 2.125rem;
		flex: none;
		border-radius: 0.625rem;
		background: var(--care-soft);
		color: var(--care-accent);
		font-size: 0.92rem;
		font-weight: 600;
	}
	.resident-row.current .avatar {
		background: var(--care-surface);
	}
	.resident-label {
		display: grid;
		gap: 0.15rem;
		min-width: 0;
		line-height: 1.3;
	}
	.resident-label strong {
		font-size: 0.86rem;
		font-weight: 600;
	}
	.resident-label small {
		font-size: 0.72rem;
		color: var(--care-muted);
		font-variant-numeric: tabular-nums;
	}
	.resident-label strong,
	.resident-label small,
	.account-label strong {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.subtle {
		padding: 0.625rem;
		color: var(--care-muted);
		font-size: 0.78rem;
		line-height: 1.6;
	}
	footer {
		padding-top: 0.5rem;
	}
	.trash-entry {
		margin-bottom: 0.5rem;
	}
	.account {
		position: relative;
		border-top: 1px solid var(--care-line);
		padding-top: 0.5rem;
	}
	.account-trigger {
		display: flex;
		align-items: center;
		width: 100%;
		gap: 0.625rem;
		padding: 0.5rem 0.625rem;
		min-height: 3.75rem;
		border-radius: 0.625rem;
		text-align: left;
	}
	.account-avatar {
		position: relative;
		display: grid;
		place-items: center;
		width: 2.125rem;
		height: 2.125rem;
		border: 1px solid var(--care-line);
		border-radius: 50%;
		flex: none;
		background: var(--care-surface);
		font-size: 0.8rem;
		font-weight: 600;
		color: var(--care-accent);
	}
	.presence {
		position: absolute;
		bottom: -1px;
		right: -1px;
		width: 0.55rem;
		height: 0.55rem;
		border: 2px solid var(--care-rail);
		background: #398361;
		border-radius: 50%;
	}
	.account-label {
		display: grid;
		min-width: 0;
		flex: 1;
		gap: 0.2rem;
		line-height: 1.3;
	}
	.account-label strong {
		font-size: 0.8rem;
		font-weight: 600;
	}
	.account-label small {
		font-size: 0.68rem;
		color: var(--care-muted);
		white-space: nowrap;
	}
	.account-more {
		display: flex;
		flex: none;
		color: var(--care-muted);
	}
	.version {
		padding: 0.25rem 0.625rem 0;
		font-size: 0.65rem;
		color: var(--care-muted);
		font-variant-numeric: tabular-nums;
	}
	.account-menu {
		position: absolute;
		z-index: 60;
		bottom: calc(100% + 0.375rem);
		inset-inline: 0;
		padding: 0.375rem;
		background: var(--care-surface, white);
		border: 1px solid var(--care-line);
		border-radius: 0.75rem;
		box-shadow:
			0 8px 28px #102b1f1a,
			0 2px 5px #102b1f0a;
	}
	.menu-caption {
		padding: 0.375rem 0.5rem;
		color: var(--care-muted);
		font-size: 0.68rem;
	}
	.account-menu button {
		display: flex;
		align-items: center;
		gap: 0.625rem;
		padding: 0.625rem 0.5rem;
		min-height: 2.75rem;
		width: 100%;
		border-radius: 0.5rem;
		text-align: left;
		font-size: 0.82rem;
	}
	.account-menu button:hover,
	.account-menu button:focus-visible {
		background: var(--care-soft);
		color: var(--care-accent);
	}
	button,
	a,
	select {
		transition:
			background-color 120ms,
			color 120ms;
	}
	button:focus-visible,
	a:focus-visible {
		outline: 2px solid var(--care-accent);
		outline-offset: 1px;
	}
	@media (max-width: 767px) {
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
			padding-bottom: max(0.625rem, env(safe-area-inset-bottom));
		}
		aside.mobile-open {
			transform: translateX(0);
			visibility: visible;
		}
		.mobile-close {
			display: grid;
			width: 2.75rem;
			height: 2.75rem;
		}
		.brand-row {
			margin-bottom: 0.75rem;
		}
		.brand {
			padding-right: 0;
		}
		.nav-row {
			min-height: 2.75rem;
		}
		.create-button {
			width: 2.75rem;
			height: 2.75rem;
		}
	}
	@media (max-height: 640px) {
		aside {
			padding-top: 0.5rem;
		}
		.brand-row {
			margin-bottom: 0.5rem;
		}
		nav {
			margin-bottom: 0.5rem;
		}
		.hospital-selector {
			gap: 0.25rem;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		aside,
		button,
		a,
		select {
			transition: none;
		}
	}
</style>
