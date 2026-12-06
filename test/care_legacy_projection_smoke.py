"""Synthetic source mapping and interrupted-write repair checks, no inference."""
import os
import tempfile
from pathlib import Path


def verify():
    assert os.getenv('APP_BUILD_HASH')=='care-platform-qa-20261204'
    from open_webui.utils import care_legacy as legacy
    from open_webui.utils.customer_care import FIELD_KEYS
    from open_webui.utils.care_expert import canonical,sha
    values={key:{'value':'合成 '+key,'missing_state':'present','source':'patient_report',
        'verification_status':'confirmed','fact_id':'synthetic-fact','recorded_by':'synthetic-author'} for key in FIELD_KEYS}
    case={'id':'synthetic-case','revision':3,'profile_data':{'digital_twin':{'intake':{'profile':{
        'calendar_type':'lunar','birth_date':'1950-12-08'}},'workflow':{'observations':values,
        'urgent_screening':{'status':'unknown','category_ids':[]},'jobs':{'synthetic':{
            'raw_output':'完整原文，包含失败诊断尝试','status':'failed'}},'workflow_commands':{'internal':'operation'}}}}}
    intake=legacy.project_intake(case,'not-a-fake-source-author')
    assert set(FIELD_KEYS).issubset(intake)
    assert intake['risk_screening']['state']=='unknown' and 'selected_options' not in intake['risk_screening']
    blood='examination.vital_signs.blood_pressure'
    assert blood in intake and intake[blood]['legacy_recorded_by']=='synthetic-author'
    assert intake['profile.birth_date']['value']=='合成 profile.birth_date'
    projected=legacy.clinical_projection(case)
    assert projected['current']['workflow']['jobs']['synthetic']['raw_output']=='完整原文，包含失败诊断尝试'
    assert 'workflow_commands' not in canonical(projected)
    workflow=case['profile_data']['digital_twin']['workflow']
    workflow['observations']['chief_complaint']={'value':'汇总主诉','missing_state':'present',
        'verification_status':'confirmed','source':'patient_report','recorded_by':'真实结构合成作者'}
    workflow['chief_complaints']=[{'symptom':'合成头痛','body_site':'两侧','manifestation':'紧绷',
        'duration_value':2,'duration_unit':'month'},{'symptom':'睡眠改善目标'}]
    workflow['observations']['risk_screening']['verification_status']='excluded'
    workflow['urgent_screening']={'status':'selected','category_ids':['acute_chest_pain']}
    changed=legacy.project_intake(case,'not-a-fake-source-author')
    assert '两侧' in changed['chief_complaint.1']['value'] and '2月' in changed['chief_complaint.1']['value']
    assert changed['chief_complaint.2']['value']=='睡眠改善目标'
    assert changed['chief_complaint.1']['legacy_recorded_by']=='真实结构合成作者'
    assert changed['risk_screening']['state']=='unknown' and changed['risk_screening']['value']==''
    assert 'selected_options' not in changed['risk_screening']
    old={'source_owned':{'value':'old','source_case_id':case['id']},'manual':{'value':'new care human','state':'reported'}}
    incoming={'source_owned':{'value':'source correction','source_case_id':case['id']},
        'manual':{'value':'source disagrees','source_case_id':case['id']}}
    merged,changes,conflicts=legacy.merge_imported_intake(old,incoming,case['id'])
    assert merged['source_owned']['value']=='source correction' and merged['manual']['value']=='new care human'
    assert len(conflicts)==1 and conflicts[0]['field']=='manual'
    merged,changes,_=legacy.merge_imported_intake(merged,{'manual':incoming['manual']},case['id'])
    assert 'source_owned' not in merged and changes['source_owned'] is None
    merged,changes,conflicts=legacy.merge_imported_intake({},incoming,case['id'],{'source_owned'})
    assert 'source_owned' not in merged and any(item['field']=='source_owned' for item in conflicts)
    previous=legacy.raw_root
    with tempfile.TemporaryDirectory() as directory:
        legacy.raw_root=lambda:Path(directory)
        raw=canonical(case);digest=sha(raw)
        relative=legacy.preserve_raw(case['id'],raw,digest)
        target=Path(directory)/relative
        target.write_bytes(b'partial interrupted gzip')
        assert not legacy.verify_raw(target,digest)
        legacy.preserve_raw(case['id'],raw,digest)
        assert legacy.verify_raw(target,digest)
    legacy.raw_root=previous
    print('PASS: all intake fields, provenance, unknown risk, original job text, source corrections/manual conflicts, withdrawal and atomic raw repair')


if __name__=='__main__':verify()
