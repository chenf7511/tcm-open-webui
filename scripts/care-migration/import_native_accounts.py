"""Native identities/approval from retained sources. Dry-run by default.

Run inside the NEW image, with the care web process stopped for --apply. Uses
only the portable export. Never imports login sessions or passwords, guesses
an identity by display name, or creates hospitals from unchecked free text.
"""
import argparse,asyncio,json,re,secrets,sys,time,hashlib,gzip,sqlite3
from collections import defaultdict
from pathlib import Path
from uuid import uuid4,uuid5,NAMESPACE_URL
sys.path.insert(0,'/app/backend')


def source(root,kind):
    db=sqlite3.connect((Path(root)/'history.sqlite').resolve().as_uri()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    try:
        result=[]
        for row in db.execute('SELECT * FROM records WHERE kind=?',(kind,)):
            raw=gzip.decompress(row['payload'])
            assert len(raw)==row['byte_count'] and hashlib.sha256(raw).hexdigest()==row['sha256']
            result.append(json.loads(raw))
        return result
    finally:db.close()


def plan(root):
    def mobile_hash(value):return hashlib.sha256(('tcm-phone-login:'+value).encode()).hexdigest()
    users={r['user_id']:r['data'] for r in source(root,'tcm_users')}
    links=source(root,'tcm_account_identities');edges=defaultdict(set)
    for r in links:
        if r['status']=='active' and r['legacy_user_id']!=r['principal_id']:edges[r['legacy_user_id']].add(r['principal_id'])
    def principal(value):
        seen=set()
        while value in edges:
            if value in seen or len(edges[value])!=1:raise ValueError('Ambiguous original identity chain')
            seen.add(value);value=next(iter(edges[value]))
        return value
    aliases=defaultdict(set)
    for identifier in {*users,*edges}:
        aliases[principal(identifier)].add(identifier)
    applications=defaultdict(list)
    for row in source(root,'tcm_doctor_access_requests'):applications[principal(row['user_id'])].append(row['data'])
    approvals={principal(row['user_id']) for row in source(root,'tcm_doctor_approvals')}
    bindings=defaultdict(list)
    for row in source(root,'tcm_phone_login_bindings'):
        bindings[principal(row['user_id'])].append({'hash':row['mobile_hash'],'last4':row['mobile_last4'],'proof':'legacy_verified_binding'})
    accounts=[]
    for identifier,values in aliases.items():
        user=users.get(identifier)
        if not user or user.get('status')!='active':continue
        profiles=sorted(applications[identifier],key=lambda r:(r.get('updated_at',''),r.get('id','')))
        approved=identifier in approvals or user.get('role') in ('doctor','admin')
        if not approved and not profiles:continue
        profile=next((r for r in reversed(profiles) if r.get('status')=='approved'),profiles[-1] if profiles else {})
        candidates=list(bindings[identifier])
        mobile=re.sub(r'\s+','',str(profile.get('mobile') or ''))
        if not mobile:
            match=re.search(r'联系手机[：:]\s*(1[3-9]\d{9})(?:\D|$)',str(profile.get('note') or ''))
            mobile=match.group(1) if match else ''
        if re.fullmatch(r'1[3-9]\d{9}',mobile) and (approved and profile.get('status')=='approved' or identifier=='phone:'+mobile_hash(mobile)):
            candidates.append({'hash':mobile_hash(mobile),'last4':mobile[-4:],'proof':'legacy_approved_phone_policy' if approved else 'legacy_verified_phone_applicant'})
        candidates={r['hash']:r for r in candidates}
        accounts.append({'principal':identifier,'aliases':sorted(values|{identifier}),'approved':approved,
            'profile':profile,'name':profile.get('name') or '历史专业账号 '+identifier[-8:],'phones':list(candidates.values())})
    phones=defaultdict(set)
    for account in accounts:
        for phone in account['phones']:phones[phone['hash']].add(account['principal'])
    # Fail the entire preflight. Do not choose which existing person owns a phone.
    if any(len(a['phones'])>1 for a in accounts) or any(len(v)>1 for v in phones.values()):
        raise ValueError('Original phone identity conflict requires explicit resolution')
    return accounts


def application_decision(account,pending):
    profile=account['profile']
    if not pending:return 'approved',str(profile.get('decision_note') or '')
    if account['approved']:return 'pending','原专业审核通过；待管理员核对所属机构'
    status='rejected' if profile.get('status')=='rejected' else 'pending'
    return status,str(profile.get('decision_note') or '')


async def run(args):
    from sqlalchemy import select,text
    from open_webui.internal.db import get_async_db
    from open_webui.models.auths import Auth
    from open_webui.models.users import User
    from open_webui.models.care_phone import CarePhoneIdentity,CarePhoneApplication
    from open_webui.models.care_legacy import CareLegacyIdentity
    from open_webui.models.care_platform import PlatformEvent,PlatformState
    from open_webui.models.groups import GroupMember
    from open_webui.utils.auth import get_password_hash
    accounts=plan(Path(args.source));now=int(time.time())
    counts={'source_professional_accounts':len(accounts),'new_accounts':0,'existing_accounts':0,'phone_bindings':0,'pending_hospital_confirmation':0}
    async with get_async_db() as db:
        if db.bind.dialect.name=='sqlite':await db.execute(text('BEGIN IMMEDIATE'))
        state=await db.get(PlatformState,'global',with_for_update=True);assert state
        for account in accounts:
            rows=(await db.scalars(select(CareLegacyIdentity).where(CareLegacyIdentity.namespace=='api.ican.vip',CareLegacyIdentity.source_user_id.in_(account['aliases'])))).all()
            targets={r.user_id for r in rows}
            if len(targets)>1:raise ValueError('Conflicting proven source identity mappings')
            identifier=next(iter(targets),str(uuid5(NAMESPACE_URL,'care-legacy-v1:api.ican.vip:principal:'+account['principal'])))
            user=await db.get(User,identifier)
            if user:
                counts['existing_accounts']+=1
            else:
                email='migrated+'+identifier+'@accounts.ican.vip'
                user=User(id=identifier,email=email,name=account['name'][:100],role='pending',profile_image_url='/brand/qiyuan.svg',created_at=now,updated_at=now,last_active_at=now)
                db.add(user);db.add(Auth(id=identifier,email=email,password=await get_password_hash(secrets.token_urlsafe(48)),active=True,session_stamp=str(uuid4())))
                await db.flush();counts['new_accounts']+=1
            known={r.source_user_id for r in rows}
            for alias in account['aliases']:
                if alias not in known:db.add(CareLegacyIdentity(id=str(uuid4()),namespace='api.ican.vip',source_user_id=alias,source_principal_id=account['principal'],user_id=identifier,source_status='active',created_at=now))
            prior_profile=await db.scalar(select(PlatformEvent.id).where(PlatformEvent.target_id==identifier,PlatformEvent.action=='account.source_profile').limit(1))
            if not prior_profile:
                profile=account['profile'];state.revision+=1
                db.add(PlatformEvent(id=str(uuid4()),actor_id='one-time-native-migration',action='account.source_profile',target_id=identifier,
                    revision=state.revision,details={'source_principal_id':account['principal'],
                        'original_decision':'approved' if account['approved'] else profile.get('status','pending'),
                        'organization':profile.get('organization') or '', 'department':profile.get('department') or '',
                        'decision_note':profile.get('decision_note') or '',
                        'boundary':'原专业授权与申请资料；机构归属以新平台明确分配为准'},created_at=now))
            for phone in account['phones']:
                prior=await db.get(CarePhoneIdentity,phone['hash'])
                other=await db.scalar(select(CarePhoneIdentity).where(CarePhoneIdentity.user_id==identifier))
                if (prior and prior.user_id!=identifier) or (other and other.mobile_hash!=phone['hash']):raise ValueError('Native phone identity conflict; no merge allowed')
                if not prior:
                    db.add(CarePhoneIdentity(mobile_hash=phone['hash'],user_id=identifier,mobile_last4=phone['last4'],status='active',provenance=phone['proof'],created_at=now,updated_at=now));await db.flush();counts['phone_bindings']+=1
                existing=await db.get(CarePhoneApplication,phone['hash'])
                if not existing:
                    profile=account['profile'];pending=user.role=='pending'
                    decision,decision_note=application_decision(account,pending)
                    counts['pending_hospital_confirmation']+=int(pending and account['approved'])
                    department=profile.get('department') or ''
                    if not department:
                        match=re.search(r'科室/岗位[：:]\s*([^；;\n]+)',str(profile.get('note') or ''));department=match.group(1).strip() if match else ''
                    db.add(CarePhoneApplication(mobile_hash=phone['hash'],user_id=identifier,name=user.name,organization=profile.get('organization') or '',department=department,status=decision,
                        decision_note=decision_note,revision=1,created_at=now,updated_at=now))
        await db.flush()
        if args.apply:
            state.revision+=1
            db.add(PlatformEvent(id=str(uuid4()),actor_id='one-time-native-migration',action='account.native_migration',target_id='source:api.ican.vip',revision=state.revision,details=counts,created_at=now))
            await db.commit()
        else:await db.rollback()
    print(json.dumps({'mode':'apply' if args.apply else 'preflight',**counts,'source_writes':0,'old_sessions_imported':0,'sms_sent':0}))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--source',required=True);parser.add_argument('--apply',action='store_true')
    asyncio.run(run(parser.parse_args()))
