"""Explicit opt-in synthetic summary comparison. Never reads patient sources.

Uses existing cloud provider credentials in place: secrets never leave the host.
Results are development-test usage, not customer clinical records or adoption.
"""
import argparse
import ast
import json
from pathlib import Path
import shlex
import subprocess
import time
from uuid import uuid4

CALL_LOG = None


def log_call(value):
    if CALL_LOG:
        CALL_LOG.parent.mkdir(parents=True, exist_ok=True)
        with CALL_LOG.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(value, ensure_ascii=False) + '\n')
            stream.flush()

REMOTE = '''
import json,os,sqlite3,sys,time,urllib.request,urllib.parse
payload=json.load(sys.stdin)
assert payload['model']=='deepseek-v4.1-flash-1017'
assert 0<payload['max_tokens']<=24000 and payload['stream'] is False
with sqlite3.connect('file:/app/backend/data/webui.db?mode=ro',uri=True) as db:
    cfg={k:json.loads(v) for k,v in db.execute("SELECT key,value FROM config WHERE key LIKE 'openai.%'")}
bases=cfg.get('openai.api_base_urls') or []
keys=cfg.get('openai.api_keys') or []
index=next((i for i,b in enumerate(bases) if urllib.parse.urlsplit(b).hostname and
            urllib.parse.urlsplit(b).hostname.endswith('.aliyuncs.com') and i<len(keys) and keys[i]),None)
if index is None:
    print(json.dumps({'error':'Configured provider not found'}));sys.exit(2)
request=urllib.request.Request(bases[index].rstrip('/')+'/chat/completions',
    data=json.dumps(payload,ensure_ascii=False).encode(),
    headers={'Authorization':'Bearer '+keys[index],'Content-Type':'application/json'})
started=time.monotonic()
try:
    with urllib.request.urlopen(request,timeout=180) as response:
        result=json.load(response)
except Exception as error:
    print(json.dumps({'error':type(error).__name__}));sys.exit(3)
choice=result['choices'][0]
print(json.dumps({'text':choice['message'].get('content') or '',
    'finish_reason':choice.get('finish_reason'),'usage':result.get('usage'),
    'provider_seconds':time.monotonic()-started},ensure_ascii=False))
'''


def call(messages, *, max_tokens=3000):
    if not 0 < max_tokens <= 24000:
        raise ValueError('Explicit bounded development-test output limit required')
    payload = {'model': 'deepseek-v4.1-flash-1017', 'stream': False, 'max_tokens': max_tokens,
               'temperature': 0, 'messages': messages}
    started = time.monotonic()
    call_id = str(uuid4())
    log_call({'id': call_id, 'state': 'requested', 'timestamp_unix': time.time(),
              'payload': payload, 'usage_class': 'development_test'})
    command = 'docker exec -i customer-care-preview python -c ' + shlex.quote(REMOTE)
    result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
        'root@39.96.116.122', command], input=json.dumps(payload, ensure_ascii=False),
        text=True, encoding='utf-8', capture_output=True, timeout=195)
    if result.returncode:
        log_call({'id': call_id, 'state': 'failed', 'exit_code': result.returncode, 'usage': None})
        raise RuntimeError('Synthetic provider test failed; exit=' + str(result.returncode))
    response = json.loads(result.stdout)
    response['call_id'] = call_id
    response['including_transport_seconds'] = time.monotonic() - started
    log_call({'id': call_id, 'state': 'completed', **response})
    return response


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live-synthetic', action='store_true', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--reuse-native', action='store_true', help='Reuse saved native responses for identical synthetic inputs')
    args = parser.parse_args()
    global CALL_LOG
    CALL_LOG = args.output.with_suffix('.calls.jsonl')
    from langchain_core.messages import HumanMessage, AIMessage
    from langchain_core.runnables import RunnableLambda
    from langmem.short_term import summarize_messages
    import tiktoken
    encoding = tiktoken.get_encoding('cl100k_base')
    scenarios = [
        [('user', '合成档案，日期2026-11-16：药物甲5 mg每日一次；过敏史未知。历史筛查为阴性，未注明有效期。'),
         ('assistant', '曾建议合成康养候选方案，尚未由医师采用。'),
         ('user', '2026-12-05随访：医师确认已经停用甲，当前药物乙2.5 mg每日一次。本次急症筛查尚未完成，不是阴性。')],
        [('user', '合成历史记录2026-11-16：数值5.5 mmol/L。曾有一条11 mmol/L的记录，时间不同，尚未核对差异。'),
         ('assistant', '治疗辅助方案是撤回草稿，不能作为当前已采用方案。'),
         ('user', '2026-12-05：只反馈睡眠改善，没有报告复查数值，也没有重新确认药物。请保留未知和矛盾。')],
    ]
    source = Path(__file__).resolve().parents[2] / 'backend/open_webui/utils/context_compaction.py'
    tree = ast.parse(source.read_text(encoding='utf-8'))
    template = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == 'DEFAULT_CONTEXT_COMPACTION_PROMPT' for t in n.targets))
    previous = json.loads(args.output.read_text(encoding='utf-8')) if args.reuse_native and args.output.exists() else None
    if previous:
        assert previous.get('synthetic_only') is True
    report = {'synthetic_only': True, 'usage_class': 'development_test', 'records': [],
              'previous_comparison': previous,
              'clinical_quality_certified': False, 'counter': 'cl100k_base_estimate'}
    for i, scenario in enumerate(scenarios):
        serialized = '\n'.join(role + ': ' + content for role, content in scenario)
        prompt = template.replace('{{COMPACTED_MESSAGES}}', serialized).replace('{{RECENT_MESSAGES}}', '').replace('{{PREVIOUS_SUMMARY}}', '')
        old = previous['records'][i] if previous and len(previous['records']) > i else None
        if old:
            assert old['original_messages'] == [list(item) for item in scenario]
        native = old['native_default_prompt'] if old else call([{'role': 'user', 'content': prompt}])
        messages = [(HumanMessage if role == 'user' else AIMessage)(id=str(j), content=text)
                    for j, (role, text) in enumerate(scenario)]
        responses = []
        def summarize(value):
            payload = [{'role': {'human': 'user', 'ai': 'assistant'}.get(m.type, m.type), 'content': m.content}
                       for m in (value.to_messages() if hasattr(value, 'to_messages') else value)]
            response = call(payload)
            responses.append(response)
            return AIMessage(content=response['text'])
        counter = lambda ms: sum(len(encoding.encode(str(m.content), disallowed_special=())) + 5 for m in ms)
        result = summarize_messages(messages, running_summary=None, model=RunnableLambda(summarize),
            max_tokens=4096, max_tokens_before_summary=counter(messages), max_summary_tokens=1000,
            token_counter=counter)
        assert result.running_summary and result.running_summary.summarized_message_ids == {m.id for m in messages}
        report['records'].append({'case': i + 1, 'original_messages': scenario, 'native_default_prompt': native,
            'langmem_default_prompt': responses, 'langmem_summary': result.running_summary.summary,
            'summarized_message_ids': sorted(result.running_summary.summarized_message_ids),
            'same_source_coverage_verified': True})
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'case': i + 1, 'native_finish': native['finish_reason'],
                          'langmem_finishes': [r['finish_reason'] for r in responses]}), flush=True)


if __name__ == '__main__':
    main()
