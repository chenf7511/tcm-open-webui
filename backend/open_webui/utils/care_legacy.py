"""Legacy source preservation and clinical projection without model inference."""
import gzip
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4
from open_webui.env import DATA_DIR
from open_webui.utils.care_expert import canonical, sha
PROJECTION_VERSION='legacy-clinical-projection-20261204-v4'


def raw_root():
    return Path(DATA_DIR)/'care_legacy_sources'


def clinical_projection(case):
    """Keep clinical source fields; operational command caches stay in raw copy."""
    twin = (case.get('profile_data') or {}).get('digital_twin') or {}
    def clinical(value):
        if isinstance(value,dict):
            return {key:clinical(item) for key,item in value.items() if key != 'workflow_commands'}
        if isinstance(value,list):
            return [clinical(item) for item in value]
        return value
    reported=project_intake(case,None)
    source_index='\n'.join(canonical({'field':key,'value':item.get('value'),
        'verification_status':item.get('verification_status'),'source':item.get('source')})
        for key,item in reported.items() if not key.startswith('profile.') and item.get('state')=='reported'
        and item.get('value') and item.get('verification_status')!='excluded')
    return {'projection_version':PROJECTION_VERSION,'reported_source_index':source_index[:24000],
        'source':'岐元笔记历史资料','boundary':'保留原有报告者、时间和确认状态；历史AI分析不是已确诊事实，原草稿不会自动采用。',
        'identity': (case.get('profile_data') or {}).get('patient_identity') or {},
        'patient_text':case.get('patient_text',''), 'creation_provenance':case.get('creation_provenance') or {},
        'current':clinical({key:value for key,value in twin.items() if key not in ('encounters','previous_sessions')}),
        'encounters':clinical(twin.get('encounters') or []), 'previous_sessions':clinical(twin.get('previous_sessions') or []),
        'additional_profile':clinical({key:value for key,value in (case.get('profile_data') or {}).items()
            if key not in ('digital_twin','patient_identity')}),
        'events':[{key:value for key,value in item.items() if key != 'attachments'} for item in case.get('events') or []],
        'reports':case.get('reports') or [], 'source_created_at':case.get('created_at'), 'source_updated_at':case.get('updated_at')}


def project_intake(case, author_id):
    from open_webui.utils.customer_care import FIELD_KEYS
    twin=(case.get('profile_data') or {}).get('digital_twin') or {}
    intake = twin.get('intake') or {}
    workflow=twin.get('workflow') or {}
    flat = {}
    def flatten(value, path=''):
        if isinstance(value, dict):
            for key,item in value.items():
                name = path+'.'+key if path else key
                if name in FIELD_KEYS and isinstance(item,(str,int,float)) and str(item).strip():
                    flat[name] = {'value':str(item).lower() if isinstance(item,bool) else str(item),'state':'reported',
                        'source':'legacy_reported_intake','source_case_id':case['id'],
                        'source_revision':case.get('revision',1),'source_updated_at':case.get('updated_at'),
                        'source_author':'原记录未单独注明采集者'}
                elif isinstance(item,dict):
                    flatten(item,name)
    flatten(intake)
    states={'present':'reported','unknown':'unknown','not_asked':'unknown','not_applicable':'not_applicable',
        'unavailable':'unavailable','declined':'declined'}
    for key,obs in (workflow.get('observations') or {}).items():
        if key not in FIELD_KEYS or not isinstance(obs,dict):
            continue
        missing=obs.get('missing_state','not_asked')
        state=states.get(missing,'unknown')
        excluded=obs.get('verification_status')=='excluded'
        value=obs.get('value','')
        flat[key]={'value':str(value) if value is not None and not excluded else '',
            'state':'unknown' if excluded else state,'reason':obs.get('reason',''),
            'source':obs.get('source') or 'legacy_observation','source_case_id':case['id'],
            'source_revision':case.get('revision',1),'legacy_missing_state':missing,
            'verification_status':obs.get('verification_status'),'legacy_fact_id':obs.get('fact_id'),
            'legacy_version':obs.get('version'),'legacy_recorded_by':obs.get('recorded_by'),
            'legacy_recorded_at':obs.get('recorded_at')}
    chief=(workflow.get('observations') or {}).get('chief_complaint') or {}
    complaints=workflow.get('chief_complaints') or intake.get('chief_complaints') or []
    if not complaints and chief.get('value'):
        complaints=[{'symptom':chief['value']}]
    duration_units={'minute':'分钟','hour':'小时','day':'天','week':'周','month':'月','year':'年'}
    for index,item in enumerate(complaints[:3],1):
        if not isinstance(item,dict):
            continue
        value=str(item.get('symptom') or '').strip()
        if all(item.get(key) for key in ('body_site','manifestation','duration_value','duration_unit')):
            value+='；部位：'+str(item['body_site'])+'；具体表现/体征：'+str(item['manifestation'])+'；持续'+str(item['duration_value'])+duration_units.get(item['duration_unit'],str(item['duration_unit']))
        excluded=chief.get('verification_status')=='excluded'
        flat['chief_complaint.'+str(index)]={'value':'' if excluded else value,
            'state':'unknown' if excluded else states.get(chief.get('missing_state','present'),'unknown'),
            'source':chief.get('source') or 'legacy_chief_complaint','source_case_id':case['id'],
            'source_revision':case.get('revision',1),'verification_status':chief.get('verification_status'),
            'legacy_recorded_by':chief.get('recorded_by'),'legacy_recorded_at':chief.get('recorded_at'),
            'legacy_fact_id':chief.get('fact_id'),'legacy_chief_complaint':item}
    screening=workflow.get('urgent_screening') or {}
    if screening.get('status') in ('none','selected','unknown'):
        current=flat.get('risk_screening',{})
        excluded=current.get('verification_status')=='excluded'
        known=screening['status']!='unknown' and not excluded
        flat['risk_screening']={**current,'value':('以上情况均无' if screening['status']=='none' else current.get('value','')) if known else '',
            'state':'reported' if known else 'unknown','reason':screening.get('details',''),
            'source':'legacy_urgent_screening','source_case_id':case['id'],'source_revision':case.get('revision',1),
            'legacy_screening':screening}
        if known:
            flat['risk_screening']['selected_options']=screening.get('category_ids',[]) if screening['status']=='selected' else []
        else:
            flat['risk_screening'].pop('selected_options',None)
    for key in ('birthplace_division','current_residence_division'):
        target='profile.'+key.replace('_division','')
        if target in flat and isinstance((intake.get('profile') or {}).get(key),dict):
            flat[target]['legacy_division']=(intake['profile'])[key]
    return flat


def source_name(case):
    profile = (((case.get('profile_data') or {}).get('digital_twin') or {}).get('intake') or {}).get('profile') or {}
    identity = (case.get('profile_data') or {}).get('patient_identity') or {}
    value = str(identity.get('name') or profile.get('name') or '').strip()
    return value[:80] or '历史档案 '+case['id'][:8]


def preserve_raw(resident_id, raw_text, expected_digest):
    if sha(raw_text) != expected_digest:
        raise ValueError('legacy_source_hash_mismatch')
    root = raw_root()/resident_id
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    target = root/(expected_digest+'.json.gz')
    if not verify_raw(target,expected_digest):
        temporary=root/(expected_digest+'.'+uuid4().hex+'.tmp')
        try:
            with gzip.open(temporary,'wb') as stream:
                stream.write(raw_text.encode())
            temporary.chmod(0o600)
            if not verify_raw(temporary,expected_digest):
                raise ValueError('legacy_raw_write_verification_failed')
            with temporary.open('rb') as stream:
                os.fsync(stream.fileno())
            os.replace(temporary,target)
        finally:
            temporary.unlink(missing_ok=True)
    return str(target.relative_to(raw_root()))


def merge_imported_intake(current,incoming,source_case_id,manually_cleared=()):
    result=dict(current or {});changes={};conflicts=[]
    for key in set(result)|set(incoming):
        old=result.get(key);new=incoming.get(key)
        if old is None and key in manually_cleared:
            if new is not None:
                conflicts.append({'field':key,'current_record':None,'incoming_source_record':new,
                    'resolution':'保留新系统人工清空，不从旧来源恢复；待医护核对'})
            continue
        owned=isinstance(old,dict) and old.get('source_case_id')==source_case_id
        if old is None or owned:
            if new!=old:
                changes[key]=new
                if new is None:
                    result.pop(key,None)
                else:
                    result[key]=new
        elif new is not None and (old.get('value'),old.get('state','reported'),old.get('selected_options')) != (
            new.get('value'),new.get('state','reported'),new.get('selected_options')):
            conflicts.append({'field':key,'current_record':old,'incoming_source_record':new,
                'resolution':'保留新系统人工记录，两份来源并列待核对'})
    return result,changes,conflicts


def verify_raw(path,expected_digest):
    try:
        digest=hashlib.sha256()
        with gzip.open(path,'rb') as stream:
            while chunk:=stream.read(1024*1024):
                digest.update(chunk)
        return digest.hexdigest()==expected_digest
    except (OSError,EOFError):
        return False


async def legacy_context(resident_id, budget=35000, diagnostics=None):
    from sqlalchemy import select
    from open_webui.internal.db import get_async_db
    from open_webui.models.care_legacy import CareLegacyArchive
    from open_webui.models.hospital import Resident
    from open_webui.utils.care_context_budget import scope_allowed
    async with get_async_db() as db:
        rows = (await db.scalars(select(CareLegacyArchive).where(CareLegacyArchive.resident_id==resident_id))).all()
        hospital_id = await db.scalar(select(Resident.group_id).where(Resident.id == resident_id))
        if os.getenv('CARE_SOURCE_CONTEXT_POLICY', '').strip() == 'v1' and scope_allowed(hospital_id):
            from open_webui.utils.care_context import assemble_legacy_context, TokenMeter
            from open_webui.utils.care_context_budget import enabled as budget_enabled, Meter, positive
            selection = {}
            if budget_enabled():
                meter = Meter()
                selection = {'meter': TokenMeter(meter.counter, meter.name),
                    'soft_budget': min(positive('CARE_CONTEXT_SOURCE_SOFT_TOKENS', 16000),
                                       positive('CARE_CONTEXT_SOFT_INPUT_TOKENS', 32000))}
            result, manifest = assemble_legacy_context([
                {'id': row.id, 'resident_id': row.resident_id, 'hospital_id': row.hospital_id, 'source_case_id': row.source_case_id,
                 'source_revision': row.source_revision, 'source_digest': row.source_digest,
                 'source_updated_at': row.source_updated_at, 'sections': row.sections} for row in rows
            ], resident_id=resident_id, hospital_id=hospital_id, **selection)
            result['coverage_summary'] = {key: value for key, value in manifest.items() if key not in ('coverage', 'expected_payloads')}
            if diagnostics is not None:
                diagnostics['care_source_context'] = manifest
            return [result]
        result=[]
        for row in rows:
            # Recent intake/clinical text comes first; full historical originals
            # remain readable through the protected history interface.
            sections = row.sections
            selected = {'source_case_id':row.source_case_id,'source_revision':row.source_revision,
                'source_digest':row.source_digest,'source_updated_at':row.source_updated_at,'sections':{}}
            omitted=[]
            nodes=[('boundary',sections.get('boundary')),('identity',sections.get('identity'))]
            current=sections.get('current') or {}
            nodes.append(('migration_conflicts',sections.get('migration_conflicts')))
            nodes.append(('withdrawn_attachments',sections.get('withdrawn_attachments')))
            nodes.extend(('current.'+key,current.get(key)) for key in ('intake',))
            nodes.extend(('current.workflow.'+key,(current.get('workflow') or {}).get(key)) for key in ('observations','urgent_screening'))
            nodes.extend(('current.'+key,current.get(key)) for key in ('clinician_review','workflow','clinical_state','assessment'))
            nodes.extend((key,sections.get(key)) for key in ('patient_text','encounters','previous_sessions','reports','events'))
            for key,value in nodes:
                size=len(canonical(value))
                if size<=budget:
                    selected['sections'][key]=value;budget-=size
                else:
                    omitted.append(key)
            selected['omitted_sections']=omitted
            selected['read_more']={'tool':'read_care_archive_history','archive_id':row.id,
                'instruction':'仅在工具确实可用时按原始分段继续读取，不能声称未读取的部分已经参与判断。'}
            selected['source_type']='legacy_original_with_original_confirmation_status'
            result.append(selected)
        return result
