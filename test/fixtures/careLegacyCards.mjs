import results from './careStructuredResults.json' with { type: 'json' };
export function historyFixture() {
	const docs = [];
	for (const encounter of [1, 2, 3]) {
		for (const kind of ['reasoning', 'wellness', 'treatment_assist']) {
			for (
				let version = 1;
				version <= (encounter === 2 && kind === 'wellness' ? 3 : 1);
				version++
			) {
				let content;
				if (kind === 'reasoning')
					content =
						encounter === 1
							? structuredClone(results.reasoning)
							: {
									format: 'narrative',
									summary:
										'合成中西医诊断原文\n\n**完整段落**\n原样模板 {{user}}\n' +
										'完整正文。'.repeat(60)
								};
				else {
					content = structuredClone(
						results[
							encounter === 1 ? (kind === 'wellness' ? 'wellness_hold' : 'treatment_hold') : kind
						]
					);
					if (kind === 'wellness' && encounter !== 1) content.title = `合成康养版本${version}`;
				}
				docs.push({
					id: `fixture:${encounter}:${kind}:${version}`,
					archive_id: 'fixture-archive',
					encounter_id: `visit-${encounter}`,
					encounter_number: encounter,
					encounter_type: encounter === 1 ? 'initial' : 'followup',
					is_current_encounter: encounter === 3,
					functional_trial: true,
					document_version: version,
					created_at: `2026-11-${String(10 + encounter).padStart(2, '0')}T01:0${version}:00Z`,
					kind,
					title: {
						reasoning: '中西医诊断与鉴别',
						wellness: '康养方案',
						treatment_assist: '治疗辅助'
					}[kind],
					content,
					source_status: kind === 'treatment_assist' ? 'withdrawn' : 'draft',
					source: '合成历史来源',
					source_revision: 9,
					source_path: `synthetic.${encounter}.${kind}.${version}`,
					content_sha256: 'a'.repeat(64),
					raw_output: null,
					confirmations:
						kind === 'reasoning'
							? [
									{ clinical: false, scope: 'functional_trial_draft_selection' },
									{ scope: 'doctor_confirmed_current_model', confirmed_at: '2026-11-13T01:01:00Z' }
								]
							: []
				});
			}
		}
	}
	return { documents: docs, has_legacy_sources: true };
}
