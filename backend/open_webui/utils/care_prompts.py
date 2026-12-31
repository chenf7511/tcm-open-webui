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
SAFETY = json.loads(Path(__file__).with_name('care_safety_references.json').read_text(encoding='utf-8'))
BASE_SYSTEM = json.loads(Path(__file__).with_name('customer_care_system_baseline.json').read_text(encoding='utf-8'))


def selected_system():
    """Clinical policy is independent of retrieval budgets and runtime imports.

    Deployed instances pin a version explicitly; an unset development setting
    selects the current bundled policy. Unknown pins fail rather than fall back.
    """
    version = os.getenv('CARE_CLINICAL_PROMPT_VERSION', '').strip() or SYSTEM['version']
    for spec in (SYSTEM, BASE_SYSTEM):
        if version == spec['version']:
            return spec
    raise ValueError('Unsupported CARE_CLINICAL_PROMPT_VERSION: ' + version)


def uses_current_policy():
    return selected_system() is SYSTEM


# Reject an invalid deployment pin at import/startup, before serving a request.
selected_system()

def methodology_context():
    return ('以下为岐元笔记的版本化诊疗观察方法，仅作为证据组织和辨证参考；资料未知保持未知，'
            '不把示例、字段、模型猜测当成客户事实，不要求输出 JSON 或展示内部逐步推理。\n'
            + '\n'.join(item['title'] + '（' + item['purpose'] + '）：' + item['guidance']
                        for item in BASELINE['reasoning_framework']) + '\n\n'
            + '\n\n'.join(item['content'] for item in BASELINE['methodology_sections']))

def master_prompt(kind='conversation'):
    spec = selected_system()
    approved = [item for item in spec['approved_experiences']
                if item.get('status') == 'approved' and item.get('scope') == 'general'
                and item.get('approved_by') and item.get('source_id')]
    parts = [f"岐元主系统提示词版本：{spec['version']}；当前任务：{kind}。", spec['positioning'],
             *spec['rules'], *spec.get('clinical_tasks', []), spec.get('treatment_selection', ''), methodology_context()]
    parts.extend('经确认的通用经验（' + item['source_id'] + '）：' + item['content'] for item in approved)
    return '\n\n'.join(parts)

def master_evidence(kind='conversation'):
    spec = selected_system()
    return {'version': spec['version'], 'sha256': hashlib.sha256(master_prompt(kind).encode()).hexdigest(),
            **({'safety_references_version': SAFETY['version'],
                'safety_references_sha256': hashlib.sha256(json.dumps(SAFETY, ensure_ascii=False, sort_keys=True).encode()).hexdigest()}
               if uses_current_policy() else {}),
            'clinical_task_version': spec.get('clinical_task_version'),
            'methodology_version': BASELINE['methodology_version'],
            'approved_experience_ids': [item['source_id'] for item in spec['approved_experiences']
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


def observation_date(row):
    """Clinical/report time only. Migration, verification and update times aren't observations."""
    if not isinstance(row, dict):
        return None
    for key in ('observed_at', 'event_at', 'reported_at', 'recorded_at', 'legacy_recorded_at'):
        value = row.get(key)
        if value is None or value == '':
            continue
        try:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return datetime.fromtimestamp(value, timezone(timedelta(hours=8))).date()
            if 'T' not in str(value):
                return date.fromisoformat(str(value))
            parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            china = timezone(timedelta(hours=8))
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=china)).astimezone(china).date()
        except (ValueError, TypeError, OverflowError, OSError):
            # An invalid explicit observation time isn't repaired using a later
            # migration/verification time, nor a less authoritative fallback.
            return None
    return None


def temporal_evidence(intake, today):
    """Compact navigation, never a new fact or an invented medical expiry period."""
    grouped = {}
    for field, row in intake.items():
        if not isinstance(row, dict) or row.get('state', 'reported') != 'reported':
            continue
        observed = observation_date(row)
        status = ('date_unknown' if not observed else 'future_record' if observed > today
                  else 'reported_today' if observed == today else 'historical_report')
        key = (status, observed.isoformat() if observed else None)
        grouped.setdefault(key, []).append(field)
    return {'version': 'clinical-time-v1', 'groups': [
        {'status': status, 'observation_date': recorded, 'fields': fields}
        for (status, recorded), fields in grouped.items()],
        'boundary': '记录时间不等于医学有效期；历史、日期未知及未来记录均不能当成本次新报告。'
                    '既往确诊和未解决风险保留参考；核实、迁移、文件更新时间不刷新临床发生日期。'
                    '同日记录也须核对实际采样、透析前后、适用场景与后续变化。'}


AUTO_GUIDANCE_PROMPTS = frozenset({
    '已完成首次资料收集，请结合刚录入的资料继续引导关键问诊。',
    '已完成首次资料收集，请开始问诊引导。',
    '已在资料卡片补充更新档案信息，请结合新增资料继续跟进关键问诊或说明对当前判断的影响。',
})

UNAVAILABLE_ANSWERS = frozenset({
    '不知道', '不清楚', '记不清', '没印象', '没有印象',
    '暂时不知道', '不太清楚', '想不起来', '忘了',
})


def is_delivered_plan_content(content) -> bool:
    return bool(
        isinstance(content, str)
        and len(content) >= 300
        and re.search(
            r'#{1,4}[^\n]*(?:方案|诊断|判断|辨证|康养|治疗)'
            r'|^\s*(?:\*\*)?[一二三四1-4][、.．\s][^\n]{0,20}(?:方案|诊断|判断|辨证|康养|治疗)'
            r'|\*\*\s*(?:中西医判断|中西医诊断|康养方案|治疗辅助)'
            r'|(?:初步|完整|具体|参考).{0,6}(?:康养|治疗).{0,4}方案'
            r'|(?:康养方案|治疗辅助).{0,3}[：:（(]',
            content,
            flags=re.MULTILINE,
        )
    )


def is_complete_clinical_plan_draft(content) -> bool:
    return bool(
        is_delivered_plan_content(content)
        and len(content) >= 450
        and re.search(r'中西医|诊断|辨证', content)
        and re.search(r'康养(?:方案|安排|建议)|生活调护|起居饮食', content)
        and re.search(r'治疗(?:辅助|候选|建议|路径)|方药|外治|针灸|穴位', content)
    )


def _is_unavailable_reply(text: str) -> bool:
    return (text or '').strip(' 。！!，,？?') in UNAVAILABLE_ANSWERS


def safety_reference_context(intake, branch):
    # Lexical recall only: a mention (even a negated/historical one) is not a diagnosis.
    texts = [str(row.get('value', '')) for row in intake.values()
             if isinstance(row, dict) and row.get('state', 'reported') == 'reported']
    texts.extend(item['content'] for item in branch if item.get('role') == 'user' and isinstance(item.get('content'), str))
    text = '\n'.join(texts).lower()
    renal_mention = any(
        term in text
        for term in (
            '透析', '肾衰', '肾功能', '肾功', '肾病', '肾损', '肾不全', '尿毒',
            '肌酐', '滤过率', '高钾', '高血钾', 'ckd', 'egfr', 'esrd',
        )
    )
    if not renal_mention:
        return None
    refs = [item for item in SAFETY['references'] if any(term in text for term in item['terms'])
            or item['id'] in ('liquorice-medsafe', 'ukka-dialysate')]
    return {'version': SAFETY['version'], 'selection': 'lexical_recall_not_diagnosis',
            'boundary': SAFETY['scope'] + '；仅术语命中不证明相关疾病或药物当前成立。',
            'references': refs,
            'treatment_boundary': '若证实存在透析/严重肾病且合并多药、抗凝或近期电解质问题，'
                '先在本轮方案中完成现有药物风险核对；关键资料不全时给有条件的治法和候选，'
                '不套普通成人方药剂量，不列新增个体中药组成剂量与固定疗程。'
                '不能用一个血钾门槛、简单减量或错开服药替代核对。仍提供有依据的诊断鉴别、可执行康养和下一步治疗路径。'}


def consultation_policy(branch, care, *, task='conversation'):
    candidate = uses_current_policy()
    spec = selected_system()
    cutoff = care.get('adopted_plan_at') or 0
    turns = [item for item in branch if item.get('role') == 'user' and (item.get('timestamp') or 0) >= cutoff]
    clinical_turns = [
        item for item in turns
        if str(item.get('content') or '').strip() not in AUTO_GUIDANCE_PROMPTS
    ]
    latest = turns[-1].get('content', '') if turns else ''
    latest = latest if isinstance(latest, str) else ''
    latest_stripped = latest.strip()
    is_auto_kickoff = latest_stripped in AUTO_GUIDANCE_PROMPTS
    treatment_request = any(re.search(pattern, latest) for pattern in (
        r'(?:请|麻烦|能否|可否|能不能|可以|希望|想要|需要).{0,12}(?:中西医诊断|诊断分析|诊断|治疗方案|治疗辅助|康养方案|诊疗方案|健康管理方案|参考方案|辨证|方药|处方|扮演医生)',
        r'(?:^|[，。！？!?])\s*(?:你)?给(?:我|我们|个|一个|一份|出).{0,10}(?:治疗|康养|诊疗|健康管理|参考方案|诊断|辨证|方药|处方)',
        r'(?:推荐|建议用).{0,8}(?:治疗方案|方药|处方|药物|针灸|推拿)',
        r'(?:怎么|如何|用什么|有什么|有哪些|有没有).{0,8}(?:治疗|诊断|辨证|方药|处方|药|方案)',
        r'(?:治疗方案|治疗辅助|康养方案|诊疗方案|健康管理方案|诊断|辨证).{0,8}(?:吗|呢|怎么|如何|什么)',
    ))
    stop_questioning = bool(re.search(
        r'(?:先|直接|现在).{0,4}(?:给|出|看).{0,8}(?:方案|建议|分析|结论)'
        r'|(?:不要|别|不再|不用).{0,3}(?:问|追问)'
        r'|(?:方案|建议).{0,5}(?:详细|具体|展开)'
        r'|(?:目前|暂时|大概|差不多)?就这些(?:情况|了)?[。！!，,\s]*$'
        r'|(?:其他|别的).{0,4}(?:没有|没了|没印象|不清楚|记不清|不知道)'
        r'|^(?:没别的了|没有更多了)[。！!，,\s]*$',
        latest,
    ))
    explicit = treatment_request or stop_questioning
    intake = care.get('reported_intake', {})
    if not candidate:
        unavailable = latest.strip(' 。！!') in ('不知道', '不清楚', '记不清', '暂时不知道')
        try:
            maximum = max(0, int(os.getenv('CARE_MAX_FOLLOWUP_ROUNDS', str(spec['default_max_followup_rounds']))))
        except ValueError:
            maximum = spec['default_max_followup_rounds']
        over_round_cap = len(turns) > maximum
    else:
        raw_max = os.getenv('CARE_MAX_FOLLOWUP_ROUNDS', '').strip()
        if raw_max and raw_max.lower() not in ('0', 'none', 'semantic', 'auto'):
            try:
                maximum = max(0, int(raw_max))
            except ValueError:
                maximum = None
        else:
            maximum = None
        over_round_cap = (maximum is not None) and (len(clinical_turns) > maximum)
        consecutive_unavailable = (
            len(clinical_turns) >= 2
            and _is_unavailable_reply(str(clinical_turns[-1].get('content') or ''))
            and _is_unavailable_reply(str(clinical_turns[-2].get('content') or ''))
        )
        no_intake_unavailable = (not intake) and len(clinical_turns) == 1 and _is_unavailable_reply(latest)
        unavailable = consecutive_unavailable or no_intake_unavailable

    today = datetime.now(timezone(timedelta(hours=8))).date()
    risk = intake.get('risk_screening', {})
    screening = screening_status(risk)
    screening_original = screening
    if candidate and screening == 'reported_none' and observation_date(risk) != today:
        screening = 'unknown'
    prior_plan = bool(care.get('adopted_plan_at')) or any(
        item.get('role') == 'assistant' and item.get('done') is not False and not item.get('error')
        and is_delivered_plan_content(item.get('content'))
        for item in branch
    )
    user_question = (
        '?' in latest
        or '？' in latest
        or bool(
            candidate
            and not is_auto_kickoff
            and re.search(
                r'(?:吗|呢|么)[。！!\s]*$|^(?:为什么|怎么回事|是不是|需不需要|不需要|要不要|能不能|可不可以|哪个更)',
                latest_stripped,
            )
        )
    )
    if screening == 'reported_positive':
        mode = 'safety_review'
        intent = 'safety_review'
    elif explicit or unavailable or over_round_cap:
        mode = 'plan_first'
        intent = 'clinical_plan'
    elif prior_plan:
        mode = 'plan_first'
        intent = 'answer_question' if user_question else 'brief_update'
    elif not candidate or len(clinical_turns) == 0 or maximum is not None:
        mode = 'focused_followup'
        intent = 'answer_question' if user_question else 'focused_question'
    else:
        mode = 'semantic_consultation'
        intent = 'answer_question' if user_question else 'semantic_consultation'
    if task == 'wellness' and screening != 'reported_positive':
        mode = 'plan_first'
        intent = 'clinical_plan'
    age = None
    if (intake.get('profile.calendar_type') or {}).get('value') == 'solar':
        try:
            birth = date.fromisoformat((intake.get('profile.birth_date') or {}).get('value', ''))
            if birth <= today:
                age = today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))
        except (ValueError, TypeError):
            pass
    return {'version': 'care-convergence-20261217-v5' if candidate else 'care-convergence-20261204-v3',
            'user_turns': len(turns),
            **({'clinical_user_turns': len(clinical_turns),
                'convergence_mode': 'explicit_round_cap' if maximum is not None else 'semantic_clinical_sufficiency'}
               if candidate else {}),
            'max_followup_rounds': maximum, 'explicit_plan_request': explicit,
            'mode': mode, 'reply_intent': intent, 'screening_status': screening, 'task_scope': task,
            **({'screening_original_report': screening_original,
                'screening_observation_date': (observation_date(risk).isoformat() if observation_date(risk) else None),
                'safety_reference_context': safety_reference_context(intake, branch),
                'temporal_evidence': temporal_evidence(intake, today)} if candidate else {}),
            'assessment_date': today.isoformat(), 'age_years_from_reported_solar_birth': age}

