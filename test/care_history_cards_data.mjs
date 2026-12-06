import assert from 'node:assert/strict';
import {
	historyGroups,
	excerpt,
	recordLabel,
	careResult,
	readableValue,
	readingItemTitle,
	referenceOnly
} from '../src/lib/utils/careLegacyCards.ts';
import results from './fixtures/careStructuredResults.json' with { type: 'json' };
import { historyFixture } from './fixtures/careLegacyCards.mjs';
const source = historyFixture().documents;
const before = structuredClone(source);
const groups = historyGroups(source);
assert.equal(groups.length, 3);
assert.equal(groups[0].number, 3);
assert.equal(groups[0].cards.length, 3);
const second = groups.find((group) => group.number === 2);
assert.equal(second.cards.find((card) => card.kind === 'wellness').records.length, 3);
assert.equal(second.cards.find((card) => card.kind === 'wellness').records[0].document_version, 3);
assert(second.trial);
assert.deepEqual(source, before);
const duplicatedId = [{ ...source[0], archive_id: 'another' }, source[0]];
assert.equal(historyGroups(duplicatedId).length, 2);
assert.equal(
	historyGroups([
		{ id: 'a', kind: 'wellness', content: 'same' },
		{ id: 'b', kind: 'wellness', content: 'same' }
	]).length,
	2
);
assert.equal(historyGroups([{ id: 'x', kind: 'wellness', content: 'undated' }])[0].visit, false);
assert.equal(historyGroups([{ id: 'x', kind: 'wellness', content: 'undated' }])[0].date, null);
assert.equal(
	excerpt({
		id: 'x',
		kind: 'reasoning',
		content: { format: 'narrative', summary: '原样 {{user}}' }
	}),
	'原样 {{user}}'
);
assert(
	!recordLabel({ id: 'x', kind: 'wellness', content: 'x', source_revision: 103 }).includes(
		'原版本 103'
	)
);
console.log(
	'PASS: encounter/version separation, current default, cross-archive and undated identity, original excerpt, archive revision is not document version'
);
for (const [key, content] of Object.entries(results)) {
	if (key === 'reasoning') continue;
	const original = JSON.stringify(content);
	const preview = excerpt({ id: key, kind: content.mode, content });
	assert(preview.includes(content.title));
	assert(preview.includes(content.actions[0].title));
	assert(
		!preview.includes(content.goal),
		'Card previews must foreground arrangements, not diagnostic goals'
	);
	const result = careResult(content, content.mode);
	assert(result.label.includes(key.endsWith('_hold') ? '暂缓' : '已列出'));
	assert.equal(result.notice.includes('未列出具体'), key.endsWith('_hold'));
	assert.equal(
		JSON.stringify(content),
		original,
		'Presentation must never mutate original results'
	);
}
assert.equal(readableValue('specified', 'state'), '已明确');
assert.equal(readableValue('not_applicable', 'state'), '不适用');
assert.equal(readableValue('insufficient_data', 'status'), '资料不足');
assert.equal(readableValue('herbal', 'modality'), '中药方药');
assert.equal(readableValue('test', 'modality'), '检查');
assert.equal(readableValue('CM-D', 'code'), '其他疾病的可能');
assert.equal(readingItemTitle({ id: 'eight_principles' }, 0), '八纲辨证');
assert.equal(readingItemTitle({ id: 'unrecognized-internal-id' }, 1), '第 2 项');
assert(referenceOnly([{ fact_id: 'original-id', digest: 'original-hash', version: 2 }]));
assert(!referenceOnly({ fact_id: 'original-id', explanation: '原解释' }));
assert.equal(
	readableValue('G3/G4、K0/P1；mmol/L；g；mg；{{user}}'),
	'G3/G4、K0/P1；mmol/L；g；mg；{{user}}'
);
assert.equal(readableValue(0, 'amount'), '0');
assert.equal(careResult({ format: 'narrative', summary: '原文' }, 'wellness'), null);
console.log(
	'PASS: kind-specific arrangements, historical pause distinction, Chinese enums and headings, clinical notation/zero/unit preservation, references without ID noise, source immutability'
);
