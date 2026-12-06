"""Read-only, explicitly scoped legacy export. Run with the source server's Python.

Exports stay in a private server directory. Never exports sessions, SMS secrets,
passwords or unrelated hospitals. No imports of application startup modules.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)


def sha(value):
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def file_sha(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        while part:=stream.read(1024*1024):
            digest.update(part)
    return digest.hexdigest()


def atomic_text(path,value):
    temporary=path.with_name(path.name+'.'+uuid4().hex+'.tmp')
    try:
        with temporary.open('w',encoding='utf-8') as stream:
            stream.write(value);stream.flush();os.fsync(stream.fileno())
        temporary.chmod(0o600)
        os.replace(temporary,path)
    finally:
        temporary.unlink(missing_ok=True)


def walk(value, path=''):
    if isinstance(value, dict):
        yield path, value
        for key, item in value.items():
            yield from walk(item, path+'.'+key)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item, path+'[]')


def export_cases(db, scope, args, env, project, output):
    accepted, quarantine, attachment_manifest = [], [], []
    fields = Counter()
    blobs, case_dir = output/'blobs', output/'cases'
    for folder in (blobs, case_dir):
        folder.mkdir(mode=0o700, exist_ok=True)
    upload_root = Path(env.get('UPLOAD_STORE_DIR') or '.private/uploads')
    if not upload_root.is_absolute():
        upload_root = project/upload_root
    upload_root = upload_root.resolve()
    # The driver fetches one archive at a time instead of buffering all records.
    with db.cursor(name='care_scoped_cases') as cursor:
        cursor.itersize = 1
        cursor.execute('SELECT id,data FROM tcm_cases WHERE owner_user_id=ANY(%s) OR doctor_user_id=ANY(%s) ORDER BY id',
            (sorted(scope), sorted(scope)))
        for source_id,case in cursor:
            if case.get('id')!=source_id or not source_id or any(part in source_id for part in ('/','\\','..')):
                raise RuntimeError('source_archive_identifier_mismatch')
            provenance = case.get('creation_provenance') or {}
            organizations = {str(value).strip() for key,value in provenance.items() if key in ('organization','hospital') and value}
            if organizations and not organizations.intersection(args.organization):
                quarantine.append({'source_case_id':case['id'],'reason':'conflicting_hospital_provenance'})
                continue
            raw = canonical(case)
            name = sha(raw)+'.json'
            target = case_dir/name
            import shutil
            if shutil.disk_usage(output).free - len(raw.encode()) < 768*1024*1024:
                raise RuntimeError('insufficient_disk_reserve_for_scoped_export')
            atomic_text(target,raw)
            accepted.append({'id':case['id'],'file':'cases/'+name,'sha256':sha(raw),
                'bytes':len(raw.encode()),'revision':case.get('revision',1)})
            del raw
            seen = {}
            for field, item in walk(case):
                fields[field] += 1
            authoritative=[item for event in case.get('events') or [] for item in event.get('attachments') or []]
            for item in authoritative:
                if not isinstance(item,dict) or not item.get('storage_path') or not item.get('id') or not item.get('filename'):
                    raise RuntimeError('invalid_authoritative_attachment_metadata')
                if item['id'] in seen:
                    if seen[item['id']]!=canonical(item):
                        raise RuntimeError('authoritative_attachment_metadata_conflict')
                    continue
                seen[item['id']]=canonical(item)
                entry = {'source_case_id':case['id'],'source_attachment_id':item['id'],'original':item,'available':False}
                path = Path(item['storage_path'])
                resolved = (path if path.is_absolute() else upload_root/path).resolve()
                case_root=(upload_root/source_id).resolve()
                if case_root.parent==upload_root and case_root.name==source_id and resolved.is_relative_to(case_root) and resolved.is_file():
                    digest = hashlib.sha256()
                    with resolved.open('rb') as source:
                        while chunk := source.read(1024*1024):
                            digest.update(chunk)
                    blob = blobs/digest.hexdigest()
                    import shutil
                    if not blob.exists() or file_sha(blob)!=digest.hexdigest():
                        if shutil.disk_usage(output).free - resolved.stat().st_size < 768*1024*1024:
                            raise RuntimeError('insufficient_disk_reserve_for_original_attachment')
                        temporary=blobs/(digest.hexdigest()+'.'+uuid4().hex+'.tmp')
                        try:
                            with resolved.open('rb') as source, temporary.open('wb') as destination:
                                shutil.copyfileobj(source,destination,1024*1024)
                                destination.flush();os.fsync(destination.fileno())
                            if file_sha(temporary)!=digest.hexdigest():
                                raise RuntimeError('attachment_changed_during_export')
                            temporary.chmod(0o600)
                            os.replace(temporary,blob)
                        finally:
                            temporary.unlink(missing_ok=True)
                    entry.update(available=True,sha256=digest.hexdigest(),bytes=resolved.stat().st_size,blob=blob.name)
                else:
                    entry['unavailable_reason']='outside_this_archive_upload_root_or_missing'
                attachment_manifest.append(entry)
    return accepted, quarantine, fields, attachment_manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--hospital-key', required=True)
    parser.add_argument('--scope-file', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    scope_map=json.loads(Path(args.scope_file).read_text(encoding='utf-8'))
    hospital_scope=scope_map.get('hospitals',{}).get(args.hospital_key)
    if not hospital_scope or not hospital_scope.get('aliases') or hospital_scope.get('name') not in hospital_scope['aliases']:
        raise RuntimeError('hospital_requires_explicit_verified_scope_mapping')
    args.organization=hospital_scope['aliases']
    output = Path(args.output).resolve()
    if not str(output).startswith('/root/care-migration-') or output == Path('/root'):
        raise RuntimeError('export_requires_dedicated_private_directory')
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    output.chmod(0o700)
    pid = subprocess.check_output(['systemctl', 'show', 'tcm-agent.service', '-p', 'MainPID', '--value'], text=True).strip()
    env = dict(item.decode().split('=', 1) for item in Path('/proc/'+pid+'/environ').read_bytes().split(b'\0') if b'=' in item)
    project = Path('/root/projects/tcm-agent')
    from dotenv import dotenv_values
    env = {**dotenv_values(project/'.env'), **env}
    import psycopg
    with psycopg.connect(env['DATABASE_URL'], autocommit=True, connect_timeout=8,
        application_name='care_scoped_legacy_export', options='-c default_transaction_read_only=on -c statement_timeout=30000') as db:
        db.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
        applications = [row[0] for row in db.execute("""SELECT r.data FROM tcm_doctor_access_requests r
            JOIN tcm_users u ON u.user_id=r.user_id WHERE r.status='approved' AND u.status='active'
            AND r.data->>'organization'=ANY(%s) ORDER BY r.updated_at,r.id""", (args.organization,))]
        seeds = {row['user_id'] for row in applications}
        identities = [row[0] for row in db.execute("SELECT data FROM tcm_account_identities WHERE status='active'")]
        scope = set(seeds)
        while True:
            before = len(scope)
            for row in identities:
                if row['principal_id'] in scope or row['legacy_user_id'] in scope:
                    scope.update((row['principal_id'], row['legacy_user_id']))
            if before == len(scope):
                break
        scoped_links = [row for row in identities if row['principal_id'] in scope or row['legacy_user_id'] in scope]
        aliases = {}
        for row in scoped_links:
            aliases.setdefault(row['legacy_user_id'], set()).add(row['principal_id'])
        ambiguous = [key for key, values in aliases.items() if len(values)>1]
        if ambiguous:
            raise RuntimeError('ambiguous_canonical_identity_requires_resolution')
        canonical_ids = {key: next(iter(aliases.get(key, {key}))) for key in scope}
        users = {row[0]: row[1] for row in db.execute('SELECT user_id,data FROM tcm_users WHERE user_id=ANY(%s)', (sorted(scope),))}
        approved = {row[0] for row in db.execute("SELECT user_id FROM tcm_doctor_access_requests WHERE status='approved'")}
        accounts = []
        for principal in sorted(set(canonical_ids.values())):
            members = sorted(key for key, value in canonical_ids.items() if value == principal)
            user = users.get(principal)
            if not user or user['status'] != 'active' or not any(key in approved for key in members):
                raise RuntimeError('canonical_account_not_active_or_approved')
            profiles = [row for row in applications if row['user_id'] in members]
            if not profiles:
                raise RuntimeError('canonical_account_missing_hospital_approval')
            profile = profiles[-1]
            accounts.append({'principal_id': principal, 'aliases': members, 'source_role': user['role'],
                'source_status': user['status'], 'professional_approved': True, 'display_name': profile['name'],
                'organization': profile['organization'], 'department': profile.get('department', ''),
                'created_at': user['created_at'], 'updated_at': user['updated_at']})
        # Existing explicit expert grants are evidence for cross-hospital access;
        # an expert's unrelated personal archives are never added to this export.
        expert_ids={item.strip() for item in env.get('EXPERT_REVIEW_SUPER_EXPERT_IDS','').split(',') if item.strip()}
        expert_setup_required=[]
        for expert_id in sorted(expert_ids):
            principals={row['principal_id'] for row in identities if row['legacy_user_id']==expert_id}
            if len(principals)>1:
                raise RuntimeError('ambiguous_existing_expert_identity')
            principal=next(iter(principals),expert_id)
            members={principal,expert_id,*(row['legacy_user_id'] for row in identities if row['principal_id']==principal)}
            expert_user=db.execute('SELECT data FROM tcm_users WHERE user_id=%s',(principal,)).fetchone()
            profiles=[row[0] for row in db.execute("SELECT data FROM tcm_doctor_access_requests WHERE user_id=ANY(%s) AND status='approved' ORDER BY updated_at",(sorted(members),))]
            if not expert_user or expert_user[0]['status']!='active' or (expert_user[0]['role']!='admin' and not profiles):
                expert_setup_required.append({'source_user_id':expert_id,'reason':'configured_grant_has_no_active_verified_account'})
                continue
            existing=next((item for item in accounts if item['principal_id']==principal),None)
            if not existing:
                profile=profiles[-1] if profiles else {}
                existing={'principal_id':principal,'aliases':sorted(members),'source_role':expert_user[0]['role'],
                    'source_status':'active','professional_approved':True,'display_name':profile.get('name') or '专家复核',
                    'organization':profile.get('organization',''),'department':profile.get('department',''),
                    'created_at':expert_user[0]['created_at'],'updated_at':expert_user[0]['updated_at']}
                accounts.append(existing)
            existing['expert_authorization_source']='EXPERT_REVIEW_SUPER_EXPERT_IDS'
        accepted, quarantine, fields, attachment_manifest = export_cases(db, scope, args, env, project, output)
        db.execute('ROLLBACK')
    snapshot = {'schema':'qiyuan-legacy-export-v2','namespace':'api.ican.vip', 'organizations': args.organization,
        'hospital_key':args.hospital_key,'hospital_scope':hospital_scope,'hospital_scope_digest':sha(canonical(hospital_scope)),
        'captured_at': datetime.now(timezone.utc).isoformat(),
        'source_commit': subprocess.check_output(['git','-C',str(project),'rev-parse','HEAD'], text=True).strip(),
        'accounts': accounts, 'cases': accepted, 'attachments': attachment_manifest, 'quarantine': quarantine,
        'expert_setup_required':expert_setup_required}
    raw = canonical(snapshot)
    target = output/('snapshot-'+sha(raw)+'.json')
    atomic_text(target,raw)
    report = {'schema':snapshot['schema'],'snapshot_file':str(target),'sha256':sha(raw),
        'canonical_accounts':len(accounts),'identity_aliases':sum(len(item['aliases']) for item in accounts),
        'existing_authorized_experts':sum(bool(item.get('expert_authorization_source')) for item in accounts),
        'expert_setup_required':len(expert_setup_required),
        'archives':len(accepted),'quarantined':len(quarantine),'attachments':len(attachment_manifest),
        'originals_available':sum(item['available'] for item in attachment_manifest),
        'structure_fields':sorted(fields), 'source_writes':0, 'target_writes':0}
    atomic_text(output/'manifest.json',canonical(report))
    print(json.dumps({key:value for key,value in report.items() if key!='structure_fields'}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'error_type':type(error).__name__, 'reason':str(error) if isinstance(error, RuntimeError) else 'export_failed'}))
        raise SystemExit(1)
