<script lang="ts">
	import { onDestroy, onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import Modal from '$lib/components/common/Modal.svelte';
	import CareSidebarIcon from './CareSidebarIcon.svelte';
	import { readTeamTasks, type TeamTask } from '$lib/apis/customerCare';

	let tasks: TeamTask[] = [];
	let error = '';
	let show = false;
	let closed = false;
	let timer: ReturnType<typeof setTimeout>;
	let now = Date.now() / 1000;
	$: due = tasks.filter((task) => task.due_at <= now);
	async function refresh() {
		clearTimeout(timer);
		try {
			const result = await readTeamTasks();
			if (!closed) {
				tasks = result;
				now = Date.now() / 1000;
				error = '';
			}
		} catch (value) {
			if (!closed) error = value instanceof Error ? value.message : '暂时无法读取跟进事项';
		} finally {
			if (!closed) timer = setTimeout(() => void refresh(), 20000);
		}
	}
	onMount(() => {
		void refresh();
		const changed = () => void refresh();
		window.addEventListener('care:directory-changed', changed);
		return () => window.removeEventListener('care:directory-changed', changed);
	});
	onDestroy(() => {
		closed = true;
		clearTimeout(timer);
	});
</script>

<button
	class="team-tasks"
	type="button"
	on:click={() => {
		show = true;
		void refresh();
	}}
>
	<CareSidebarIcon name="tasks" /><span>团队待跟进</span><strong
		>{due.length || tasks.length}</strong
	>
</button>
<Modal bind:show size="md" ariaLabel="团队待跟进">
	<div class="task-sheet">
		<header>
			<h2>团队待跟进</h2>
			<button type="button" aria-label="关闭跟进列表" on:click={() => (show = false)}>×</button>
		</header>
		{#if error}<p role="alert">{error}</p>{/if}
		{#if !tasks.length}<p>当前没有待跟进事项。</p>{/if}
		{#each tasks as task (task.id)}
			<button
				class="task"
				type="button"
				on:click={async () => {
					show = false;
					await goto('/care?resident=' + encodeURIComponent(task.resident_id));
				}}
			>
				<strong>{task.name} · {task.number}</strong>
				<span>{task.question}</span>
				<small
					>{task.due_at <= now ? '已到期 · ' : ''}{new Date(task.due_at * 1000).toLocaleString(
						'zh-CN'
					)}</small
				>
			</button>
		{/each}
	</div>
</Modal>

<style>
	.team-tasks {
		display: flex;
		align-items: center;
		gap: 0.625rem;
		min-height: 2.5rem;
		padding: 0.5rem 0.625rem;
		border-radius: 0.5rem;
		background: var(--care-soft, #e8f0ea);
		color: var(--care-accent, #235d49);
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
		padding: 0 0.25rem;
		border-radius: 0.4rem;
		background: var(--care-surface, #fff);
		font-size: 0.7rem;
		font-weight: 600;
		font-variant-numeric: tabular-nums;
	}
	.team-tasks:focus-visible {
		outline: 2px solid var(--care-accent, #235d49);
		outline-offset: 1px;
	}
	@media (max-width: 767px) {
		.team-tasks {
			min-height: 2.75rem;
		}
	}
	.task-sheet {
		padding: 1.2rem;
		display: grid;
		gap: 0.8rem;
		max-height: 80dvh;
		overflow: auto;
	}
	header {
		display: flex;
		align-items: center;
		justify-content: space-between;
	}
	h2 {
		font-weight: 650;
	}
	header button {
		padding: 0.2rem 0.55rem;
		font-size: 1.2rem;
	}
	.task {
		display: grid;
		gap: 0.35rem;
		padding: 0.8rem;
		border: 1px solid #c4d6c9;
		border-radius: 0.7rem;
		text-align: left;
		font-size: 0.85rem;
	}
	.task small {
		opacity: 0.75;
	}
	:global(.dark) .team-tasks {
		background: #293b32;
		color: #b5e4c9;
	}
</style>
