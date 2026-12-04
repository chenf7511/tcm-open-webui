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
	historyStatuses[item.source_status] ?? `原状态：${item.source_status}`;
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
