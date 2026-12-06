<script lang="ts">
	import { onMount } from 'svelte';
	import { platformRequest as api } from '$lib/apis/carePlatform';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	export let organizations: any[] = [];
	const localDate = (value: Date) =>
		value.toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' });
	let end = localDate(new Date()),
		start = localDate(new Date(Date.now() - 29 * 86400000));
	let hospital = '',
		category = '',
		data: any = null,
		error = '',
		busy = false,
		notice = '';
	let configHospital = '',
		configCategory = 'unclassified',
		budget = '',
		warning = 80,
		revision = 0;
	const labels: Record<string, string> = {
		customer: '客户使用',
		development_test: '开发测试',
		unclassified: '待核对'
	};
	const taskLabels: Record<string, string> = {
		conversation: '对话推理',
		care_source_reading: '长资料读取',
		context_compaction: '历史摘要',
		care_context_summary: '历史摘要',
		customer_care_guidance: '主动引导',
		customer_care_intake: '整理记录',
		customer_care_wellness: '分析与方案'
	};
	const number = (value: any) => Number(value ?? 0).toLocaleString('zh-CN');
	const statusLabels: Record<string, string> = {
		started: '等待回执',
		completed: '已完成',
		provider_error: '供应商错误',
		transport_error: '传输失败',
		interrupted: '已中断',
		cancelled: '已取消'
	};
	const amount = (value: any) => Number(value ?? 0).toFixed(6);
	const name = (id: string) =>
		organizations.find((o) => o.id === id)?.name ?? (id || '平台公共／未关联');
	function params(offset = 0) {
		return new URLSearchParams({
			start,
			end,
			hospital_id: hospital,
			category,
			offset: String(offset),
			limit: '50'
		});
	}
	async function load(offset = 0) {
		busy = true;
		error = '';
		try {
			data = await api('/usage?' + params(offset));
		} catch (e) {
			error = e instanceof Error ? e.message : '读取用量失败';
		} finally {
			busy = false;
		}
	}
	function selectConfig() {
		const row = data?.settings.find((s: any) => s.hospital_id === configHospital);
		configCategory = row?.category ?? 'unclassified';
		revision = row?.revision ?? 0;
		budget = row?.monthly_budget_cny ?? '';
		warning = row?.warning_percent ?? 80;
	}
	async function save() {
		busy = true;
		error = '';
		notice = '';
		try {
			await api('/usage/settings/' + encodeURIComponent(configHospital), 'PUT', {
				category: configCategory,
				monthly_budget_cny: budget.trim() === '' ? null : budget,
				warning_percent: Number(warning),
				revision
			});
			notice = '配置已保存；分类适用于后续调用，已有历史不改写。';
			await load();
			selectConfig();
		} catch (e) {
			error = e instanceof Error ? e.message : '保存失败';
		} finally {
			busy = false;
		}
	}
	async function download() {
		try {
			const response = await fetch(`${WEBUI_API_BASE_URL}/care-platform/usage/export?${params()}`, {
				headers: { Authorization: `Bearer ${localStorage.token}` },
				cache: 'no-store'
			});
			if (!response.ok) throw new Error('导出失败，请缩小日期范围后重试');
			const url = URL.createObjectURL(await response.blob());
			const link = document.createElement('a');
			link.href = url;
			link.download = `机构用量-${start}-${end}.csv`;
			link.click();
			setTimeout(() => URL.revokeObjectURL(url), 1000);
		} catch (e) {
			error = e instanceof Error ? e.message : '导出失败';
		}
	}
	onMount(() => {
		void load();
	});
</script>

<div class="usage">
	<h1>机构用量与成本</h1>
	<p class="explanation">
		按真实模型调用累计，包含工具后续推理、摘要和资料读取。费用为参考价估算，供应商账单和医院结算价另行核对。
	</p>
	<form class="filters" on:submit|preventDefault={() => load()}>
		<label>开始日期<input type="date" bind:value={start} required /></label>
		<label>结束日期<input type="date" bind:value={end} required /></label>
		<label
			>机构<select bind:value={hospital}
				><option value="">全部机构与平台</option>{#each organizations as org}<option value={org.id}
						>{org.name}</option
					>{/each}</select
			></label
		>
		<label
			>用途<select bind:value={category}
				><option value="">全部用途</option>{#each Object.entries(labels) as [id, label]}<option
						value={id}>{label}</option
					>{/each}</select
			></label
		>
		<button class="primary" disabled={busy}>查询</button><button
			type="button"
			on:click={download}
			disabled={!data || busy}>导出明细</button
		>
	</form>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if notice}<p role="status">{notice}</p>{/if}
	{#if data}
		<p class="explanation">
			台账开始记录：{new Date(data.coverage_started_at * 1000).toLocaleString('zh-CN', {
				timeZone: 'Asia/Shanghai'
			})}。此前未采集的用量不计作零。缺少回执或价格的调用不包含在已知估算金额中。
		</p>
		<div class="metrics">
			{#each [['已知估算成本（元）', amount(data.totals.estimated_cny)], ['模型调用', number(data.totals.calls)], ['实报Token', number(data.totals.total_tokens)], ['待核对费用调用', number(data.totals.unpriced_calls)]] as [label, value]}
				<div><span>{label}</span><strong>{value}</strong></div>
			{/each}
		</div>
		<h2>机构与用途汇总</h2>
		<div class="table-scroll">
			<table>
				<thead
					><tr
						><th>机构</th><th>用途</th><th>调用</th><th>输入Token</th><th>输出Token</th><th
							>缓存Token</th
						><th>估算元</th><th>待核对</th></tr
					></thead
				><tbody>
					{#each data.organizations as row}<tr
							><td>{name(row.hospital_id)}</td><td>{labels[row.category]}</td><td
								>{number(row.calls)}</td
							><td>{number(row.input_tokens)}</td><td>{number(row.output_tokens)}</td><td
								>{number(row.cached_tokens)}</td
							><td>{amount(row.estimated_cny)}</td><td>{number(row.unpriced_calls)}</td></tr
						>{/each}
					{#if !data.organizations.length}<tr><td colspan="8">当前条件下尚无调用记录。</td></tr
						>{/if}
				</tbody>
			</table>
		</div>
		<details>
			<summary>每日趋势与任务分布</summary>
			<div class="breakdown">
				<div>
					<h3>每日消耗</h3>
					{#each data.daily as row}<p>
							{row.date} · {number(row.calls)}次 · {number(row.total_tokens)} Token · ¥{amount(
								row.estimated_cny
							)}
						</p>{/each}
				</div>
				<div>
					<h3>任务分布</h3>
					{#each data.tasks as row}<p>
							{taskLabels[row.task] ?? row.task} · {number(row.calls)}次 · ¥{amount(
								row.estimated_cny
							)}
						</p>{/each}
				</div>
			</div>
		</details>
		<h2>机构月预算与用途</h2>
		<p class="explanation">
			预算统计本月客户使用的已知估算成本；开发测试单列。仅提醒，不自动停止诊断或切换模型；有待核对调用时仍可能产生额外成本。
		</p>
		{#each data.settings as setting}
			<p class:warning={['warning', 'exceeded'].includes(setting.budget_status)}>
				{name(setting.hospital_id)} · 本月客户使用 ¥{amount(setting.monthly_customer_estimated_cny)}
				{#if setting.monthly_budget_cny !== null}
					/ 预算 ¥{amount(setting.monthly_budget_cny)}{/if}
				{#if setting.budget_status === 'exceeded'}
					· 已达到预算{:else if setting.budget_status === 'warning'}
					· 接近预算{/if}
				{#if setting.monthly_customer_unpriced_calls}
					· {setting.monthly_customer_unpriced_calls}次费用待核对{/if}
			</p>
		{/each}
		<form class="filters" on:submit|preventDefault={save}>
			<label
				>配置机构<select bind:value={configHospital} on:change={selectConfig} required
					><option value="">请选择机构</option>{#each organizations as org}<option value={org.id}
							>{org.name}</option
						>{/each}</select
				></label
			>
			<label
				>后续调用用途<select bind:value={configCategory}
					>{#each Object.entries(labels) as [id, label]}<option value={id}>{label}</option
						>{/each}</select
				></label
			>
			<label
				>月预算（元，可留空）<input type="text" inputmode="decimal" bind:value={budget} /></label
			>
			<label
				>提醒比例（%）<input type="number" min="1" max="100" bind:value={warning} required /></label
			>
			<button class="primary" disabled={!configHospital || busy}>保存配置</button>
		</form>
		<details>
			<summary>实际调用明细（{data.total}次）</summary>
			<div class="table-scroll">
				<table>
					<thead
						><tr
							><th>发生时间</th><th>机构／任务</th><th>状态</th><th>实报Token</th><th>估算元</th
							></tr
						></thead
					><tbody>
						{#each data.calls as row}<tr
								><td
									>{new Date(row.started_at * 1000).toLocaleString('zh-CN', {
										timeZone: 'Asia/Shanghai'
									})}<small>{row.id}</small></td
								><td
									>{name(row.hospital_id)}<small
										>{taskLabels[row.task] ?? row.task} · {row.model}</small
									></td
								><td
									>{statusLabels[row.status] ?? row.status}<small
										>{row.coverage === 'reported' ? '已回报用量' : '用量待核对'}</small
									></td
								><td>{row.usage.total_tokens ?? '—'}</td><td
									>{row.estimated_nano_cny === null
										? '待核对'
										: amount(row.estimated_nano_cny / 1e9)}</td
								></tr
							>{/each}
					</tbody>
				</table>
			</div>
			<div class="pages">
				<button
					on:click={() => load(Math.max(0, data.offset - data.limit))}
					disabled={!data.offset || busy}>上一页</button
				><span
					>{data.total ? data.offset + 1 : 0}—{Math.min(data.offset + data.limit, data.total)} / {data.total}</span
				><button
					on:click={() => load(data.offset + data.limit)}
					disabled={data.offset + data.limit >= data.total || busy}>下一页</button
				>
			</div>
		</details>
	{/if}
</div>

<style>
	.usage {
		color: #17332b;
	}
	h1 {
		font-size: 24px;
		font-weight: 650;
	}
	h2 {
		font-size: 19px;
		font-weight: 600;
		margin: 28px 0 12px;
	}
	h3 {
		font-weight: 600;
	}
	.explanation {
		font-size: 16px;
		line-height: 1.7;
		color: #60766b;
		margin: 12px 0;
	}
	.filters {
		display: flex;
		align-items: end;
		flex-wrap: wrap;
		gap: 12px;
		margin: 20px 0;
	}
	label {
		display: flex;
		flex-direction: column;
		gap: 7px;
		font-size: 13px;
		min-width: 140px;
		flex: 1;
	}
	input,
	select,
	button {
		border: 1px solid #cbdcd2;
		border-radius: 10px;
		padding: 10px 12px;
		background: white;
		color: #245746;
		max-width: 100%;
		box-sizing: border-box;
		font-size: 16px;
		min-height: 44px;
	}
	button {
		cursor: pointer;
		flex-shrink: 0;
	}
	.primary {
		background: #245f4e;
		color: white;
	}
	button:disabled {
		opacity: 0.45;
		cursor: default;
	}
	.metrics {
		display: grid;
		grid-template-columns: repeat(4, minmax(0, 1fr));
		gap: 12px;
	}
	.metrics > div {
		background: #f0f6f2;
		border-radius: 12px;
		padding: 18px;
		min-width: 0;
	}
	.metrics span {
		font-size: 13px;
		color: #60766b;
	}
	.metrics strong {
		display: block;
		font-size: 23px;
		margin-top: 8px;
		overflow-wrap: anywhere;
	}
	.table-scroll {
		max-width: 100%;
		overflow-x: auto;
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 13px;
	}
	th,
	td {
		padding: 12px 10px;
		text-align: left;
		border-bottom: 1px solid #e0e9e3;
		vertical-align: top;
		white-space: nowrap;
	}
	small {
		display: block;
		color: #60766b;
		font-size: 11px;
		margin-top: 5px;
	}
	details {
		margin: 22px 0;
		padding: 16px 0;
		border-bottom: 1px solid #e0e9e3;
	}
	summary {
		cursor: pointer;
		font-weight: 600;
	}
	.breakdown {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 20px;
		font-size: 13px;
		margin-top: 16px;
	}
	.breakdown p {
		margin: 9px 0;
	}
	.error {
		color: #9b3026;
	}
	.warning {
		background: #fff3d8;
		border-radius: 8px;
		padding: 10px;
	}
	.pages {
		display: flex;
		align-items: center;
		gap: 12px;
		margin-top: 16px;
		font-size: 13px;
	}
	@media (max-width: 640px) {
		.metrics {
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
		.metrics > div {
			padding: 12px;
		}
		.metrics strong {
			font-size: 19px;
		}
		.filters {
			display: grid;
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
		label {
			min-width: 0;
		}
		.breakdown {
			grid-template-columns: 1fr;
		}
		.pages {
			flex-wrap: wrap;
		}
	}
</style>
