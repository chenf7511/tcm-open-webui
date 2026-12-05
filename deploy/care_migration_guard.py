"""Preserve native clinical work during a source-owned incremental import.

Source corrections may update their own intake fields and attachment pointers.
Native notes, adopted plans, messages, uploads and manual intake edits may not
be overwritten. This guard checks those invariants against the stopped DB.
"""
import json
TABLES=('hospital_resident','hospital_feedback','hospital_resident_event','customer_care_state',
    'customer_care_document','customer_care_task','chat','chat_message','chat_file','file','folder','access_grant')


def capture(db):
    result={}
    for table in TABLES:
        columns=[r[1] for r in db.execute('PRAGMA table_info("'+table+'")')]
        result[table]={str(row[columns.index('id' if 'id' in columns else 'resident_id')]):dict(zip(columns,row)) for row in db.execute('SELECT * FROM "'+table+'"')}
    return result


def obj(value):return json.loads(value) if isinstance(value,str) else value or {}


def verify(before,after,resident_sources):
    affected=set(resident_sources.values())
    owned_files={key for key,row in before['file'].items() if obj(row['meta']).get('source')=='legacy_original' and obj(row['meta']).get('legacy_source_case_id') in affected}
    owned_chats={row['chat_id'] for key,row in before['hospital_resident'].items() if key in resident_sources}
    for table,rows in before.items():
        for key,old in rows.items():
            new=after[table].get(key)
            if new==old:continue
            if table=='customer_care_state' and old['resident_id'] in resident_sources and new:
                source=resident_sources[old['resident_id']];old_intake=obj(old['intake']);new_intake=obj(new['intake'])
                assert all(new_intake.get(field)==value for field,value in old_intake.items() if not isinstance(value,dict) or value.get('source_case_id')!=source),'Native intake correction was changed'
                cleared={field for row in before['customer_care_document'].values() if row.get('resident_id')==old['resident_id'] and row.get('kind')=='intake_record' for field in obj(row.get('source')).get('cleared_fields',[])}
                assert all(field not in new_intake for field in cleared if field not in old_intake),'Manually cleared intake was restored'
                assert {k:v for k,v in old.items() if k not in ('intake','revision')}=={k:v for k,v in new.items() if k not in ('intake','revision')}
            elif table=='chat' and key in owned_chats and new:
                assert {k:v for k,v in old.items() if k!='chat'}=={k:v for k,v in new.items() if k!='chat'},'Native chat attributes changed'
                old_chat=obj(old['chat']);new_chat=obj(new['chat'])
                assert {k:v for k,v in old_chat.items() if k!='files'}=={k:v for k,v in new_chat.items() if k!='files'},'Native conversation body changed'
                assert all(item in new_chat.get('files',[]) for item in old_chat.get('files',[]) if item.get('id') not in owned_files),'Native attachment removed'
            elif table=='file' and key in owned_files and new:
                if obj(new['meta']).get('legacy_active') is False:
                    assert obj(new['data']).get('content')==obj(old['data']).get('content'),'Withdrawn source overwrote historical native text'
                assert {k:v for k,v in old.items() if k not in ('hash','filename','path','updated_at','data','meta')}=={k:v for k,v in new.items() if k not in ('hash','filename','path','updated_at','data','meta')}
                for field,allowed in [('data',{'legacy_attachment','source_revision','content','legacy_source_content_sha256','legacy_content_confirmation','legacy_incoming_content','legacy_withdrawal_note'}),('meta',{'legacy_active','legacy_source_case_id','name','content_type','size'})]:
                    assert {k:v for k,v in obj(old[field]).items() if k not in allowed}=={k:v for k,v in obj(new[field]).items() if k not in allowed},'Native file annotations changed'
            elif table=='chat_file' and new is None and old['chat_id'] in owned_chats and old['file_id'] in owned_files:continue
            else:raise AssertionError('Existing native clinical row changed: '+table)
    return True
