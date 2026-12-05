<script lang="ts">
	import Markdown from '$lib/components/chat/Messages/Markdown.svelte';
	import {
		careResult,
		readableValue,
		readingItemTitle,
		technicalField,
		referenceOnly
	} from '$lib/utils/careLegacyCards';
	export let value: any;
	export let label = '';
	export let navigation = false;
	export let kind = '';
	export let fieldKey = '';
	let selectedSection = '__default';
	let selectedItem = 0;
	const names: Record<string, string> = {
		__care_basis: '原记录的目标与依据',
		amount: '数值',
		detail: '补充说明',
		clinical_summary: '诊疗概要',
		clinical_diagnosis: '诊断分析',
		current_pathogenesis_text: '当前病机',
		tcm10d_synthesis_text: '十辨综合分析',
		evidence_gaps_text: '证据缺口',
		medical_record_text: '诊疗记录',
		medical_record_fields: '原诊疗记录字段',
		disposition_text: '处理意见',
		followup_text: '随访安排',
		followup_plan: '随访计划',
		wellness_advice_text: '康养建议',
		wellness_items: '康养项目',
		prescription_name: '方名',
		prescription_usage: '用法',
		prescription_remarks: '组方说明',
		prescription_preparation: '制备要求',
		herbal_items: '药物项目',
		treatment_order_items: '治疗项目',
		treatment_strategy: '治疗思路',
		safety_notes: '风险说明',
		prescription_evidence_chain: '方药依据',
		document_status: '原方案状态',
		recommendation_mode: '原方案类型',
		herbal_items_text: '药物说明',
		treatment_items_text: '治疗说明',
		document_generated_at: '原生成时间',
		summary: '综合分析',
		western_diagnosis: '西医诊断',
		western_differential: '西医鉴别诊断',
		tcm_diagnosis: '中医诊断',
		tcm_pattern: '中医证候',
		patient_goals: '健康目标',
		safety_goal: '安全目标',
		dimensions: '辨证维度',
		relevant_dimensions: '相关辨证维度',
		interpretation: '分析',
		applicability: '适用情况',
		problem_models: '问题分析',
		integrative_model: '综合判断',
		name: '名称',
		status: '原状态',
		diagnosis: '诊断判断',
		mechanism_chain: '病机链',
		supporting: '支持依据',
		contradicting: '不一致依据',
		missing: '待补充信息',
		competitors: '竞争解释',
		explanation: '说明',
		would_change: '判断改变条件',
		non_unique_reason: '非唯一解释',
		unexplained: '未解释情况',
		failure_conditions: '判断失效条件',
		next_evidence: '下一步证据',
		confidence_note: '可信程度说明',
		prediction: '预期变化',
		observation_window: '观察周期',
		shared_mechanisms: '共同机制',
		independent_branches: '独立问题',
		interactions: '相互影响',
		priority_problem_ids: '问题优先顺序',
		priority_problem_numbers: '问题优先顺序',
		overall_strategy_note: '整体思路',
		validity_note: '适用期限说明',
		title: '名称',
		goal: '方案目标',
		overall_strategy: '整体策略',
		actions: '具体项目',
		outcome: '原方案结论',
		information_needed: '待补充资料',
		continuity: '与原方案的衔接',
		task: '执行内容',
		modality: '项目类别',
		treatment_principle: '治疗原则',
		rationale: '依据',
		evidence: '证据',
		expected_benefit: '预期收益',
		benefit_window: '观察时间',
		harms_and_burdens: '风险与负担',
		contraindications: '禁忌',
		interaction_notes: '相互作用',
		stop_conditions: '停止条件',
		no_intervention_option: '不干预选项',
		alternatives: '替代选项',
		collaboration: '协作要求',
		parameters: '执行参数',
		timing: '时间安排',
		frequency: '频次',
		quantity: '每次用量或时长',
		temperature: '温度',
		duration: '总周期',
		monitoring: '监测',
		state: '原记录状态',
		value: '数值',
		unit: '单位',
		period_value: '周期数值',
		period_unit: '周期单位',
		minimum_c: '最低温度',
		maximum_c: '最高温度',
		reason: '说明',
		formula: '方药参考',
		name_or_strategy: '方名或组方思路',
		ingredients: '药物组成',
		preparation: '炮制',
		route: '途径',
		dose: '用量',
		dose_basis: '计量依据',
		role: '作用',
		purpose: '目的',
		risk_notes: '风险说明',
		adjustment_logic: '加减思路',
		preparation_method: '制备方法',
		administration: '用法',
		procedure: '操作参考',
		sites: '部位与穴位',
		location: '位置',
		operation: '操作',
		technique: '手法',
		practitioner_requirements: '执行人员要求',
		source_notes: '来源说明',
		knowledge_refs: '原知识引用',
		problem_ids: '关联问题',
		target_problem_ids: '目标问题',
		code: '原分类',
		id: '原标识',
		action_id: '项目标识',
		problem_id: '问题标识',
		ref_id: '依据标识',
		text: '原文',
		note: '说明',
		content: '正文'
	};
	const present = (item: any) =>
		item !== null &&
		item !== undefined &&
		item !== '' &&
		!(Array.isArray(item) && !item.length) &&
		!(typeof item === 'object' && !Object.keys(item).length);
	const container = (item: any) => item !== null && typeof item === 'object';
	const itemTitle = readingItemTitle;
	const fieldName = (key: string) =>
		names[key] ?? (/[\u3400-\u9fff]/.test(key) ? key : '其他原记录字段');
	$: entries = (
		Array.isArray(value)
			? value.map((item, index) => [String(index), item])
			: value && typeof value === 'object'
				? Object.entries(value).filter(([key]) => !technicalField(key))
				: []
	) as [string, any][];
	$: care = navigation ? careResult(value, kind) : null;
	$: readingEntries = care
		? ([
				['actions', value.actions],
				[
					'__care_basis',
					{ title: value.title, goal: value.goal, overall_strategy: value.overall_strategy }
				],
				...entries.filter(
					([key]) => !['actions', 'title', 'goal', 'overall_strategy', 'outcome'].includes(key)
				)
			] as [string, any][])
		: entries;
	$: filled = readingEntries.filter(([, item]) => present(item));
	$: narrative = value?.format === 'narrative' && typeof value.summary === 'string';
	$: chapters = filled.filter(
		([, item]) => container(item) || (typeof item === 'string' && item.length > 1000)
	);
	$: overview = filled.filter(([key]) => !chapters.some(([chapter]) => chapter === key));
	$: activeSection =
		care && selectedSection === '__default' && chapters.some(([key]) => key === 'actions')
			? 'actions'
			: selectedSection === '__overview' && overview.length
				? '__overview'
				: chapters.some(([key]) => key === selectedSection)
					? selectedSection
					: overview.length
						? '__overview'
						: chapters[0]?.[0];
	$: sectionValue =
		activeSection === '__overview'
			? Object.fromEntries(overview)
			: filled.find(([key]) => key === activeSection)?.[1];
	$: compact =
		!Array.isArray(value) &&
		filled.length <= 6 &&
		filled.every(([, item]) => !container(item) && String(item).length < 140);
	$: objectList =
		Array.isArray(value) &&
		value.length > 0 &&
		value.every((item) => container(item) && !Array.isArray(item));
	$: itemIndex = Array.isArray(value) ? Math.min(selectedItem, Math.max(0, value.length - 1)) : 0;
</script>

{#if navigation && !narrative && value && typeof value === 'object' && !Array.isArray(value)}
	<div class="document-wrapper">
		{#if care}<div class="care-conclusion" aria-label="原方案结论">
				<strong>{care.label}</strong>
				<p>{care.notice}</p>
			</div>{/if}
		<div class="document-layout">
			<nav aria-label="内容章节">
				{#if overview.length}<button
						type="button"
						aria-pressed={activeSection === '__overview'}
						class:chosen={activeSection === '__overview'}
						on:click={() => (selectedSection = '__overview')}>内容概览</button
					>{/if}
				{#each chapters as [key]}
					<button
						type="button"
						aria-pressed={activeSection === key}
						class:chosen={activeSection === key}
						on:click={() => (selectedSection = key)}>{fieldName(key)}</button
					>
				{/each}
			</nav>
			<div class="chapter-body">
				<h3>
					{activeSection === '__overview' ? '内容概览' : fieldName(activeSection)}
				</h3>
				{#key activeSection}<svelte:self
						value={sectionValue}
						fieldKey={activeSection}
						navigation={false}
					/>{/key}
			</div>
		</div>
	</div>
{:else if narrative}
	<div class="reading-text prose dark:prose-invert max-w-none" class:scrolling={navigation}>
		<Markdown
			content={value.summary}
			verbatim={true}
			allowHtml={false}
			allowRemoteContent={false}
			allowEmbeds={false}
			editCodeBlock={false}
		/>
	</div>
{:else if referenceOnly(value)}
	{#if label}<strong class="section-label">{label}</strong>{/if}
	<p class="reference-note">
		原记录关联了{Array.isArray(value) ? value.length : 1}条资料引用，编号与版本可在来源页查看。
	</p>
{:else if value !== null && typeof value === 'object'}
	{#if label}<strong class="section-label">{label}</strong>{/if}
	{#if objectList}
		<div class="array-reader">
			<div class="item-tabs" aria-label={label || '选择项目'}>
				{#each value as item, index}<button
						type="button"
						title={itemTitle(item, index)}
						aria-pressed={itemIndex === index}
						class:chosen={itemIndex === index}
						on:click={() => (selectedItem = index)}>{itemTitle(item, index)}</button
					>{/each}
			</div>
			{#key itemIndex}<div class="item-detail">
					<svelte:self value={value[itemIndex]} navigation={false} />
				</div>{/key}
		</div>
	{:else if compact}
		<dl class="compact-fields">
			{#each filled as [key, item]}<div>
					<dt>{fieldName(key)}</dt>
					<dd>{readableValue(item, key)}</dd>
				</div>{/each}
		</dl>
	{:else}
		<div class="field-grid" class:scalar-list={Array.isArray(value)}>
			{#each filled as [key, item]}
				<section class="field" class:wide={container(item) || String(item).length > 140}>
					<svelte:self
						value={item}
						label={Array.isArray(value) ? '' : fieldName(key)}
						fieldKey={Array.isArray(value) ? fieldKey : key}
						navigation={false}
					/>
				</section>
			{/each}
		</div>
	{/if}
{:else if present(value)}
	{#if label}<strong class="section-label">{label}</strong>{/if}
	<div class="reading-text prose dark:prose-invert max-w-none" class:scrolling={navigation}>
		<Markdown
			content={readableValue(value, fieldKey)}
			verbatim={true}
			allowHtml={false}
			allowRemoteContent={false}
			allowEmbeds={false}
			editCodeBlock={false}
		/>
	</div>
{/if}

<style>
	.document-wrapper {
		display: flex;
		flex-direction: column;
		height: 100%;
		min-height: 0;
	}
	.care-conclusion {
		flex-shrink: 0;
		padding: 0.8rem 1rem;
		margin-bottom: 1rem;
		background: #f5f5eb;
		border: 1px solid #e5e6d7;
		border-radius: 0.7rem;
		font-size: 0.85rem;
		line-height: 1.7;
		color: #5e684c;
	}
	.care-conclusion p {
		margin: 0.3rem 0 0;
	}
	.reference-note {
		font-size: 0.85rem;
		line-height: 1.7;
		color: #667b70;
	}
	:global(.dark) .care-conclusion {
		background: #353a28;
		color: #e0e5c9;
		border-color: #566142;
	}
	:global(.dark) .reference-note {
		color: #adc1b4;
	}
	.document-layout {
		display: grid;
		grid-template-columns: 11rem minmax(0, 1fr);
		gap: 1.3rem;
		flex: 1;
		min-height: 0;
	}
	nav {
		overflow: auto;
		display: flex;
		flex-direction: column;
		gap: 0.3rem;
		border-right: 1px solid #e3ebe6;
		padding-right: 0.9rem;
	}
	nav button {
		padding: 0.65rem 0.7rem;
		border-radius: 0.55rem;
		text-align: left;
		font-size: 0.85rem;
		color: #63796b;
		line-height: 1.5;
		overflow-wrap: anywhere;
	}
	button.chosen {
		color: #245e4c;
		background: #eaf3ed;
		font-weight: 600;
	}
	button:focus-visible {
		outline: 2px solid #35785b;
		outline-offset: 2px;
	}
	.chapter-body {
		min-width: 0;
		min-height: 0;
		overflow: auto;
		padding: 0 0.4rem 0.8rem 0;
	}
	h3 {
		font-size: 1rem;
		font-weight: 650;
		margin: 0 0 1rem;
		color: #294b3d;
	}
	.section-label {
		display: block;
		color: #536c5d;
		font-size: 0.8rem;
		font-weight: 600;
		margin-bottom: 0.4rem;
	}
	.reading-text {
		font-size: 0.94rem;
		line-height: 1.85;
		overflow-wrap: anywhere;
	}
	.reading-text.scrolling {
		height: 100%;
		overflow: auto;
		padding-right: 0.5rem;
	}
	.field-grid {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 1rem;
	}
	.field {
		min-width: 0;
		margin: 0;
		padding: 0.75rem 0.9rem;
		border: 1px solid #e3ebe6;
		border-radius: 0.65rem;
	}
	.wide {
		grid-column: 1 / -1;
	}
	.scalar-list {
		display: flex;
		flex-wrap: wrap;
		gap: 0.4rem;
	}
	.scalar-list > .field {
		font-size: 0.88rem;
		flex: 1 1 auto;
		padding: 0.4rem 0.6rem;
		background: #f7f9f7;
	}
	.compact-fields {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 0.8rem 1.2rem;
		margin: 0;
	}
	.compact-fields > div {
		min-width: 0;
		padding: 0.65rem 0.75rem;
		border-radius: 0.6rem;
		background: #f5f8f5;
	}
	dt {
		font-size: 0.77rem;
		color: #6a7e70;
		margin-bottom: 0.3rem;
	}
	dd {
		margin: 0;
		font-size: 0.9rem;
		line-height: 1.7;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	.item-tabs {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
		margin-bottom: 1rem;
		max-height: 7rem;
		overflow: auto;
		padding: 0.2rem;
	}
	.item-tabs button {
		border: 1px solid #dce7df;
		border-radius: 0.55rem;
		padding: 0.4rem 0.6rem;
		max-width: 15rem;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		font-size: 0.8rem;
		line-height: 1.5;
	}
	.item-detail {
		border: 1px solid #e1eae4;
		padding: 1rem;
		border-radius: 0.75rem;
	}
	:global(.dark) nav,
	:global(.dark) .field,
	:global(.dark) .item-detail,
	:global(.dark) .item-tabs button {
		border-color: #3c5444;
	}
	:global(.dark) h3,
	:global(.dark) .section-label {
		color: #d5e6db;
	}
	:global(.dark) nav button,
	:global(.dark) dt {
		color: #b0c5b6;
	}
	:global(.dark) .compact-fields > div,
	:global(.dark) .scalar-list > .field {
		background: #263c2d;
	}
	:global(.dark) button.chosen {
		background: #31513d;
		color: #d5e6db;
	}
	@media (max-width: 640px) {
		.document-layout {
			grid-template-columns: minmax(0, 1fr);
			grid-template-rows: auto minmax(0, 1fr);
			gap: 0.9rem;
		}
		nav {
			flex-direction: row;
			border-right: 0;
			border-bottom: 1px solid #e3ebe6;
			padding: 0 0 0.5rem;
			overflow-x: auto;
		}
		nav button {
			white-space: nowrap;
			padding: 0.5rem 0.6rem;
			flex-shrink: 0;
		}
		.field-grid {
			grid-template-columns: 1fr;
			gap: 0.65rem;
		}
		.field {
			padding: 0.7rem;
		}
		.compact-fields {
			gap: 0.65rem;
		}
		.compact-fields > div {
			padding: 0.5rem;
		}
		.item-detail {
			padding: 0.7rem;
		}
		.item-tabs {
			flex-wrap: nowrap;
			max-height: none;
		}
		.item-tabs button {
			flex-shrink: 0;
		}
	}
</style>
