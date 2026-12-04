import assert from 'node:assert/strict';
import { historyGroups, excerpt, recordLabel } from '../src/lib/utils/careLegacyCards.ts';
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
