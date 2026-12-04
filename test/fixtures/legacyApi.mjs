import { historyFixture } from './careLegacyCards.mjs';
export async function hospitalRequest(path) { if (!path.endsWith('/legacy-conversation')) throw Error('Unexpected test operation'); return structuredClone(historyFixture()); }
