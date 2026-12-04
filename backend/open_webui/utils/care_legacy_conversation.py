"""Read-only presentation of source documents, never new clinical messages or facts."""
import hashlib
import json
from datetime import datetime

TITLES = {'reasoning': '中西医诊断与鉴别', 'wellness': '康养方案', 'treatment_assist': '治疗辅助'}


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
    for path, snapshot in snapshots:
        if not isinstance(snapshot, dict):
            continue
        workflow = snapshot.get('workflow') or {}
        if not isinstance(workflow, dict):
            continue
        jobs = workflow.get('jobs') or {}
        if not isinstance(jobs, dict):
            jobs = {}
        represented = set()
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
                             if isinstance(item, dict) and item.get('model_id') == record.get('model_id')]
            documents.append({
                'id': identity, 'kind': kind, 'title': TITLES[kind], 'content': content,
                'encounter_id': encounter, 'encounter_number': snapshot.get('encounter_number'),
                'created_at': record.get('created_at') or (job or {}).get('finished_at') or (job or {}).get('created_at'),
                'source_path': source_path, 'content_sha256': hashlib.sha256(encoded.encode()).hexdigest(),
                'raw_output': raw if isinstance(raw, str) else None,
                'raw_sha256': hashlib.sha256(raw.encode()).hexdigest() if isinstance(raw, str) else None,
                'source_status': record.get('status') or 'not_recorded',
                'origin': record.get('origin') or 'not_recorded',
                'confirmations': [{key: item.get(key) for key in ('selected_at', 'valid_until', 'scope', 'clinical')}
                                  for item in confirmations] if kind == 'reasoning' else [],
            })

        for collection, id_key in (('reasoning_models', 'model_id'), ('care_plans', 'plan_id')):
            for index, record in enumerate(workflow.get(collection) or []):
                if not isinstance(record, dict):
                    continue
                job_id = record.get('job_id')
                job = jobs.get(job_id) or {}
                if record.get('content'):
                    represented.add(job_id)
                kind = 'reasoning' if collection == 'reasoning_models' else record.get('mode')
                add(kind, record, record.get('content'), f'{path}.workflow.{collection}.{index}.content',
                    record.get(id_key) or f'{encounter}:{collection}:{index}', job)
        for job_id, job in jobs.items():
            if not isinstance(job, dict) or job_id in represented or job.get('status') != 'completed':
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
    # Missing dates remain explicitly undated; never replace with migration time.
    documents.sort(key=document_order)
    return documents
