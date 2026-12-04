"""Versioned product positioning, expert methodology and conversation policy."""
import hashlib
import json
import os
from pathlib import Path
import re
from datetime import date, datetime, timedelta, timezone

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
             *SYSTEM['rules'], *SYSTEM.get('clinical_tasks', []), SYSTEM.get('treatment_selection', ''), methodology_context()]
    parts.extend('经确认的通用经验（' + item['source_id'] + '）：' + item['content'] for item in approved)
    return '\n\n'.join(parts)

def master_evidence(kind='conversation'):
    return {'version': SYSTEM['version'], 'sha256': hashlib.sha256(master_prompt(kind).encode()).hexdigest(),
            'clinical_task_version': SYSTEM.get('clinical_task_version'),
            'methodology_version': BASELINE['methodology_version'],
            'approved_experience_ids': [item['source_id'] for item in SYSTEM['approved_experiences']
                if item.get('status') == 'approved' and item.get('scope') == 'general'
                and item.get('approved_by') and item.get('source_id')]}

def screening_status(row):
    row = row if isinstance(row, dict) else {}
    if row.get('state', 'reported') != 'reported':
        return 'unknown'
    if row.get('selected_options'):
        return 'reported_positive'
    if isinstance(row.get('value'), str) and row['value'].strip() == '以上情况均无' and row.get('selected_options') == []:
        return 'reported_none'
    return 'unknown'


def consultation_policy(branch, care, *, task='conversation'):
    cutoff = care.get('adopted_plan_at') or 0
    turns = [item for item in branch if item.get('role') == 'user' and (item.get('timestamp') or 0) >= cutoff]
    latest = turns[-1].get('content', '') if turns else ''
    latest = latest if isinstance(latest, str) else ''
    treatment_request = any(re.search(pattern, latest) for pattern in (
        r'(?:请|麻烦|能否|可否|能不能|可以|希望|想要|需要).{0,12}(?:中西医诊断|诊断分析|诊断|治疗方案|治疗辅助|康养方案|诊疗方案|健康管理方案|参考方案|辨证|方药|处方|扮演医生)',
        r'(?:^|[，。！？!?])\s*(?:你)?给(?:我|我们|个|一个|一份|出).{0,10}(?:治疗|康养|诊疗|健康管理|参考方案|诊断|辨证|方药|处方)',
        r'(?:推荐|建议用).{0,8}(?:治疗方案|方药|处方|药物|针灸|推拿)',
        r'(?:怎么|如何|用什么|有什么|有哪些|有没有).{0,8}(?:治疗|诊断|辨证|方药|处方|药|方案)',
        r'(?:治疗方案|治疗辅助|康养方案|诊疗方案|健康管理方案|诊断|辨证).{0,8}(?:吗|呢|怎么|如何|什么)',
    ))
    explicit = treatment_request or bool(re.search(r'(?:先|直接|现在).{0,4}(?:给|出|看).{0,8}(?:方案|建议)|(?:不要|别|不再).{0,3}(?:问|追问)|(?:方案|建议).{0,5}(?:详细|具体|展开)', latest))
    unavailable = latest.strip(' 。！!') in ('不知道', '不清楚', '记不清', '暂时不知道')
    try:
        maximum = max(0, int(os.getenv('CARE_MAX_FOLLOWUP_ROUNDS', str(SYSTEM['default_max_followup_rounds']))))
    except ValueError:
        maximum = SYSTEM['default_max_followup_rounds']
    screening = screening_status(care.get('reported_intake', {}).get('risk_screening', {}))
    prior_plan = bool(care.get('adopted_plan_at')) or any(
        item.get('role') == 'assistant' and item.get('done') is not False and not item.get('error') and isinstance(item.get('content'), str)
        and len(item['content']) >= 300
        and re.search(r'#{1,4}[^\n]*(?:方案|诊断|康养|治疗)|(?:初步|完整|具体|参考).{0,6}(?:康养|治疗).{0,4}方案|(?:康养方案|治疗辅助).{0,3}[：:]', item['content'])
        for item in branch)
    mode = 'safety_review' if screening == 'reported_positive' else 'plan_first' if explicit or unavailable or len(turns) > maximum else 'focused_followup'
    intent = ('safety_review' if mode == 'safety_review' else 'clinical_plan' if explicit else
              'answer_question' if '?' in latest or '？' in latest else 'brief_update' if prior_plan else
              'clinical_plan' if mode == 'plan_first' else 'focused_question')
    if task=='wellness' and screening!='reported_positive':
        mode='plan_first';intent='clinical_plan'
    today = datetime.now(timezone(timedelta(hours=8))).date()
    intake = care.get('reported_intake', {})
    age = None
    if (intake.get('profile.calendar_type') or {}).get('value') == 'solar':
        try:
            birth = date.fromisoformat((intake.get('profile.birth_date') or {}).get('value', ''))
            if birth <= today:
                age = today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))
        except (ValueError, TypeError):
            pass
    return {'version': 'care-convergence-20261204-v3', 'user_turns': len(turns),
            'max_followup_rounds': maximum, 'explicit_plan_request': explicit,
            'mode': mode, 'reply_intent': intent, 'screening_status': screening,'task_scope':task,
            'assessment_date': today.isoformat(), 'age_years_from_reported_solar_birth': age}
