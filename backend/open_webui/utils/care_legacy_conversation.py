"""Read-only presentation of source documents, never new clinical messages or facts."""
import hashlib
import json
from datetime import datetime

TITLES = {'reasoning': '中西医诊断与鉴别', 'wellness': '康养方案', 'treatment_assist': '治疗辅助',
          'clinical_document': '历史方案（原类型未记录）'}


def workflow_of(snapshot):
    value = snapshot.get('workflow')
    return value if isinstance(value, dict) else {}


def document_order(item):
    try:
        timestamp = datetime.fromisoformat(str(item.get('created_at')).replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError, OverflowError):
        timestamp = float('-inf')
    return timestamp, item['id']


def conversation_documents(sections):
    """Keep source content verbatim; snapshots of the same source ID appear once.

    Saved candidates are the source UI's documents. Completed jobs are a fallback
    for older records without candidates. Rejected/failed attempts stay in the
    protected original archive and never masquerade as completed clinical output.
    """
    documents, seen = [], set()
    snapshots = [('current', sections.get('current'))]
    for key in ('encounters', 'previous_sessions'):
        snapshots.extend((f'{key}.{index}', item) for index, item in enumerate(sections.get(key) or []))
    # A job can survive in an older snapshot while its saved candidate is in
    # another. Resolve these aliases across all snapshots before fallback.
    represented_jobs = {record.get('job_id') for _, snapshot in snapshots if isinstance(snapshot, dict)
                        for collection in ('reasoning_models', 'care_plans')
                        for record in workflow_of(snapshot).get(collection, []) or []
                        if isinstance(record, dict) and record.get('content') and record.get('job_id')}
    for path, snapshot in snapshots:
        if not isinstance(snapshot, dict):
            continue
        workflow = workflow_of(snapshot)
        jobs = workflow.get('jobs') or {}
        if not isinstance(jobs, dict):
            jobs = {}
        encounter = str(snapshot.get('encounter_id') or snapshot.get('id') or path)

        def add(kind, record, content, source_path, source_id, job=None):
            if kind not in TITLES or not content or not isinstance(content, (dict, str, list)):
                return
            identity = f'{kind}:{source_id}'
            if identity in seen:
                return
            seen.add(identity)
            raw = (job or {}).get('raw_output')
            encoded = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            confirmations = [item for item in workflow.get('diagnosis_confirmations', [])
                             if isinstance(item, dict) and record.get('model_id') and item.get('model_id') == record['model_id']]
            documents.append({
                'id': identity, 'kind': kind, 'title': TITLES[kind] + record.get('title_suffix', ''), 'content': content,
                'encounter_id': encounter, 'encounter_number': snapshot.get('encounter_number'),
                'encounter_type': snapshot.get('encounter_type'), 'encounter_started_at': snapshot.get('started_at'),
                'is_current_encounter': path == 'current',
                'functional_trial': workflow.get('functional_trial') if isinstance(workflow.get('functional_trial'), bool) else None,
                'document_version': record.get('version'),
                'supersedes_document_id': record.get('supersedes_model_id') or record.get('supersedes_plan_id'),
                'created_at': record.get('created_at') or (job or {}).get('finished_at') or (job or {}).get('created_at'),
                'source_path': source_path, 'content_sha256': hashlib.sha256(encoded.encode()).hexdigest(),
                'raw_output': raw if isinstance(raw, str) else None,
                'raw_sha256': hashlib.sha256(raw.encode()).hexdigest() if isinstance(raw, str) else None,
                'source_status': record.get('status') or 'not_recorded',
                'origin': record.get('origin') or 'not_recorded',
                'confirmations': [{key: item.get(key) for key in ('selected_at', 'confirmed_at', 'valid_until', 'scope', 'clinical')}
                                  for item in confirmations] if kind == 'reasoning' else [],
            })

        for collection, id_key in (('reasoning_models', 'model_id'), ('care_plans', 'plan_id')):
            for index, record in enumerate(workflow.get(collection) or []):
                if not isinstance(record, dict):
                    continue
                job_id = record.get('job_id')
                job = jobs.get(job_id) or {}
                kind = 'reasoning' if collection == 'reasoning_models' else record.get('mode')
                add(kind, record, record.get('content'), f'{path}.workflow.{collection}.{index}.content',
                    record.get(id_key) or f'{encounter}:{collection}:{index}', job)
        for job_id, job in jobs.items():
            if not isinstance(job, dict) or job_id in represented_jobs or job.get('status') != 'completed':
                continue
            kind = 'reasoning' if job.get('kind') == 'reasoning' else job.get('mode')
            raw = job.get('raw_output')
            if not isinstance(raw, str) or not raw.strip():
                continue
            try:
                content = json.loads(raw)
            except ValueError:
                content = raw
            add(kind, {'status': 'not_recorded'}, content, f'{path}.workflow.jobs.{job_id}.raw_output', job_id, job)
        # Pre-workflow versions saved the same documents directly in clinician
        # review snapshots. These are source documents too, not regenerated text.
        review = snapshot.get('clinician_review') or {}
        if not isinstance(review, dict):
            continue

        def review_document(kind, content, key, actor, status, created):
            metadata = {'format', 'mode', 'recommendation_mode', 'status', 'document_status', 'draft_status',
                        'document_generated_at', 'document_quality_notice', 'document_draft_coverage', 'document_feedback'}
            if not isinstance(content, dict) or not any(value for key, value in content.items() if key not in metadata):
                return
            digest = hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            source_id = f'legacy:{encounter}:{key}:{created}:{digest}'
            add(kind, {'origin': actor, 'status': status or 'not_recorded', 'created_at': created,
                       'title_suffix': {'legacy_ai': ' · 原AI草稿', 'legacy_doctor': ' · 医生修订',
                                        'legacy_saved': ' · 原保存版本'}[actor]},
                content, f'{path}.clinician_review.{key}', source_id)

        review_document('reasoning', review.get('diagnosis_ai_snapshot'), 'diagnosis_ai_snapshot',
                        'legacy_ai', 'draft', review.get('generated_at'))
        diagnosis = review.get('diagnosis_doctor_snapshot')
        diagnosis_current = isinstance(diagnosis, dict) and all(review.get(key) == value for key, value in diagnosis.items())
        review_document('reasoning', diagnosis, 'diagnosis_doctor_snapshot', 'legacy_doctor',
                        review.get('diagnosis_status') if diagnosis_current else None,
                        review.get('diagnosis_confirmed_at') if diagnosis_current and review.get('diagnosis_status') == 'confirmed' else None)
        for key, actor in (('document_ai_snapshots_by_mode', 'legacy_ai'), ('document_drafts_by_mode', 'legacy_saved')):
            modes = review.get(key) or {}
            if not isinstance(modes, dict):
                continue
            for mode, content in modes.items():
                if mode not in ('wellness', 'treatment_assist') or not isinstance(content, dict):
                    continue
                review_document(mode, content, key + '.' + mode, actor,
                                'draft' if actor == 'legacy_ai' else content.get('document_status'),
                                content.get('document_generated_at') or
                                (review.get('document_generated_at') if mode == review.get('recommendation_mode') else None))
        for key, actor in (('document_ai_snapshot', 'legacy_ai'), ('document_doctor_snapshot', 'legacy_doctor')):
            content = review.get(key)
            if not isinstance(content, dict):
                continue
            mode = content.get('recommendation_mode') or review.get('recommendation_mode')
            if mode not in ('wellness', 'treatment_assist'):
                mode = 'clinical_document'
            # The per-mode AI snapshot is the durable successor of this alias.
            ai_modes = review.get('document_ai_snapshots_by_mode')
            if actor == 'legacy_ai' and isinstance(ai_modes, dict) and ai_modes.get(mode):
                continue
            feedback_modes = review.get('document_feedback_by_mode')
            feedback = feedback_modes.get(mode) if isinstance(feedback_modes, dict) else None
            if not isinstance(feedback, dict):
                active_feedback = review.get('document_feedback')
                feedback = active_feedback if isinstance(active_feedback, dict) and active_feedback.get('recommendation_mode') == mode else {}
            # Global reviewed_at/document_status may belong to another tab or a
            # later diagnosis edit. Do not attach them to this saved document.
            doctor_status = {'captured': 'confirmed', 'draft_saved': 'draft'}.get(feedback.get('status'))
            review_document(mode, content, key, actor, 'draft' if actor == 'legacy_ai' else doctor_status,
                            review.get('document_generated_at') if actor == 'legacy_ai' else feedback.get('captured_at'))
    for index, report in enumerate(sections.get('reports') or []):
        if not isinstance(report, dict) or not isinstance(report.get('reply'), str) or not report['reply'].strip():
            continue
        raw = report['reply']
        encoded = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        identity = 'report:' + str(report.get('version', index)) + ':' + str(index)
        documents.append({'id': identity, 'kind': 'historical_report', 'title': '历史报告',
            'content': raw, 'encounter_id': identity, 'encounter_number': None, 'created_at': report.get('created_at'),
            'encounter_type': None, 'encounter_started_at': None, 'is_current_encounter': False,
            'functional_trial': None, 'document_version': report.get('version'), 'supersedes_document_id': None,
            'source_path': f'reports.{index}.reply', 'content_sha256': hashlib.sha256(encoded.encode()).hexdigest(),
            'raw_output': raw, 'raw_sha256': hashlib.sha256(raw.encode()).hexdigest(),
            'source_status': 'not_recorded', 'origin': 'legacy_report', 'confirmations': [],
            'source_disclaimers': report.get('disclaimers') or [], 'report_type': report.get('report_type')})
    # Missing dates remain explicitly undated; never replace with migration time.
    documents.sort(key=document_order)
    return documents
