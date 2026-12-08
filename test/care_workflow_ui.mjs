import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile, mkdir, writeFile, rm } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import ts from 'typescript';
import { compile } from 'svelte/compiler';
import { render } from 'svelte/server';

const directory = resolve('.private/workflow-render-test');
await mkdir(directory, { recursive: true });
const strip = (source) => source.replace(/<script lang="ts">([\s\S]*?)<\/script>/,
  (_, code) => `<script>${ts.transpileModule(code, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, verbatimModuleSyntax: true
  } }).outputText}</script>`);
const source = await readFile('src/lib/components/chat/CareWorkflowState.svelte', 'utf8');
const compiled = compile(strip(source), { generate: 'server', filename: 'CareWorkflowState.svelte' });
const modulePath = resolve(directory, 'Workflow.mjs');
await writeFile(modulePath, compiled.js.code);
const Component = (await import(pathToFileURL(modulePath).href)).default;
const state = {
  version: 'synthetic', sha256: 'frozen-sha',
  adopted_plan: { id: 'p', body: '只采用记录；<script>恶意标记</script>\n未采用药物。',
    adopted_by: '同名医护', adopted_at: 2 },
  followups: [{ id: 't', plan_id: 'p', question: '记录实际情况', due_at: 3, status: 'completed',
    response: { body: '只记录一次，尚无疗效证据。', author: '同名医护', recorded_at: 4 } }],
  expert_reviews: [{ id: 'e', version: 1, delivered_at: 5, comparison: 'matched',
    clinical_use: 'selected', clinical_note: '仅使用记录部分，其余未采用。' }]
};

test('server-authored records render verbatim, escape markup and preserve partial use', () => {
  const { body } = render(Component, { props: { state } });
  assert.match(body, /只采用记录；&lt;script>恶意标记&lt;\/script>/);
  assert.match(body, /未采用药物/);
  assert.match(body, /反馈已保存/);
  assert.match(body, /只记录一次，尚无疗效证据/);
  assert.match(body, /仅使用记录部分，其余未采用/);
  assert.doesNotMatch(body, /<script>/);
  assert.doesNotMatch(body, /治疗已完成[^或]/);
});

test('historical reports use their frozen props even after live state changes', () => {
  const frozen = structuredClone(state);
  state.adopted_plan.body = '新的采用正文';
  const { body } = render(Component, { props: { state: frozen, historical: true } });
  assert.match(body, /本次生成时的平台记录/);
  assert.match(body, /只采用记录/);
  assert.doesNotMatch(body, /新的采用正文/);
});

test('empty archives show missing records without inventing adoption or expert use', () => {
  const { body } = render(Component, { props: { state: {
    version: 'synthetic', sha256: 'empty-sha', adopted_plan: null, followups: [], expert_reviews: []
  } } });
  assert.match(body, /当前采用与跟进记录/);
  assert.match(body, /尚无平台采用记录/);
  assert.match(body, /尚无平台跟进记录/);
  assert.doesNotMatch(body, /专家意见使用记录|展开全部记录|反馈已保存/);
});

test('pending, cancelled and closed followups keep distinct labels and historical plan scope', () => {
  const fixture = structuredClone(state);
  fixture.expert_reviews = [];
  fixture.followups = [
    { ...state.followups[0], id: 'pending', status: 'pending', response: null },
    { ...state.followups[0], id: 'cancelled', status: 'cancelled', response: { body: '', author: 'operator', recorded_at: 4 } },
    { ...state.followups[0], id: 'closed', status: 'completed', response: null, plan_id: 'earlier-plan' }
  ];
  const { body } = render(Component, { props: { state: fixture } });
  assert.match(body, /待跟进/);
  assert.match(body, /已取消/);
  assert.match(body, /已关闭，未见回执/);
  assert.equal(body.match(/历史方案跟进/g)?.length, 1);
  assert.doesNotMatch(body, /反馈已保存|<blockquote/);
});

test('expert delivery, comparison and clinical decisions remain separate and escape notes', () => {
  const fixture = structuredClone(state);
  fixture.followups = [];
  fixture.expert_reviews = [
    { ...state.expert_reviews[0], id: 'mismatch', comparison: 'mismatch', clinical_use: 'declined', clinical_note: '<img src=x onerror=alert(1)>原文' },
    { ...state.expert_reviews[0], id: 'pending', comparison: 'pending', clinical_use: 'unreviewed', clinical_note: '' }
  ];
  const { body } = render(Component, { props: { state: fixture } });
  assert.match(body, /内容存在差异/);
  assert.match(body, /已记录不使用/);
  assert.match(body, /内容待核对/);
  assert.match(body, /尚无临床使用决定/);
  assert.match(body, /&lt;img src=x onerror=alert\(1\)>原文/);
  assert.doesNotMatch(body, /<img|内容已核对|已记录临床使用范围/);
  assert.equal(body.match(/<blockquote/g)?.length, 1);
});

test('long collections initially show five records from each list and disclose full counts', () => {
  const fixture = structuredClone(state);
  fixture.followups = Array.from({ length: 62 }, (_, n) => ({ ...state.followups[0], id: `t-${n}`, question: `FOLLOWUP-${n}-END` }));
  fixture.expert_reviews = Array.from({ length: 7 }, (_, n) => ({ ...state.expert_reviews[0], id: `e-${n}`, clinical_note: `EXPERT-${n}-END` }));
  const { body } = render(Component, { props: { state: fixture } });
  assert.equal(body.match(/FOLLOWUP-\d+-END/g)?.length, 5);
  assert.equal(body.match(/EXPERT-\d+-END/g)?.length, 5);
  assert.match(body, /FOLLOWUP-4-END/);
  assert.doesNotMatch(body, /FOLLOWUP-5-END|EXPERT-5-END/);
  assert.match(body, /展开全部记录（62条跟进、7条专家意见）/);
});

test('the actual companion page compiles with live and historical record components', async () => {
  const companion = await readFile('src/lib/components/chat/CareCompanion.svelte', 'utf8');
  compile(strip(companion), { generate: 'server', filename: 'CareCompanion.svelte' });
  assert.match(companion, /state=\{data.workflow_state\}/);
  assert.match(companion, /state=\{selectedDocument.workflow_state\} historical=\{true\}/);
});

await rm(modulePath);
