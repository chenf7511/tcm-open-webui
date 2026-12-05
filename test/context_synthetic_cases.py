"""Fictional source snapshots for deterministic replay; no real clinical records."""
import copy


def source_rows(*, job_size=480000, plan_size=1):
    workflow = {
        'observations': {'medications.current': {'value': '合成药物甲 5 mg 每日一次', 'verification_status': 'reported',
                         'recorded_at': '2026-11-16T10:00:00Z'},
                         'allergies': {'value': '', 'missing_state': 'unknown'},
                         'profile.zero': {'value': 0, 'verified': False}},
        'urgent_screening': {'status': 'none', 'recorded_at': '2026-11-16T10:00:00Z'},
        'reasoning_models': [{'model_id': 'diagnosis', 'content': {'summary': '合成历史诊断原文'},
                              'created_at': '2026-11-16T11:00:00Z'}],
        'care_plans': [
            {'plan_id': 'wellness', 'mode': 'wellness', 'content': {'plan': '合成康养原文' * plan_size},
             'status': 'draft', 'created_at': '2026-11-16T12:00:00Z'},
            {'plan_id': 'treatment', 'mode': 'treatment_assist', 'content': {'plan': '合成治疗辅助原文'},
             'status': 'withdrawn', 'created_at': '2026-11-16T13:00:00Z'}],
        'jobs': {'operational': {'status': 'failed', 'raw_output': 'INTERNAL_JOB_NOISE' * (job_size // 18)}},
    }
    current = {'encounter_id': 'synthetic-visit-1', 'workflow': workflow,
               'clinical_state': {'facts': [{'value': '历史检查数值 5.5 mmol/L', 'recorded_at': '2026-11-16T10:00:00Z'}]}}
    return [{'id': 'synthetic-archive', 'resident_id': 'synthetic-client', 'hospital_id': 'synthetic-hospital',
             'source_case_id': 'synthetic-case', 'source_revision': 1, 'source_digest': 'synthetic-original-digest',
             'source_updated_at': '2026-11-16T13:00:00Z',
             'sections': {'current': current, 'previous_sessions': [copy.deepcopy(current)]}}]
