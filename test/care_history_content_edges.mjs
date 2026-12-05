// Synthetic-only regression cases for historical presentation. No services or models.
import assert from 'node:assert/strict';
import test from 'node:test';
import {
	careResult,
	excerpt,
	readableValue,
	readingItemTitle,
	referenceOnly,
	sourceStatus
} from '../src/lib/utils/careLegacyCards.ts';

test('pre-workflow flat care snapshots keep their original preview and generic reader', () => {
	for (const [kind, field, text] of [
		['wellness', 'wellness_advice_text', '合成旧版康养原文'],
		['treatment_assist', 'medical_record_text', '合成旧版治疗原文']
	]) {
		for (const metadata of [{ recommendation_mode: kind }, { mode: kind }]) {
			const content = { ...metadata, document_status: 'draft', [field]: text };
			assert.equal(careResult(content, kind), null);
			assert.equal(excerpt({ id: kind, kind, content }), text);
		}
	}
});

test('text and narrative care results stay exact rather than inferred from their card kind', () => {
	for (const kind of ['wellness', 'treatment_assist']) {
		const text = '原文 {{user}} G3/G4 K0/P1 mmol/L';
		assert.equal(careResult(text, kind), null);
		assert.equal(careResult({ format: 'narrative', summary: text }, kind), null);
		assert.equal(
			excerpt({ id: kind, kind, content: { format: 'narrative', summary: text } }),
			text
		);
	}
});

test('empty actions do not invent suggestions or an observe/test/refer conclusion', () => {
	const result = careResult({ mode: 'wellness', outcome: 'no_intervention', actions: [] });
	assert.equal(result.label, '原结果：未建议新增干预');
	assert.deepEqual(result.actionTitles, []);
	assert(!result.notice.includes('仅列观察'));
});

test('needs-information and unrecognized source outcomes remain separate', () => {
	assert.equal(
		careResult({ mode: 'treatment_assist', outcome: 'needs_information', actions: [] }).label,
		'原结果：需补充资料'
	);
	const content = { mode: 'wellness', outcome: 'future_source_outcome', actions: [] };
	assert.equal(careResult(content).label, '原结果：未注明方案结论');
	assert.equal(content.outcome, 'future_source_outcome');
});

test('mixed concrete and support actions foreground concrete arrangements without altering source order', () => {
	const content = {
		mode: 'wellness',
		outcome: 'suggestions',
		goal: '合成诊断依据',
		actions: [
			{ modality: 'test', title: '合成检查项目' },
			{ modality: 'diet_nutrition', title: '合成饮食项目' },
			{ modality: 'observe', title: '合成观察项目' }
		]
	};
	const before = JSON.stringify(content);
	assert.deepEqual(careResult(content).actionTitles, ['合成饮食项目']);
	assert.equal(excerpt({ id: 'mixed', kind: 'wellness', content }), '合成饮食项目');
	assert.equal(JSON.stringify(content), before);
});

test('partial historical actions without a title use original task and ignore null entries', () => {
	const result = careResult({
		mode: 'treatment_assist',
		actions: [null, false, { modality: 'refer', task: '合成协作原任务' }]
	});
	assert.deepEqual(result.actionTitles, ['合成协作原任务']);
	assert(result.notice.includes('未列出具体治疗项目'));
});

test('dimension applicability uses the actual source schema enum rather than raw English', () => {
	assert.equal(readableValue('relevant', 'applicability'), '本轮相关');
	assert.equal(readableValue('not_applicable', 'applicability'), '不适用');
	assert.equal(readableValue('insufficient_data', 'applicability'), '资料不足');
});

test('unknown enum values do not become an invented known state', () => {
	assert.equal(readableValue('future_state', 'state'), '原状态未识别（详见来源）');
	assert.equal(readableValue('原记录人工状态', 'status'), '原记录人工状态');
	assert.equal(readableValue('future_modality', 'modality'), '原项目类别未识别（详见来源）');
	assert.equal(sourceStatus({ source_status: 'future_source_state' }), '原状态未识别（详见来源）');
});

test('dose units, zero, booleans and clinical notation remain legible and unmodified', () => {
	assert.equal(readableValue(0, 'amount'), '0');
	assert.equal(readableValue(false), '否');
	assert.equal(readableValue(true), '是');
	for (const value of ['g', 'mg', 'mmol/L', 'G3/G4', 'K0/P1', '{{user}}', 'CKD G3，孕产史G4/P1'])
		assert.equal(readableValue(value), value);
	assert.equal(readableValue('per_administration', 'dose_basis'), '每次');
	assert.equal(readableValue('per_day', 'dose_basis'), '每日');
	assert.equal(readableValue('per_preparation', 'dose_basis'), '每剂');
});

test('reference-only objects are recognized without swallowing original explanations', () => {
	assert.equal(referenceOnly(null), false);
	assert.equal(referenceOnly([]), false);
	assert.equal(referenceOnly({}), false);
	assert(referenceOnly([{ fact_id: 'synthetic', version: 1, digest: 'synthetic' }]));
	assert(!referenceOnly([{ fact_id: 'synthetic', explanation: '合成原解释' }]));
});

test('known dimension labels and fallback labels do not expose internal IDs', () => {
	assert.equal(readingItemTitle({ id: 'zang_fu' }, 0), '脏腑辨证');
	assert.equal(readingItemTitle({ id: 'unknown_dimension_id' }, 0), '第 1 项');
	assert.equal(readingItemTitle({ id: 'synthetic', title: '原项目名称' }, 2), '原项目名称');
});
