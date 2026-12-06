/** Source grouping and excerpts only. No clinical inference or adoption. */
export type LegacyDocument = Record<string, any> & { id: string; kind: string; content: any };
export const historyTitles: Record<string, string> = {
	reasoning: '中西医诊断',
	wellness: '康养方案',
	treatment_assist: '治疗辅助',
	clinical_document: '历史方案',
	historical_report: '历史报告'
};
export const historyStatuses: Record<string, string> = {
	draft: '原方案草稿',
	not_recorded: '原采用状态未记录',
	adopted: '原系统标记已采用',
	approved: '原系统标记已批准',
	superseded: '原系统标记已替代',
	withdrawn: '原系统标记已撤回',
	rejected: '原系统标记未采用',
	confirmed: '原系统标记已确认'
};
export const sourceStatus = (item: LegacyDocument) =>
	historyStatuses[item.source_status] ?? '原状态未识别（详见来源）';
const timestamp = (value: unknown) =>
	typeof value === 'string' && Number.isFinite(Date.parse(value)) ? Date.parse(value) : -Infinity;
export const historyDate = (value: string, short = false) => {
	if (!value) return '原时间未记录';
	if (!Number.isFinite(Date.parse(value))) return value;
	return new Date(value).toLocaleString('zh-CN', {
		timeZone: 'Asia/Shanghai',
		year: 'numeric',
		month: '2-digit',
		day: '2-digit',
		hour: '2-digit',
		minute: '2-digit',
		...(short ? {} : { second: '2-digit' })
	});
};
export function recordLabel(item: LegacyDocument) {
	const version = Number.isInteger(item.document_version)
		? `原版本 ${item.document_version}`
		: item.origin === 'legacy_doctor'
			? '医生修订'
			: item.origin === 'legacy_ai'
				? '原AI草稿'
				: '原保存记录';
	return `${version} · ${historyDate(item.created_at, true)}`;
}
export function excerpt(item: LegacyDocument) {
	const value = item.content;
	const care = careResult(value, item.kind);
	if (care)
		return [value.title, care.actionTitles.join('；') || care.notice].filter(Boolean).join('：');
	const text =
		typeof value === 'string'
			? value
			: value?.format === 'narrative'
				? value.summary
				: [
						value?.summary,
						value?.goal,
						value?.overall_strategy,
						value?.clinical_summary,
						value?.wellness_advice_text,
						value?.medical_record_text
					].find((v) => typeof v === 'string' && v.trim());
	if (!text) return '已保留原始结构化内容，可打开完整阅读。';
	return text.length > 180 ? text.slice(0, 180) + '…' : text;
}

const modalities: Record<string, string> = {
	observe: '观察',
	test: '检查',
	refer: '转诊',
	herbal: '中药方药',
	patent_medicine: '中成药',
	acupuncture: '针灸',
	manual_therapy: '推拿与手法',
	diet_nutrition: '饮食营养',
	sleep_exercise_emotion: '作息、活动与情绪',
	modern_medicine_collaboration: '中西医协作',
	other: '其他项目'
};
const dimensions: Record<string, string> = {
	eight_principles: '八纲辨证',
	zang_fu: '脏腑辨证',
	qi_blood_fluids: '气血津液辨证',
	six_channels: '六经辨证',
	wei_qi_ying_xue: '卫气营血辨证',
	triple_burner: '三焦辨证',
	etiology: '病因辨析',
	meridians: '经络辨证',
	constitution_wuyun: '体质与五运六气',
	pathogenesis: '病机分析'
};
const states: Record<string, string> = {
	specified: '已明确',
	not_applicable: '不适用',
	unknown: '未明确',
	supported: '证据支持',
	weakened: '证据较弱',
	conflict: '存在矛盾',
	unidentifiable: '暂不能确定',
	insufficient_data: '资料不足'
};
const systemTerms: Record<string, string> = {
	G0: '身份与同意核查',
	G1: '安全风险核查',
	G2: '资料适用核查',
	G3: '诊断审核',
	G4: '方案审核',
	G5: '执行与随访核查',
	G6: '临床运行审核',
	'CM-D': '其他疾病的可能',
	'CM-N': '病程或周期的自然变化',
	'CM-A': '实际用药和执行情况',
	'CM-C': '其他治疗或因素的影响',
	'CM-B': '测量或认知偏差',
	'CM-T': '治疗作用或非特异影响',
	'CM-I': '治疗伤害或相互作用',
	approved_knowledge: '经审核知识',
	knowledge_refs: '知识引用',
	system_runtime: '系统运行条件',
	missing_domains: '尚未收集的资料',
	scope_conditions: '本次分析的限制条件',
	functional_trial_draft_selection: '功能测试选定草稿'
};
const technicalKeys = new Set([
	'format',
	'mode',
	'action_id',
	'problem_id',
	'problem_ids',
	'target_problem_ids',
	'priority_problem_ids',
	'priority_problem_numbers',
	'knowledge_refs',
	'ref_id',
	'fact_id',
	'digest',
	'encounter_id',
	'id',
	'kind',
	'scope',
	'version'
]);
export const technicalField = (key: string) => technicalKeys.has(key);
export const readingItemTitle = (item: any, index: number) =>
	item?.title ||
	item?.name ||
	item?.name_or_strategy ||
	dimensions[item?.id] ||
	`第 ${index + 1} 项`;
export function readableValue(value: unknown, field = ''): string {
	if (typeof value === 'boolean') return value ? '是' : '否';
	const text = String(value);
	if (field === 'modality') return modalities[text] ?? '原项目类别未识别（详见来源）';
	if (['state', 'status', 'document_status', 'draft_status'].includes(field))
		return (
			states[text] ??
			historyStatuses[text] ??
			(/[\u3400-\u9fff]/.test(text) ? text : '原状态未识别（详见来源）')
		);
	if (
		field === 'applicability' &&
		['relevant', 'not_applicable', 'insufficient_data'].includes(text)
	)
		return text === 'relevant' ? '本轮相关' : states[text];
	if (field === 'outcome')
		return (
			(
				{
					suggestions: '已列出建议',
					needs_information: '需补充资料',
					safety_hold: '暂缓干预',
					no_intervention: '本次未建议新增干预'
				} as Record<string, string>
			)[text] ?? '原结果结论未识别（详见来源）'
		);
	if (field === 'recommendation_mode') return historyTitles[text] ?? '原类型未识别（详见来源）';
	if (field === 'dose_basis')
		return (
			(
				{
					per_administration: '每次',
					per_day: '每日',
					per_preparation: '每剂',
					unknown: '未明确'
				} as Record<string, string>
			)[text] ?? '原计量依据未识别（详见来源）'
		);
	if (field === 'code')
		return systemTerms[text] ?? (/[^\x00-\x7F]/.test(text) ? text : '原分类编号（详见来源）');
	// Only unambiguous system identifiers are expanded in structured prose.
	// G3/G4/K0/P1 can also be clinical notation, so never replace them globally.
	return text
		.replace(/system_runtime\.clinical\s*=\s*false/g, '原系统标记：尚未获临床使用授权')
		.replace(
			/\b(?:approved_knowledge|knowledge_refs|system_runtime|missing_domains|scope_conditions|functional_trial_draft_selection)\b/g,
			(code) => systemTerms[code]
		);
}
export function referenceOnly(value: any): boolean {
	if (Array.isArray(value)) return value.length > 0 && value.every(referenceOnly);
	return (
		!!value &&
		typeof value === 'object' &&
		Object.keys(value).length > 0 &&
		Object.keys(value).every(technicalField)
	);
}
export function careResult(value: any, kind = '') {
	if (
		!value ||
		typeof value !== 'object' ||
		value.format === 'narrative' ||
		!['wellness', 'treatment_assist'].includes(kind || value.mode) ||
		(!Array.isArray(value.actions) && typeof value.outcome !== 'string')
	)
		return null;
	const mode = kind || value.mode;
	const actions = Array.isArray(value.actions)
		? value.actions.filter((action: any) => action && typeof action === 'object')
		: [];
	const principal = new Set(
		mode === 'wellness'
			? ['diet_nutrition', 'sleep_exercise_emotion']
			: [
					'herbal',
					'patent_medicine',
					'acupuncture',
					'manual_therapy',
					'modern_medicine_collaboration'
				]
	);
	const concrete = actions.filter((a: any) => principal.has(a.modality));
	const labels: Record<string, string> = {
		safety_hold: mode === 'wellness' ? '原结果：暂缓康养干预' : '原结果：暂缓治疗干预',
		needs_information: '原结果：需补充资料',
		no_intervention: '原结果：未建议新增干预',
		suggestions: mode === 'wellness' ? '原结果：已列出康养建议' : '原结果：已列出治疗辅助建议'
	};
	const supportOnly =
		actions.length > 0 &&
		actions.every((a: any) => ['observe', 'test', 'refer'].includes(a.modality));
	return {
		label: labels[value.outcome] ?? '原结果：未注明方案结论',
		notice:
			supportOnly && !concrete.length
				? `原记录仅列观察、检查和转诊安排，未列出具体${mode === 'wellness' ? '康养干预' : '治疗'}项目。`
				: '以下为原记录保存的安排与原文，沿用其原有状态。',
		actionTitles: (concrete.length ? concrete : actions)
			.map((a: any) => a.title || a.task)
			.filter((v: any) => typeof v === 'string' && v.trim())
	};
}
export function historyGroups(documents: LegacyDocument[]) {
	const groups = new Map<string, any>();
	for (const item of documents) {
		// Two archives may use the same source encounter ID. Undated records
		// without stable IDs remain separate, never merged by their text.
		const key = `${item.archive_id ?? item.source_digest ?? 'legacy'}:${item.encounter_id ?? item.id}`;
		if (!groups.has(key))
			groups.set(key, {
				key,
				documents: [],
				number: item.encounter_number,
				type: item.encounter_type,
				startedAt: item.encounter_started_at,
				current: false,
				trial: false
			});
		const group = groups.get(key);
		group.documents.push(item);
		group.current ||= item.is_current_encounter === true;
		group.trial ||= item.functional_trial === true;
	}
	return Array.from(groups.values())
		.map((group) => {
			const byKind = new Map<string, LegacyDocument[]>();
			for (const item of group.documents) {
				if (!byKind.has(item.kind)) byKind.set(item.kind, []);
				byKind.get(item.kind)!.push(item);
			}
			const cards = Array.from(byKind, ([kind, records]) => {
				records.sort((a, b) =>
					Number.isInteger(a.document_version) &&
					Number.isInteger(b.document_version) &&
					a.document_version !== b.document_version
						? b.document_version - a.document_version
						: timestamp(b.created_at) - timestamp(a.created_at) || a.id.localeCompare(b.id)
				);
				return { kind, records };
			}).sort(
				(a, b) =>
					Object.keys(historyTitles).indexOf(a.kind) - Object.keys(historyTitles).indexOf(b.kind)
			);
			const times = group.documents
				.map((d: LegacyDocument) => timestamp(d.created_at))
				.filter(Number.isFinite);
			const date =
				group.startedAt || (times.length ? new Date(Math.min(...times)).toISOString() : null);
			const visit = Number.isInteger(group.number) || ['initial', 'followup'].includes(group.type);
			const title = `${Number.isInteger(group.number) ? `第${group.number}次 · ` : ''}${group.type === 'initial' ? '初诊' : group.type === 'followup' ? '复诊' : visit ? '就诊记录' : '历史资料'}`;
			return {
				...group,
				cards,
				date,
				visit,
				title,
				latestAt: times.length ? Math.max(...times) : -Infinity
			};
		})
		.sort(
			(a, b) =>
				Number(b.current) - Number(a.current) ||
				b.latestAt - a.latestAt ||
				a.key.localeCompare(b.key)
		);
}
