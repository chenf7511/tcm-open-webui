"""Idempotent hospital import. Default is read-only preflight, never inference.

Run inside the already-migrated care container with ENABLE_DB_MIGRATIONS=false.
An export directory is mounted read-only. Originals must be prepared at their
deterministic upload paths before --apply (host-side hardlinks are supported).
"""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import time
from uuid import uuid4, uuid5, NAMESPACE_URL


def stable(value):
    return str(uuid5(NAMESPACE_URL, 'care-legacy-v1:'+value))


def file_id(namespace, case_id, attachment_id):
    return stable(namespace+':attachment:'+case_id+':'+attachment_id)


def blob_name(namespace, case_id, attachment):
    return 'legacy-'+file_id(namespace,case_id,attachment['source_attachment_id'])+Path(attachment['original']['filename']).suffix.lower()[:12]


def checksum(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        while part:=stream.read(1024*1024):
            digest.update(part)
    return digest.hexdigest()


async def run(args):
    from sqlalchemy import select, func, text
    from open_webui.internal.db import get_async_db
    from open_webui.models.care_workspace import HospitalWorkspace
    from open_webui.models.care_legacy import CareLegacyIdentity, CareLegacyArchive, CareLegacyRevision
    from open_webui.models.auths import Auth
    from open_webui.models.users import User
    from open_webui.models.groups import GroupMember
    from open_webui.models.hospital import Resident, ResidentEvent
    from open_webui.models.folders import Folder
    from open_webui.models.chats import Chat, ChatFile
    from open_webui.models.files import File
    from open_webui.models.access_grants import AccessGrant
    from open_webui.models.customer_care import CareState, CareDocument
    from open_webui.models.care_expert import CareExpertTarget
    from open_webui.models.care_queue import CareChatLane
    from open_webui.models.care_files import CareFileOrigin
    from open_webui.models.customer_purge import PurgeReceipt
    from open_webui.utils.care_legacy import clinical_projection, preserve_raw, source_name, project_intake, merge_imported_intake, PROJECTION_VERSION
    from open_webui.utils.customer_care import intake_progress_id
    from open_webui.utils.care_expert import canonical, sha
    from open_webui.utils.auth import get_password_hash
    from open_webui.utils.care_import_content import attachment_content,merge_content
    from open_webui.config import UPLOAD_DIR
    import secrets
    snapshot_path=Path(args.snapshot).resolve()
    if checksum(snapshot_path)!=args.snapshot_sha256:
        raise ValueError('export_manifest_hash_mismatch')
    snapshot=json.loads(snapshot_path.read_text(encoding='utf-8'))
    if snapshot.get('schema')!='qiyuan-legacy-export-v2' or snapshot.get('namespace')!='api.ican.vip' or snapshot.get('quarantine'):
        raise ValueError('unsupported_or_unresolved_export_scope')
    scope_map=json.loads(Path(args.scope_file).read_text(encoding='utf-8'))
    scope=scope_map.get('hospitals',{}).get(snapshot.get('hospital_key'))
    if not scope or snapshot.get('hospital_scope')!=scope or snapshot.get('organizations')!=scope['aliases'] or snapshot.get('hospital_scope_digest')!=sha(canonical(scope)):
        raise ValueError('source_hospital_scope_not_explicitly_mapped')
    namespace=snapshot['namespace'];root=snapshot_path.parent
    async with get_async_db() as db:
        hospital=await db.get(HospitalWorkspace,args.hospital_id)
        if not hospital or not hospital.active:
            raise ValueError('target_hospital_not_active')
        if hospital.name!=scope['name'] and not args.qa:
            raise ValueError('target_hospital_organization_mismatch')
        custodian=await db.get(User,hospital.owner_id)
        if not custodian or custodian.role!='admin':
            raise ValueError('invalid_target_custodian')
        if args.qa:
            import os
            if os.getenv('APP_BUILD_HASH')!='care-platform-qa-20261204':
                raise ValueError('qa_override_requires_isolated_qa')
        before={'users':await db.scalar(select(func.count()).select_from(User)),
            'archives':await db.scalar(select(func.count()).select_from(Resident))}
        tombstones={identifier for records in (await db.scalars(select(PurgeReceipt.record_ids))).all() for identifier in records}
    counts={'accounts_new':0,'accounts_existing':0,'archives_new':0,'archives_updated':0,'archives_unchanged':0,
        'originals':0,'unavailable_originals':0,'source_hashes_verified':0,'purged_sources_skipped':0,'stale_exports_skipped':0}
    identities={};now=int(time.time())
    for account in snapshot['accounts']:
        expert=account.get('expert_authorization_source')=='EXPERT_REVIEW_SUPER_EXPERT_IDS'
        if account.get('source_status')!='active' or not account.get('professional_approved') or (account['organization'] not in snapshot['organizations'] and not expert):
            raise ValueError('source_account_not_approved_in_hospital_scope')
        principal=account['principal_id']
        target=stable(namespace+':principal:'+principal)
        async with get_async_db() as db:
            links=(await db.scalars(select(CareLegacyIdentity).where(CareLegacyIdentity.namespace==namespace,
                CareLegacyIdentity.source_user_id.in_(account['aliases'])))).all()
            existing_ids={item.user_id for item in links}
            if len(existing_ids)>1:
                raise ValueError('conflicting_existing_identity_links')
            if existing_ids:
                target=next(iter(existing_ids))
            existing=await db.get(User,target)
            counts['accounts_existing' if existing else 'accounts_new']+=1
            for alias in account['aliases']:
                identities[alias]=target
            if not args.apply:
                continue
            if not existing:
                email='legacy+'+sha(namespace+':'+principal)[:24]+'@accounts.ican.vip'
                # This random credential is not distributed or retained in logs.
                # Users authenticate through the original verified phone account.
                db.add(Auth(id=target,email=email,password=await get_password_hash(secrets.token_urlsafe(48)),
                    active=True,session_stamp=str(uuid4())))
                db.add(User(id=target,email=email,name=account['display_name'],role='user',
                    profile_image_url='/user.png',created_at=now,updated_at=now,last_active_at=now,
                    info={'source':'legacy_verified_professional','namespace':namespace}))
                await db.flush()
            elif existing.role not in ('admin','user'):
                raise ValueError('existing_target_account_inactive')
            linked={item.source_user_id for item in links}
            for alias in account['aliases']:
                if alias not in linked:
                    db.add(CareLegacyIdentity(id=stable(namespace+':identity:'+alias),namespace=namespace,
                        source_user_id=alias,source_principal_id=principal,user_id=target,source_status='active',created_at=now))
            if not await db.scalar(select(GroupMember.id).where(GroupMember.group_id==hospital.id,GroupMember.user_id==target)):
                db.add(GroupMember(id=str(uuid4()),group_id=hospital.id,user_id=target,created_at=now,updated_at=now))
            if expert:
                expert_target=await db.scalar(select(CareExpertTarget).where(CareExpertTarget.hospital_id==hospital.id,
                    CareExpertTarget.user_id==target))
                if not expert_target:
                    db.add(CareExpertTarget(id=stable(hospital.id+':expert:'+target),hospital_id=hospital.id,user_id=target,
                        name=account['display_name'],aliases=[account['display_name']],active=True))
                workspace=await db.get(HospitalWorkspace,hospital.id)
                workspace.maintainer_ids=list(dict.fromkeys([*(workspace.maintainer_ids or []),target]))
            await db.commit()
    attachments={}
    for item in snapshot['attachments']:
        attachments.setdefault(item['source_case_id'],[]).append(item)
        if item['available']:
            blob=root/'blobs'/item['blob']
            if not blob.resolve().is_relative_to(root) or checksum(blob)!=item['sha256']:
                raise ValueError('attachment_source_hash_mismatch')
            counts['originals']+=1
            if args.apply:
                destination=Path(UPLOAD_DIR)/blob_name(namespace,item['source_case_id'],item)
                if not destination.is_file() or checksum(destination)!=item['sha256']:
                    raise ValueError('original_attachment_not_prepared_at_target')
        else:
            counts['unavailable_originals']+=1
    for ref in snapshot['cases']:
        if stable(namespace+':resident:'+ref['id']) in tombstones:
            counts['purged_sources_skipped']+=1
            continue
        path=(root/ref['file']).resolve()
        if not path.is_relative_to(root) or checksum(path)!=ref['sha256']:
            raise ValueError('archive_source_hash_mismatch')
        raw=path.read_text(encoding='utf-8');case=json.loads(raw)
        if case['id']!=ref['id']:
            raise ValueError('archive_source_identity_mismatch')
        counts['source_hashes_verified']+=1
        author=identities.get(case.get('doctor_user_id')) or identities.get(case.get('owner_user_id'))
        if not author:
            raise ValueError('archive_creator_outside_migration_scope')
        archive_id=stable(namespace+':archive:'+case['id'])
        async with get_async_db() as db:
            if args.apply and db.bind.dialect.name=='sqlite':
                await db.execute(text('BEGIN IMMEDIATE'))
            if args.apply and any(stable(namespace+':resident:'+case['id']) in receipt
                for receipt in (await db.scalars(select(PurgeReceipt.record_ids))).all()):
                counts['purged_sources_skipped']+=1
                continue
            prior=await db.get(CareLegacyArchive,archive_id)
            if prior and prior.hospital_id!=hospital.id:
                raise ValueError('source_archive_already_belongs_to_another_hospital')
            if prior and prior.source_digest==ref['sha256'] and prior.sections.get('projection_version')==PROJECTION_VERSION:
                counts['archives_unchanged']+=1
                if args.apply:
                    preserve_raw(prior.resident_id,raw,ref['sha256'])
                continue
            if prior and (case.get('revision',1)<prior.source_revision or case.get('updated_at','')<prior.source_updated_at):
                counts['stale_exports_skipped']+=1
                continue
            if prior and prior.source_digest!=ref['sha256'] and case.get('revision',1)==prior.source_revision and case.get('updated_at','')==prior.source_updated_at:
                raise ValueError('source_revision_content_conflict')
            counts['archives_updated' if prior else 'archives_new']+=1
            if not args.apply:
                # Exercise projection in dry run too; preserve original raw separately.
                clinical_projection(case)
                continue
            previous_case=None
            if prior:
                from open_webui.utils.care_legacy import raw_root,verify_raw
                previous_version=await db.scalar(select(CareLegacyRevision).where(CareLegacyRevision.archive_id==prior.id,CareLegacyRevision.source_digest==prior.source_digest))
                if previous_version:
                    previous_path=(raw_root()/previous_version.raw_file).resolve()
                    if previous_path.is_relative_to(raw_root().resolve()) and verify_raw(previous_path,prior.source_digest):
                        import gzip
                        with gzip.open(previous_path,'rt',encoding='utf-8') as stream:previous_case=json.load(stream)
            resident_id=prior.resident_id if prior else stable(namespace+':resident:'+case['id'])
            source_file=preserve_raw(resident_id,raw,ref['sha256'])
            if not prior:
                folder_id=stable(namespace+':folder:'+case['id']);chat_id=stable(namespace+':chat:'+case['id'])
                number='QY-'+sha(namespace+':'+case['id'])[:24].upper()
                name=source_name(case);title=name+' · '+number
                db.add(Folder(id=folder_id,user_id=hospital.owner_id,name=title,data={'share_mode':'continue'},
                    meta={},is_expanded=False,created_at=now,updated_at=now))
                db.add(Chat(id=chat_id,user_id=hospital.owner_id,title=title,folder_id=folder_id,
                    chat={'id':chat_id,'title':title,'models':[hospital.model_id] if hospital.model_id else [],
                        'params':{},'files':[],'timestamp':now*1000},meta={'legacy_source':namespace},variables={},created_at=now,updated_at=now))
                await db.flush()
                resident=Resident(id=resident_id,group_id=hospital.id,number=number,name=name,folder_id=folder_id,
                    chat_id=chat_id,summary='',revision=1,updated_at=now,updated_by=author)
                db.add(resident)
                await db.flush()
                db.add(CareChatLane(resident_id=resident_id,active_request_id=None,fence=0,heartbeat=0))
                for permission in ('read','write'):
                    db.add(AccessGrant(id=str(uuid4()),resource_type='folder',resource_id=folder_id,
                        principal_type='group',principal_id=hospital.id,permission=permission,created_at=now))
                db.add(CareState(resident_id=resident_id,intake=project_intake(case,author),revision=1))
                # Existing source intake can be supplemented; never force a fresh form.
                db.add(CareDocument(id=intake_progress_id(resident_id),resident_id=resident_id,kind='intake_progress',
                    input_digest='legacy-initial-collection',source={'completed':True,'group_id':'clinical',
                        'legacy_source_case_id':case['id']},status='ready',body='',author_id=author,
                    author_name='岐元笔记迁移',created_at=now,updated_at=now))
                db.add(ResidentEvent(id=str(uuid4()),resident_id=resident_id,action='legacy_import',actor_id=hospital.owner_id,
                    actor_name='岐元笔记迁移',reason='保留原始档案与历史就诊；不自动采用旧草稿',revision=1,created_at=now))
                prior=CareLegacyArchive(id=archive_id,namespace=namespace,source_case_id=case['id'],hospital_id=hospital.id,
                    resident_id=resident_id,source_revision=case.get('revision',1),source_digest=ref['sha256'],
                    sections={},imported_at=now,source_updated_at=case.get('updated_at',''))
                db.add(prior)
                await db.flush()
            else:
                resident=await db.get(Resident,resident_id,with_for_update=True)
                if not resident:
                    raise ValueError('target_resident_mapping_missing')
                generated='QY-'+sha(namespace+':'+case['id'])[:24]
                if resident.number==generated:
                    resident.number=generated.upper()
                lane=await db.get(CareChatLane,resident_id,with_for_update=True)
                if lane and lane.active_request_id:
                    raise ValueError('target_archive_is_busy_retry_after_generation')
                await db.get(Chat,resident.chat_id,with_for_update=True)
            # Keep local corrections and adopted plans; synchronize only fields
            # still owned by this exact source archive.
            state=await db.get(CareState,resident_id,with_for_update=True)
            incoming=project_intake(case,author)
            manual_records=(await db.scalars(select(CareDocument.source).where(CareDocument.resident_id==resident_id,
                CareDocument.kind=='intake_record'))).all()
            manually_cleared={key for record in manual_records for key in record.get('cleared_fields',[])}
            merged,changes,conflicts=merge_imported_intake(state.intake if state else {},incoming,case['id'],manually_cleared)
            if state and changes:
                before_intake=state.intake
                state.intake=merged;state.revision+=1
                record_digest=ref['sha256']+':'+PROJECTION_VERSION
                if not await db.scalar(select(CareDocument.id).where(CareDocument.resident_id==resident_id,
                    CareDocument.kind=='intake_record',CareDocument.input_digest==record_digest)):
                    db.add(CareDocument(id=str(uuid4()),resident_id=resident_id,kind='intake_record',input_digest=record_digest,
                        source={'previous_intake':before_intake,'source':'legacy_incremental','source_case_id':case['id']},
                        status='ready',body=canonical(changes),author_id=hospital.owner_id,author_name='岐元笔记同步',created_at=now,updated_at=now))
            prior.sections={**clinical_projection(case),'migration_conflicts':conflicts}
            prior.source_digest=ref['sha256'];prior.source_revision=case.get('revision',1)
            prior.source_updated_at=case.get('updated_at','');prior.imported_at=now
            revision_id=stable(archive_id+':'+ref['sha256'])
            if not await db.get(CareLegacyRevision,revision_id):
                db.add(CareLegacyRevision(id=revision_id,archive_id=archive_id,
                    source_revision=prior.source_revision,source_digest=ref['sha256'],raw_file=source_file,imported_at=now))
            files=[]
            for item in attachments.get(case['id'],[]):
                if not item['available']:
                    continue
                identifier=file_id(namespace,case['id'],item['source_attachment_id'])
                original=item['original']
                existing_file=await db.get(File,identifier)
                content=attachment_content(case,item['source_attachment_id'])
                if not existing_file:
                    db.add(File(id=identifier,user_id=hospital.owner_id,hash=item['sha256'],filename=original['filename'],
                        path=str(Path(UPLOAD_DIR)/blob_name(namespace,case['id'],item)),
                        data={'legacy_attachment':original,'source_revision':prior.source_revision,
                            'content':content},
                        meta={'name':original['filename'],'content_type':original['content_type'],'size':item['bytes'],
                            'care_hospital_id':hospital.id,'source':'legacy_original','legacy_source_case_id':case['id'],
                            'legacy_active':True,'original_created_at':original.get('created_at')},
                        created_at=now,updated_at=now))
                    await db.flush()
                    db.add(CareFileOrigin(file_id=identifier,hospital_id=hospital.id,created_by=hospital.owner_id,created_at=now))
                    db.add(ChatFile(id=stable(resident.chat_id+':'+identifier),user_id=hospital.owner_id,
                        chat_id=resident.chat_id,message_id=None,file_id=identifier,created_at=now,updated_at=now))
                else:
                    content_update,content_conflict=merge_content(str((existing_file.data or {}).get('content') or ''),
                        attachment_content(previous_case,item['source_attachment_id']) if previous_case is not None else None,content)
                    if content_conflict:
                        prior.sections={**prior.sections,'migration_conflicts':[*prior.sections.get('migration_conflicts',[]),
                            {'file_id':identifier,'resolution':'保留新平台附件文字；原系统变更单独留存，待医护核对'}]}
                    existing_file.hash=item['sha256'];existing_file.filename=original['filename']
                    existing_file.path=str(Path(UPLOAD_DIR)/blob_name(namespace,case['id'],item))
                    existing_file.data={**(existing_file.data or {}),'legacy_attachment':original,
                        'source_revision':prior.source_revision,**content_update}
                    existing_file.meta={**(existing_file.meta or {}),'legacy_active':True,'legacy_source_case_id':case['id'],
                        'name':original['filename'],'content_type':original['content_type'],'size':item['bytes']}
                    existing_file.updated_at=now
                    if not await db.scalar(select(ChatFile.id).where(ChatFile.chat_id==resident.chat_id,ChatFile.file_id==identifier)):
                        db.add(ChatFile(id=stable(resident.chat_id+':'+identifier),user_id=hospital.owner_id,
                            chat_id=resident.chat_id,message_id=None,file_id=identifier,created_at=now,updated_at=now))
                files.append({'id':identifier,'name':original['filename'],'type':'file','status':'uploaded',
                    'url':'/api/v1/files/'+identifier+'/content','content_type':original['content_type'],
                    'source':'legacy_original','source_attachment_id':item['source_attachment_id']})
            chat=await db.get(Chat,resident.chat_id)
            existing_files=(chat.chat or {}).get('files') or []
            current_ids={item['id'] for item in files}
            from sqlalchemy import delete
            legacy_files=(await db.scalars(select(File).where(File.meta['source'].as_string()=='legacy_original',
                File.meta['legacy_source_case_id'].as_string()==case['id']))).all()
            withdrawn=[]
            for old in legacy_files:
                original_id=(old.data or {}).get('legacy_attachment',{}).get('id')
                if original_id and old.id==file_id(namespace,case['id'],original_id) and old.id not in current_ids:
                    old.meta={**(old.meta or {}),'legacy_active':False,'legacy_source_case_id':case['id']}
                    old.data={**(old.data or {}),
                        'legacy_withdrawal_note':'原系统已撤回此附件，历史引用待核对，不得再当作当前依据。',
                        'legacy_content_confirmation':'withdrawn_at_source_preserved_as_history'}
                    withdrawn.append({'file_id':old.id,'source_attachment_id':original_id,'source_revision':prior.source_revision,
                        'status':'withdrawn_at_source','note':'原系统已移除，历史引用待核对；未继续作为当前资料'})
                    await db.execute(delete(ChatFile).where(ChatFile.chat_id==resident.chat_id,ChatFile.file_id==old.id))
            prior.sections={**prior.sections,'withdrawn_attachments':withdrawn}
            withdrawn_ids={item['file_id'] for item in withdrawn}
            kept=[item for item in existing_files if item.get('id') not in withdrawn_ids|current_ids]
            chat.chat={**chat.chat,'files':kept+files}
            await db.commit()
        del case,raw
    async with get_async_db() as db:
        after={'users':await db.scalar(select(func.count()).select_from(User)),
            'archives':await db.scalar(select(func.count()).select_from(Resident))}
    print(json.dumps({'mode':'apply' if args.apply else 'dry_run','hospital_id':hospital.id,
        'snapshot_sha256':args.snapshot_sha256,'counts':counts,'before':before,'after':after,
        'model_requests':0,'source_writes':0},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--snapshot',required=True)
    parser.add_argument('--snapshot-sha256',required=True)
    parser.add_argument('--hospital-id',required=True)
    parser.add_argument('--scope-file',required=True)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--qa',action='store_true')
    args=parser.parse_args()
    try:
        asyncio.run(run(args))
    except Exception as error:
        print(json.dumps({'error_type':type(error).__name__,'reason':str(error) if isinstance(error,ValueError) else 'import_failed'}))
        raise SystemExit(1)
