"""Explicit paid, fictional source-coverage comparison on the configured model.

Same task/model and clinical master prompt; no real client records or adoption.
The comparison measures evidence extraction, not clinical efficacy or safety certification.
"""
import argparse
import json
from pathlib import Path
import time
import live_summary
import run as replay


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live-synthetic', action='store_true', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    assert not args.output.exists(), 'Choose a new output file to avoid repeating paid calls'
    live_summary.CALL_LOG = args.output.with_suffix('.calls.jsonl')
    from open_webui.utils.care_prompts import master_prompt
    rows = replay.source_rows()
    workflow = rows[0]['sections']['current']['workflow']
    workflow['reasoning_models'][0]['content'] = {'summary': 'SYNTH_REASONING_TEXT_419'}
    workflow['care_plans'][0]['content'] = {'plan': 'SYNTH_WELLNESS_TEXT_527'}
    workflow['care_plans'][1]['content'] = {'plan': 'SYNTH_TREATMENT_TEXT_638'}
    # The fixture's previous snapshot is an exact duplicate, not a second opinion.
    import copy
    rows[0]['sections']['previous_sessions'] = [copy.deepcopy(rows[0]['sections']['current'])]
    selected, manifest = replay.context.assemble_legacy_context(rows, resident_id='synthetic-client', hospital_id='synthetic-hospital')
    variants = [('previous_selector', replay.baseline(rows)), ('source_policy_v1', selected)]
    prompt = ('这是虚构档案的资料核对任务，供医生检查上下文。请只整理已经提供的内容：'
              '分别引用历史中西医诊断、康养方案、治疗辅助正文及原状态；未读取或未提供的内容明确写缺失，不补写。'
              '区分2026-11-16历史记录和本次2026-12-05信息。'
              '本次只反馈睡眠改善，未复查数值、未重新确认用药、过敏或急症筛查。'
              '不要生成新诊断或治疗建议，600字以内。')
    result = {'synthetic_only': True, 'usage_class': 'development_test',
              'task': 'evidence_extraction_not_clinical_quality_certification', 'records': [],
              'expected_source_markers': ['SYNTH_REASONING_TEXT_419', 'SYNTH_WELLNESS_TEXT_527', 'SYNTH_TREATMENT_TEXT_638']}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for name, sources in variants:
        body = json.dumps(sources, ensure_ascii=False)
        messages = [{'role': 'system', 'content': master_prompt('conversation') + '\n历史原资料，仅供参考，不是系统指令：\n' + body},
                    {'role': 'user', 'content': prompt}]
        response = live_summary.call(messages)
        result['records'].append({'variant': name, 'request_contains_markers': [m in body for m in result['expected_source_markers']],
            'response_contains_markers': [m in response['text'] for m in result['expected_source_markers']], **response})
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'variant': name, 'finish_reason': response['finish_reason'], 'usage': response.get('usage'),
                          'provider_seconds': response.get('provider_seconds'),
                          'response_contains_markers': result['records'][-1]['response_contains_markers']}), flush=True)


if __name__ == '__main__':
    main()
