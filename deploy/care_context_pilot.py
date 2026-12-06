"""Strict, institution-scoped context configuration for the existing care deployer."""
import json
from uuid import UUID


POLICIES = ('CARE_SOURCE_CONTEXT_POLICY', 'CARE_CONTEXT_BUDGET_POLICY', 'CARE_CONTEXT_SOURCE_REDUCTION')
LIMITS = {
    'CARE_CONTEXT_SOFT_INPUT_TOKENS': (16000, 96000),
    'CARE_CONTEXT_SOURCE_REDUCTION_TRIGGER_TOKENS': (32000, 96000),
    'CARE_CONTEXT_LONG_SOURCE_TOKENS': (1000, 16000),
    'CARE_CONTEXT_SOURCE_MAX_CALLS': (1, 24),
    'CARE_CONTEXT_WINDOW_TOKENS': (131072, 262144),
    'CARE_CONTEXT_SAFETY_TOKENS': (2048, 16384),
    'CARE_CONTEXT_OUTPUT_RESERVE_TOKENS': (6000, 24000),
}


def load_pilot(path, database):
    value = json.loads(path.read_text(encoding='utf-8'))
    expected = {*POLICIES, *LIMITS, 'CARE_CONTEXT_HOSPITAL_IDS', 'CARE_CONTEXT_MODEL_ID'}
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError('Pilot requires the exact reviewed configuration keys')
    if any(value[key] != 'v1' for key in POLICIES):
        raise ValueError('Pilot policies must be enabled together')
    hospital = value['CARE_CONTEXT_HOSPITAL_IDS']
    if hospital=='all_active':
        if not database.execute('SELECT id FROM care_hospital_workspace WHERE active=1 LIMIT 1').fetchone():
            raise ValueError('At least one active institution is required')
    else:
        if str(UUID(hospital)) != hospital:
            raise ValueError('Select one canonical institution or all_active')
        row = database.execute('SELECT name,active FROM care_hospital_workspace WHERE id=?', (hospital,)).fetchone()
        if not row or not row[1] or row[0] != '岐元测试机构':
            raise ValueError('Single-institution pilot must use the existing test institution')
    if value['CARE_CONTEXT_MODEL_ID'] != 'deepseek-v4.1-flash-1017':
        raise ValueError('Unverified model operating capacity')
    for key, (minimum, maximum) in LIMITS.items():
        if type(value[key]) is not int or not minimum <= value[key] <= maximum:
            raise ValueError('Unreviewed context limit: ' + key)
    if value['CARE_CONTEXT_SOFT_INPUT_TOKENS'] + value['CARE_CONTEXT_OUTPUT_RESERVE_TOKENS'] + value['CARE_CONTEXT_SAFETY_TOKENS'] >= value['CARE_CONTEXT_WINDOW_TOKENS']:
        raise ValueError('No remaining context operating headroom')
    return {key: '' if key=='CARE_CONTEXT_HOSPITAL_IDS' and item=='all_active' else str(item) for key, item in value.items()}
