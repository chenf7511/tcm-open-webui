"""Source-owned attachment updates never overwrite native text corrections."""
import hashlib,json


def attachment_content(case,identifier):
    fields={'id','event_type','content','source','occurred_at','created_at','review_status','review_note','reviewed_by_user_id','reviewed_at'}
    records=[{key:value for key,value in event.items() if key in fields} for event in case.get('events') or [] if event.get('related_attachment_id')==identifier]
    return json.dumps({'source':'原系统识别与人工核实记录','records':records},ensure_ascii=False,sort_keys=True,separators=(',',':')) if records else ''


def merge_content(current,previous,incoming):
    unchanged=previous is not None and current==previous
    if unchanged or current==incoming:
        return {'content':incoming,'legacy_source_content_sha256':hashlib.sha256(incoming.encode()).hexdigest(),
            'legacy_content_confirmation':'source_version_retained','legacy_incoming_content':''},False
    return {'content':current,'legacy_incoming_content':incoming,
        'legacy_content_confirmation':'native_text_preserved_source_change_pending_review'},True
