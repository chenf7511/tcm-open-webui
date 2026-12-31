<script lang="ts">
	import Sidebar from '../src/lib/components/chat/CareSidebar.svelte';
	import Icon from '../src/lib/components/chat/CareSidebarIcon.svelte';
	let mobileOpen = false;
	let status = '';
	let query = '';
	let activeHospital = 'test-a';
	const params = new URLSearchParams(location.search);
	const hospitals = [
		{ id: 'test-a', name: '岐元测试机构', knowledge_revision: 1 },
		{ id: 'test-b', name: '合成界面测试 · 长机构名称的社区健康服务中心', knowledge_revision: 1 }
	];
	$: residentTotal = activeHospital === 'test-b' ? 1001 : params.has('empty') ? 0 : 5;
	$: residents = Array.from({ length: Math.min(residentTotal, 60) }, (_, index) => ({
		id: 'test-' + index,
		name:
			index === 2
				? '合成客户 · 用于验证长姓名完整提示与省略显示'
				: ['张女士', '王先生', '李先生', '刘先生', '郭先生'][index % 5],
		number: index === 2 ? 'QA-VERY-LONG-CUSTOMER-NUMBER-00000012' : 'QA-' + (index + 12),
		hospital_id: activeHospital,
		chat_id: '',
		revision: 1,
		deleted_at: null
	}));
</script>

<div class:dark={params.has('dark')}>
	<div class="shell">
		{#if mobileOpen}<button
				class="shade"
				aria-label="关闭客户目录"
				on:click={() => (mobileOpen = false)}
			></button>{/if}
		<Sidebar
			{hospitals}
			{activeHospital}
			residentTotal={params.has('pending') ? null : residentTotal}
			loading={params.has('pending')}
			error={params.has('error') ? '目录加载失败' : ''}
			residents={residents.filter((row) => row.name.includes(query) || row.number.includes(query))}
			selectedId="test-1"
			{query}
			platformAdmin={params.has('admin')}
			userName={params.has('long') ? '合成账号 · 较长的测试名称' : '合成医生'}
			{mobileOpen}
			on:hospital={(event) => {
				query = '';
				activeHospital = event.detail;
				status = 'hospital:' + event.detail;
			}}
			on:search={(event) => (query = event.detail)}
			on:select={() => (mobileOpen = false)}
			on:create={() => (status = 'create')}
			on:knowledge={() => (status = 'knowledge')}
			on:trash={() => (status = 'trash')}
			on:settings={() => (status = 'settings')}
			on:signout={() => (status = 'signout')}
			on:close={() => (mobileOpen = false)}
		>
			<button class="team-tasks" slot="tasks"
				><Icon name="tasks" /><span>团队待跟进</span><strong>2</strong></button
			>
		</Sidebar>
		<main>
			<header>
				<button class="open" aria-label="打开客户目录" on:click={() => (mobileOpen = true)}
					>☰</button
				>
				<div>
					<h1>王先生</h1>
					<p>QA-13 · 所属机构：岐元测试机构</p>
				</div>
			</header>
			<section>
				<div class="placeholder">
					<img src="/brand/qiyuan.svg" alt="" />
					<h2>客户工作台</h2>
					<p>侧栏界面验证 · 仅使用合成资料</p>
				</div>
				<output aria-label="操作结果">{status}</output>
			</section>
		</main>
	</div>
</div>

<style>
	.shell {
		--care-rail: #f6f8f6;
		--care-accent: #235d49;
		--care-surface: #fff;
		--care-soft: #e8f0ea;
		--care-line: #e4ebe6;
		--care-muted: #5a6a61;
		display: grid;
		grid-template-columns: 17.5rem minmax(0, 1fr);
		height: 100dvh;
		background: var(--care-surface);
		color: #162a22;
	}
	.dark .shell {
		--care-rail: #191f1c;
		--care-accent: #8fd5b3;
		--care-surface: #121715;
		--care-soft: #293b32;
		--care-line: #34433b;
		--care-muted: #a7bbb0;
		color: #e7f1eb;
	}
	main {
		display: flex;
		min-width: 0;
		flex-direction: column;
	}
	header {
		min-height: 4.4rem;
		display: flex;
		gap: 0.75rem;
		align-items: center;
		padding: 0.65rem 1.35rem;
		border-bottom: 1px solid var(--care-line);
	}
	h1 {
		font-size: 1.04rem;
		font-weight: 650;
	}
	header p {
		margin-top: 0.16rem;
		font-size: 0.76rem;
		color: var(--care-muted);
	}
	section {
		flex: 1;
		display: grid;
		place-items: center;
		align-content: center;
		gap: 1rem;
	}
	.placeholder {
		text-align: center;
		color: var(--care-muted);
		font-size: 0.85rem;
	}
	.placeholder img {
		width: 3rem;
		height: 3rem;
		margin: 0 auto 1rem;
	}
	.placeholder h2 {
		color: var(--care-accent);
		margin-bottom: 0.5rem;
		font-size: 1.5rem;
	}
	.team-tasks {
		display: flex;
		align-items: center;
		gap: 0.625rem;
		min-height: 2.5rem;
		padding: 0.5rem 0.625rem;
		border-radius: 0.5rem;
		background: var(--care-soft);
		color: var(--care-accent);
		font-size: 0.8rem;
		text-align: left;
	}
	.team-tasks span {
		flex: 1;
	}
	.team-tasks strong {
		display: grid;
		place-items: center;
		min-width: 1.35rem;
		height: 1.35rem;
		border-radius: 0.4rem;
		background: var(--care-surface);
		font-size: 0.7rem;
	}
	.open {
		display: none;
	}
	.shade {
		position: fixed;
		inset: 0;
		z-index: 54;
		background: #101b1790;
	}
	@media (max-width: 767px) {
		.shell {
			grid-template-columns: minmax(0, 1fr);
		}
		.open {
			display: block;
		}
		.team-tasks {
			min-height: 2.75rem;
		}
	}
</style>
