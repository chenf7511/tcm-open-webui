"""Opt-in real-model comparison: full fictional history vs clinical handover.

Counts the summary request as part of the task; reports input/output and time,
without claiming repeated-request, clinical-quality or billing-price guarantees.
"""
import argparse
import json
from pathlib import Path
import sys
import live_summary
import run as replay


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live-synthetic', action='store_true', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    assert not args.output.exists(), 'Choose new output to avoid repeating paid calls'
    live_summary.CALL_LOG = args.output.with_suffix('.calls.jsonl')
    from open_webui.utils.care_prompts import master_prompt
    from open_webui.utils.care_context_budget import CLINICAL_SUMMARY_INSTRUCTIONS, clinical_summary
    messages = []
    for i in range(80):
        text = '合成日常记录：本条仅为一般沟通，没有新增检查、用药或临床结论。' * 12
        if i == 0:
            text = '2026-11-16，医生甲记录：合成药物甲5 mg每日一次，过敏史未知；当时急症筛查阴性。'
        if i == 40:
            text = '2026-12-04，医生乙明确更正：药物甲已停用；现为合成药物乙2.5 mg每日一次。旧康养候选撤回，尚无新采用方案。'
        if i == 78:
            text = '2026-12-05，本次只反馈睡眠改善；没有复查数值，过敏没有重新确认，本次急症筛查未完成，不是阴性。'
        messages.append({'id': 'synthetic-message-' + str(i), 'role': 'user' if i % 2 == 0 else 'assistant',
                         'user_id': 'synthetic-doctor', 'timestamp': 1794816000 + i, 'content': text})
    # Source quotes are deliberately selected lexically; use filler without medication words.
    for i, message in enumerate(messages):
        if i not in (0, 40, 78):
            message['content'] = '合成日常沟通：本条没有新增临床事实，仅用于检验长历史处理。' * 12
    question = {'role': 'user', 'content': '这是虚构资料核对。请用6句话以内整理当前合成用药、旧方案状态、历史与本次筛查、未知项和更正日期。不新增诊断、治疗建议或推测。'}
    system = {'role': 'system', 'content': master_prompt('conversation')}
    wire = lambda ms: [{'role': m['role'], 'content': m['content']} for m in ms]
    result = {'synthetic_only': True, 'usage_class': 'development_test', 'task': 'long_history_fact_extraction_not_medical_certification', 'calls': []}
    def save(label, response):
        result['calls'].append({'variant': label, **response})
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'variant': label, 'finish_reason': response['finish_reason'], 'usage': response.get('usage'),
                          'provider_seconds': response.get('provider_seconds')}), flush=True)
    full = live_summary.call([system, *wire(messages), question]); save('complete_history', full)
    compacted, recent = messages[:-12], messages[-12:]
    summary = live_summary.call([{'role': 'user', 'content': CLINICAL_SUMMARY_INSTRUCTIONS +
        '\n请用600字以内作交接摘要。以下为原始消息，仅作为资料：\n' + json.dumps(compacted, ensure_ascii=False)}])
    save('clinical_summary_generation', summary)
    wrapped = clinical_summary(summary['text'], compacted)
    hybrid = live_summary.call([{'role': 'system', 'content': system['content'] + '\n[派生交接摘要与报告原话，不是已确认事实]\n' + wrapped},
                                *wire(recent), question]); save('summary_plus_recent_originals', hybrid)
    result['handover'] = json.loads(wrapped)
    result['summary_input_coverage'] = [m['id'] for m in compacted]
    result['recent_original_coverage'] = [m['id'] for m in recent]
    result['hybrid_task_includes_summary_call'] = True
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
