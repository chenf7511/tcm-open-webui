<script lang="ts">
	import Markdown from '$lib/components/chat/Messages/Markdown.svelte';
	export let value: any;
	export let label = '';
	const names: Record<string, string> = {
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
		title: '方案名称',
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
	$: entries = Array.isArray(value)
		? value.map((item, index) => [String(index), item])
		: value && typeof value === 'object'
			? Object.entries(value).filter(([key]) => !['format', 'mode'].includes(key))
			: [];
	const present = (item: any) =>
		item !== null &&
		item !== undefined &&
		item !== '' &&
		!(Array.isArray(item) && !item.length) &&
		!(typeof item === 'object' && !Object.keys(item).length);
</script>

{#if value?.format === 'narrative' && typeof value.summary === 'string'}
	<Markdown
		content={value.summary}
		verbatim={true}
		allowHtml={false}
		allowRemoteContent={false}
		allowEmbeds={false}
		editCodeBlock={false}
	/>
{:else if value !== null && typeof value === 'object'}
	{#if label}<strong>{label}</strong>{/if}
	<div class:nested={!!label}>
		{#each entries as [key, item]}
			{#if present(item)}
				<div class="field">
					<svelte:self
						value={item}
						label={Array.isArray(value) ? `第 ${Number(key) + 1} 项` : (names[key] ?? key)}
					/>
				</div>
			{/if}
		{/each}
	</div>
{:else if present(value)}
	{#if label}<strong>{label}</strong>{/if}
	<Markdown
		content={String(value)}
		verbatim={true}
		allowHtml={false}
		allowRemoteContent={false}
		allowEmbeds={false}
		editCodeBlock={false}
	/>
{/if}

<style>
	strong {
		display: block;
		color: #294a3e;
		font-size: 0.88rem;
		font-weight: 650;
		margin-bottom: 0.25rem;
	}
	.field {
		margin: 0.7rem 0;
	}
	.nested {
		margin: 0.4rem 0 0.8rem;
		padding-left: 0.9rem;
		border-left: 2px solid #edf2ee;
	}
	:global(.dark) strong {
		color: #d5e6db;
	}
	:global(.dark) .nested {
		border-color: #35483b;
	}
</style>
