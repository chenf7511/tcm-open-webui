"""Versioned product positioning, expert methodology and conversation policy."""
import hashlib
import json
import os
from pathlib import Path
import re

BASELINE = json.loads(
    Path(__file__).with_name('customer_care_baseline.json').read_text(encoding='utf-8')
)

SYSTEM = json.loads(Path(__file__).with_name('customer_care_system.json').read_text(encoding='utf-8'))

def methodology_context():
    return ('以下为岐元笔记的版本化诊疗观察方法，仅作为证据组织和辨证参考；资料未知保持未知，'
            '不把示例、字段、模型猜测当成客户事实，不要求输出 JSON 或展示内部逐步推理。\n'
            + '\n'.join(item['title'] + '（' + item['purpose'] + '）：' + item['guidance']
                        for item in BASELINE['reasoning_framework']) + '\n\n'
            + '\n\n'.join(item['content'] for item in BASELINE['methodology_sections']))

def master_prompt(kind='conversation'):
    approved = [item for item in SYSTEM['approved_experiences']
                if item.get('status') == 'approved' and item.get('scope') == 'general'
                and item.get('approved_by') and item.get('source_id')]
    parts = [f"岐元主系统提示词版本：{SYSTEM['version']}；当前任务：{kind}。", SYSTEM['positioning'],
             *SYSTEM['rules'], methodology_context()]
    parts.extend('经确认的通用经验（' + item['source_id'] + '）：' + item['content'] for item in approved)
    return '\n\n'.join(parts)

def master_evidence(kind='conversation'):
    return {'version': SYSTEM['version'], 'sha256': hashlib.sha256(master_prompt(kind).encode()).hexdigest(),
            'methodology_version': BASELINE['methodology_version'],
            'approved_experience_ids': [item['source_id'] for item in SYSTEM['approved_experiences']
                if item.get('status') == 'approved' and item.get('scope') == 'general'
                and item.get('approved_by') and item.get('source_id')]}

def consultation_policy(branch, care):
    cutoff = care.get('adopted_plan_at') or 0
    turns = [item for item in branch if item.get('role') == 'user' and (item.get('timestamp') or 0) >= cutoff]
    latest = turns[-1].get('content', '') if turns else ''
    latest = latest if isinstance(latest, str) else ''
    explicit = bool(re.search(r'(?:先|直接|现在).{0,4}(?:给|出|看).{0,8}(?:方案|建议)|(?:不要|别|不再).{0,3}(?:问|追问)', latest))
    unavailable = latest.strip(' 。！!') in ('不知道', '不清楚', '记不清', '暂时不知道')
    try:
        maximum = max(0, int(os.getenv('CARE_MAX_FOLLOWUP_ROUNDS', str(SYSTEM['default_max_followup_rounds']))))
    except ValueError:
        maximum = SYSTEM['default_max_followup_rounds']
    risks = care.get('reported_intake', {}).get('risk_screening', {}).get('selected_options') or []
    return {'version': 'care-convergence-20261203-v1', 'user_turns': len(turns),
            'max_followup_rounds': maximum, 'explicit_plan_request': explicit,
            'mode': 'safety_review' if risks else 'plan_first' if explicit or unavailable or len(turns) > maximum else 'focused_followup'}
