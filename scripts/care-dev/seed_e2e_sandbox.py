#!/usr/bin/env python3
"""Pre-seed an isolated synthetic SQLite sandbox for full-stack browser & mobile E2E testing.

Uses 100% fictional data and refuses production build hashes or non-isolated directories.
"""
import argparse
import asyncio
import gzip
import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'backend'))


def verify_sandbox_safety(data_dir: Path, overwrite: bool = False) -> None:
    build_hash = os.environ.get('APP_BUILD_HASH', '')
    assert build_hash.startswith(('care-decouple-qa-', 'care-iteration-qa-')), (
        'Refusing to seed without an isolated QA APP_BUILD_HASH (care-iteration-qa-*)'
    )
    assert os.environ.get('CARE_PHONE_AUTH_PROVIDER') == 'mock', (
        'Sandbox seeder requires CARE_PHONE_AUTH_PROVIDER=mock'
    )
    assert os.environ.get('CARE_PHONE_AUTH_TEST_ONLY') == '1', (
        'Sandbox seeder requires CARE_PHONE_AUTH_TEST_ONLY=1'
    )
    db_file = data_dir / 'webui.db'
    if db_file.exists() and not overwrite:
        raise AssertionError(f'Refusing to overwrite existing database without --overwrite: {db_file}')


def build_retained_stores(data_dir: Path) -> None:
    retained_dir = data_dir / 'retained_history'
    blobs_dir = retained_dir / 'blobs'
    blobs_dir.mkdir(parents=True, mode=0o700, exist_ok=True)

    # 1. Retained history SQLite (for Super-Admin -> 受限历史存档)
    hist_path = retained_dir / 'history.sqlite'
    if hist_path.exists():
        hist_path.unlink()
    hdb = sqlite3.connect(hist_path)
    hdb.executescript("""
        CREATE TABLE records(
            kind TEXT, id TEXT, name TEXT, owner_id TEXT, parent_id TEXT,
            updated_at TEXT, sha256 TEXT, byte_count INTEGER, payload BLOB,
            PRIMARY KEY(kind, id)
        );
        CREATE TABLE assets(
            id TEXT PRIMARY KEY,
            case_id TEXT,
            filename TEXT,
            available INTEGER,
            sha256 TEXT
        );
        CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);
    """)

    for idx, (rec_id, rec_name, summary) in enumerate([
        ('synth-ret-001', '合成早期归档记录·甲（归属待核）', '纯虚构历史存档，用于验证未归属机构记录仅超级管理员只读可见。'),
        ('synth-ret-002', '合成早期归档记录·乙（归属待核）', '纯虚构历史存档第二条，包含原时间戳与摘要校验。'),
    ], start=1):
        updated_at = f'2026-10-1{idx}T08:30:00Z'
        case_data = {
            'id': rec_id,
            'revision': 1,
            'created_at': f'2026-10-0{idx}T08:00:00Z',
            'updated_at': updated_at,
            'patient_text': f'【纯虚构原主诉】{summary}',
            'profile_data': {
                'patient_identity': {'name': rec_name},
                'digital_twin': {
                    'encounter_id': f'synth-ret-enc-{idx}',
                    'encounter_number': 1,
                    'encounter_type': 'initial',
                    'intake': {
                        'profile': {'name': rec_name, 'sex': 'female' if idx == 2 else 'male'},
                        'chief_complaints': [{'symptom': summary}],
                    },
                    'workflow': {
                        'reasoning_models': [{
                            'model_id': f'ret-diag-{idx}',
                            'version': 1,
                            'created_at': updated_at,
                            'content': {
                                'format': 'narrative',
                                'summary': f'【纯虚构受限存档原诊断草稿 #{idx}】仅作超级管理员归属核对前只读展示，不进入模型上下文。',
                            },
                        }],
                        'care_plans': [{
                            'plan_id': f'ret-plan-{idx}',
                            'version': 1,
                            'mode': 'wellness',
                            'created_at': updated_at,
                            'content': {
                                'format': 'narrative',
                                'summary': f'【纯虚构受限存档原康养记录 #{idx}】保留原始生成状态与时间戳。',
                            },
                        }],
                    },
                },
            },
            'events': [],
            'reports': [],
        }
        envelope = {
            'id': rec_id,
            'kind': 'tcm_cases',
            'synthetic_only': True,
            'recorded_at': updated_at,
            'data': case_data,
        }
        raw = json.dumps(envelope, ensure_ascii=False, sort_keys=True).encode('utf-8')
        hdb.execute(
            'INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?)',
            (
                'tcm_cases', rec_id, rec_name, 'legacy-unmapped-owner', '',
                updated_at, hashlib.sha256(raw).hexdigest(), len(raw),
                gzip.compress(raw, mtime=0),
            ),
        )

    blob_bytes = '纯虚构受限历史存档原件样本（仅供超级管理员只读校验下载）。\n'.encode('utf-8')
    blob_sha = hashlib.sha256(blob_bytes).hexdigest()
    blob_file = blobs_dir / blob_sha
    blob_file.write_bytes(blob_bytes)
    blob_file.chmod(0o600)

    hdb.execute(
        'INSERT INTO assets VALUES(?,?,?,?,?)',
        ('synth-asset-1', 'synth-ret-001', 'synthetic-intake-note.txt', 1, blob_sha),
    )
    hdb.execute(
        'INSERT INTO assets VALUES(?,?,?,?,?)',
        ('synth-asset-missing-2', 'synth-ret-002', 'missing-legacy-scan.pdf', 0, ''),
    )
    hdb.execute('INSERT INTO metadata VALUES(?,?)', ('synthetic_only', 'true'))
    hdb.execute('INSERT INTO metadata VALUES(?,?)', ('captured_at', '2026-12-10T00:00:00Z'))
    hdb.execute('INSERT INTO metadata VALUES(?,?)', ('snapshot_date', '2026-12-10'))
    hdb.commit()
    hdb.close()

    # 2. Published professional knowledge SQLite (for /care/knowledge & search_source_knowledge tool)
    know_path = retained_dir / 'knowledge.sqlite'
    if know_path.exists():
        know_path.unlink()
    kdb = sqlite3.connect(know_path)
    kdb.executescript("""
        CREATE TABLE knowledge(
            id TEXT PRIMARY KEY, title TEXT, summary TEXT, version_id TEXT,
            policy_id TEXT, updated_at TEXT, sha256 TEXT, payload BLOB
        );
        CREATE INDEX knowledge_title ON knowledge(title);
    """)
    knowledge_entries = [
        (
            'synth-know-sleep-01',
            '【纯虚构测试知识】不寐（失眠）中医辨证与非药物调护参考',
            '供专业医护参考的心脾两虚、肝郁化火辨证观察要点及睡前足浴、作息节律指导；不替代当面四诊。',
            'v2026.11-synth-1',
            '2026-11-20T10:00:00Z',
            [
                {'name': '辨证要点', 'type': 'markdown', 'content': '重点区分入睡困难与夜醒早醒，舌脉未采集时保持未知，不可推定阴性。', 'position': 0},
                {'name': '康养外治参考', 'type': 'markdown', 'content': '温水足浴需核对糖尿病周围神经病变及皮肤破损禁忌，水温38-40℃为宜。', 'position': 1},
            ],
        ),
        (
            'synth-know-diet-02',
            '【纯虚构测试知识】脾胃虚弱饮食康养与复评边界参考',
            '针对食欲减退、大便稀溏客户的温食调护与红旗症状（发热、便血、持续腹痛）排查提示。',
            'v2026.11-synth-2',
            '2026-11-22T14:00:00Z',
            [
                {'name': '调护原则', 'type': 'markdown', 'content': '少食多餐、温热熟软；若合并急性腹痛或发热需优先线下急诊/专科核查。', 'position': 0},
            ],
        ),
    ]
    for kid, title, summary, ver_id, updated_at, blocks in knowledge_entries:
        content = {
            'id': kid,
            'title': title,
            'summary': summary,
            'version_id': ver_id,
            'source_fingerprint': hashlib.sha256(kid.encode()).hexdigest(),
            'policy': 'professional_published',
            'source_updated_at': updated_at,
            'blocks': blocks,
            'boundary': '纯虚构测试知识资料，保留版本与适用范围；不是当前客户事实或已采用方案。',
        }
        raw = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        sha = hashlib.sha256(raw).hexdigest()
        kdb.execute(
            'INSERT INTO knowledge VALUES(?,?,?,?,?,?,?,?)',
            (kid, title, summary, ver_id, 'policy-pro', updated_at, sha, gzip.compress(raw, mtime=0)),
        )
    kdb.commit()
    kdb.close()


async def seed_async(data_dir: Path) -> dict:
    import open_webui.config  # triggers run_migrations() to head
    from open_webui.internal.db import get_async_db
    from open_webui.models.access_grants import AccessGrant
    from open_webui.models.auths import Auth
    from open_webui.models.care_expert import CareExpertRequest, CareExpertTarget, CareExpertVersion
    from open_webui.models.care_legacy import CareLegacyArchive
    from open_webui.models.care_phone import CarePhoneIdentity
    from open_webui.models.care_platform import PlatformAccess, PlatformEvent, PlatformState
    from open_webui.models.care_queue import CareChatLane
    from open_webui.models.care_workspace import (
        HospitalKnowledge,
        HospitalKnowledgeVersion,
        HospitalWorkspace,
    )
    from open_webui.models.chats import Chat
    from open_webui.models.customer_care import CareDocument, CareState
    from open_webui.models.folders import Folder
    from open_webui.models.groups import Group, GroupMember
    from open_webui.models.hospital import Resident
    from open_webui.models.models import Model
    from open_webui.models.users import User
    from open_webui.utils.auth import get_password_hash
    from open_webui.utils.care_phone_auth import mobile_hash

    now = int(time.time())
    pw_hash = await get_password_hash('SyntheticOnly-NotUsed-2026!')

    accounts_spec = [
        ('admin', '陈平台管理员', 'admin', '13900000001', 'admin@synthetic-care.example.invalid'),
        ('doctor', '李主治医师', 'user', '13900000002', 'doctor@synthetic-care.example.invalid'),
        ('nurse', '王责任护士', 'user', '13900000003', 'nurse@synthetic-care.example.invalid'),
        ('expert', '李特聘专家', 'user', '13900000004', 'expert@synthetic-care.example.invalid'),
    ]

    ids = {}
    async with get_async_db() as db:
        state = await db.get(PlatformState, 'global')
        if not state:
            state = PlatformState(id='global', revision=2)
            db.add(state)
        else:
            state.revision = max(state.revision, 2)

        for key, display_name, role, mobile, email in accounts_spec:
            uid = str(uuid5(NAMESPACE_URL, f'synthetic-care-user:{key}'))
            ids[key] = uid
            db.add(User(
                id=uid, email=email, name=display_name, role=role,
                profile_image_url=f'/api/v1/users/{uid}/profile/image',
                last_active_at=now, updated_at=now, created_at=now,
                settings={'ui': {}}, info={'synthetic_only': True},
            ))
            db.add(Auth(id=uid, email=email, password=pw_hash, active=True))
            db.add(CarePhoneIdentity(
                mobile_hash=mobile_hash(mobile), user_id=uid, mobile_last4=mobile[-4:],
                status='active', provenance='synthetic_cloud_e2e_seed',
                created_at=now, updated_at=now,
            ))

        db.add(PlatformAccess(user_id=ids['admin'], is_admin=True, disabled=False))

        model_id = 'eval-context-model'
        db.add(Model(
            id=model_id, user_id=ids['admin'], base_model_id=None,
            name='合成中医辅助验证模型', params={}, meta={'description': '纯虚构确定性流式测试模型'},
            is_active=True, updated_at=now, created_at=now,
        ))
        db.add(AccessGrant(
            id=str(uuid4()), resource_type='model', resource_id=model_id,
            principal_type='user', principal_id='*', permission='read', created_at=now,
        ))

        hosp_a = str(uuid5(NAMESPACE_URL, 'synthetic-care-hospital:A'))
        hosp_b = str(uuid5(NAMESPACE_URL, 'synthetic-care-hospital:B'))
        for hid, hname, members, maintainers in [
            (hosp_a, '岐元示范社区卫生服务中心', ('admin', 'doctor', 'nurse', 'expert'), [ids['admin'], ids['doctor']]),
            (hosp_b, '岐元第二康养门诊部', ('admin', 'expert'), [ids['admin']]),
        ]:
            db.add(Group(
                id=hid, user_id=ids['admin'], name=hname, description='纯虚构云端端到端测试机构',
                data={}, meta={}, permissions=None, created_at=now, updated_at=now,
            ))
            await db.flush()
            db.add(HospitalWorkspace(
                id=hid, name=hname, owner_id=ids['admin'], model_id=model_id,
                active=True, maintainer_ids=maintainers, knowledge_revision=1, created_at=now,
            ))
            db.add(AccessGrant(
                id=str(uuid4()), resource_type='model', resource_id=model_id,
                principal_type='group', principal_id=hid, permission='read', created_at=now,
            ))
            for role_key in members:
                db.add(GroupMember(
                    id=str(uuid4()), group_id=hid, user_id=ids[role_key],
                    created_at=now, updated_at=now,
                ))

        hk_id = str(uuid5(NAMESPACE_URL, 'synthetic-care-hk:1'))
        hk_doc = {
            'title': '【纯虚构院内规范】失眠与慢病随访记录要求',
            'body': '院内共享约定：未现场采集舌脉时一律标注“未采集”，不默认填“舌淡红苔薄白”；随访反馈须注明执行天数与客户原话。',
            'kind': 'instruction',
            'conditions': '适用于本中心所有门诊及居家康养随访档案',
            'sources': [],
        }
        db.add(HospitalKnowledge(
            id=hk_id, hospital_id=hosp_a, title=hk_doc['title'], body=hk_doc['body'],
            kind='instruction', status='active', revision=1, sources=[],
            conditions=hk_doc['conditions'], author_id=ids['doctor'], author_name='李主治医师',
            confirmed_by=ids['doctor'], created_at=now, updated_at=now,
        ))
        db.add(HospitalKnowledgeVersion(
            id=str(uuid4()), hospital_id=hosp_a, knowledge_id=hk_id,
            revision=1, document=hk_doc, actor_id=ids['doctor'], created_at=now,
        ))

        expert_target_id = str(uuid5(NAMESPACE_URL, 'synthetic-care-expert-target:A'))
        db.add(CareExpertTarget(
            id=expert_target_id, hospital_id=hosp_a, user_id=ids['expert'],
            name='李特聘专家', aliases=['李老师（纯虚构测试）'], active=True,
        ))

        async def create_archive(hid: str, rkey: str, rname: str, rnum: str, summary_text: str = ''):
            rid = str(uuid5(NAMESPACE_URL, f'synthetic-care-resident:{rkey}'))
            fid = str(uuid5(NAMESPACE_URL, f'synthetic-care-folder:{rkey}'))
            cid = str(uuid5(NAMESPACE_URL, f'synthetic-care-chat:{rkey}'))
            title = f'{rname} · {rnum}'
            db.add(Folder(
                id=fid, user_id=ids['admin'], name=title, data={'share_mode': 'continue'},
                meta={}, is_expanded=False, created_at=now, updated_at=now,
            ))
            db.add(Chat(
                id=cid, user_id=ids['admin'], title=title, folder_id=fid,
                chat={
                    'id': cid, 'title': title, 'models': [model_id],
                    'params': {}, 'files': [], 'timestamp': now * 1000,
                    'history': {'messages': {}, 'currentId': None}, 'messages': [],
                },
                meta={}, variables={}, created_at=now, updated_at=now,
            ))
            await db.flush()
            db.add(Resident(
                id=rid, group_id=hid, number=rnum, name=rname,
                folder_id=fid, chat_id=cid, summary=summary_text,
                revision=1, updated_at=now, updated_by=ids['doctor'],
            ))
            db.add(CareChatLane(resident_id=rid, active_request_id=None, fence=0, heartbeat=0))
            for perm in ('read', 'write'):
                db.add(AccessGrant(
                    id=str(uuid4()), resource_type='folder', resource_id=fid,
                    principal_type='group', principal_id=hid, permission=perm, created_at=now,
                ))
            await db.flush()
            return rid, cid

        rid1, _ = await create_archive(
            hosp_a, 'legacy-zhang', '虚构迁入客户·张先生', 'QY-LEGACY-001',
            '【纯虚构已核实摘要】46岁男性，既往因睡眠欠佳在旧系统留有11月迁入记录；本次继续共享档案管理。',
        )
        intake1 = {
            'profile.sex': {'value': 'male', 'state': 'reported', 'recorded_at': '2026-11-16'},
            'profile.birth_date': {'value': '1980-05-12', 'state': 'reported', 'recorded_at': '2026-11-16'},
            'profile.calendar_type': {'value': 'solar', 'state': 'reported', 'recorded_at': '2026-11-16'},
            'profile.current_residence': {'value': '浙江省/杭州市/西湖区', 'state': 'reported', 'recorded_at': '2026-11-16'},
            'chief_complaint.1': {'value': '近三周入睡困难、夜醒两次，希望调理作息与睡眠（纯虚构测试资料）。', 'state': 'reported', 'recorded_at': '2026-12-09'},
            'risk_screening': {'value': '以上情况均无', 'state': 'reported', 'selected_options': [], 'recorded_at': '2026-12-09'},
        }
        db.add(CareState(resident_id=rid1, intake=intake1, revision=2, active_plan_id=None))
        prog_id = str(uuid5(NAMESPACE_URL, 'customer-care-intake-progress:' + rid1))
        db.add(CareDocument(
            id=prog_id, resident_id=rid1, kind='intake_progress',
            input_digest='intake-progress', source={'completed': True, 'group_id': 'clinical'},
            status='ready', body='', author_id=ids['doctor'], author_name='李主治医师',
            created_at=now, updated_at=now,
        ))

        legacy_sections = {
            'current': {
                'encounter_id': 'synth-enc-20261123',
                'encounter_number': 2,
                'encounter_type': 'followup',
                'workflow': {
                    'reasoning_models': [{
                        'model_id': 'legacy-diag-v1',
                        'version': 1,
                        'created_at': '2026-11-23T09:10:00Z',
                        'content': {
                            'format': 'narrative',
                            'summary': 'SYNTH_LEGACY_DIAGNOSIS 【纯虚构迁入原诊断稿】旧系统记录心脾两虚倾向，当时未采集脉诊，仅供只读历史追溯。',
                        },
                    }],
                    'care_plans': [
                        {
                            'plan_id': 'legacy-well-v1',
                            'version': 1,
                            'mode': 'wellness',
                            'created_at': '2026-11-23T09:15:00Z',
                            'content': {
                                'format': 'narrative',
                                'summary': 'SYNTH_LEGACY_WELLNESS 【纯虚构迁入原康养建议】建议晚间减少茶饮咖啡、规律就寝时间。',
                            },
                        },
                        {
                            'plan_id': 'legacy-treat-v1',
                            'version': 1,
                            'mode': 'treatment_assist',
                            'created_at': '2026-11-23T09:18:00Z',
                            'content': {
                                'format': 'narrative',
                                'summary': 'SYNTH_LEGACY_TREATMENT 【纯虚构迁入原治疗辅助】旧草稿曾讨论酸枣仁汤加减方向，未标记实际服用。',
                            },
                        },
                    ],
                },
            },
        }
        legacy_digest = hashlib.sha256(json.dumps(legacy_sections, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        db.add(CareLegacyArchive(
            id='synth-legacy-arch-001', namespace='synthetic-e2e', source_case_id='case-001',
            hospital_id=hosp_a, resident_id=rid1, source_revision=1, source_digest=legacy_digest,
            sections=legacy_sections, imported_at=now - 86400, source_updated_at='2026-11-23T09:20:00Z',
        ))

        exp_req_id = str(uuid5(NAMESPACE_URL, 'synthetic-care-expert-req:1'))
        exp_body = (
            '### 【纯虚构专家回传意见 · 第1版】\n'
            '- 同意先按作息与咖啡因时间调整观察，**舌脉未齐前暂不定具体汤剂克数**。\n'
            '- 建议责任护士下次跟进核实家属提及的夜间打鼾是否伴憋醒。'
        )
        exp_body_digest = hashlib.sha256(exp_body.encode('utf-8')).hexdigest()
        snap_obj = {'synthetic_only': True, 'resident_id': rid1}
        snap_digest = hashlib.sha256(json.dumps(snap_obj, sort_keys=True).encode('utf-8')).hexdigest()
        db.add(CareExpertRequest(
            id=exp_req_id, hospital_id=hosp_a, resident_id=rid1, target_id=expert_target_id,
            reviewer_id=ids['expert'], requester_id=ids['doctor'], requester_name='李主治医师',
            question='请复核迁入睡眠档案的当前非药物康养方向及待补齐的四诊重点（纯虚构测试）。',
            snapshot=snap_obj, snapshot_digest=snap_digest, status='delivered',
            revision=2, delivered_version=1, created_at=now - 3600, updated_at=now - 1800,
        ))
        await db.flush()
        db.add(CareExpertVersion(
            id=str(uuid4()), request_id=exp_req_id, version=1, body=exp_body,
            body_digest=exp_body_digest, author_id=ids['expert'],
            created_at=now - 2400, confirmed_at=now - 1800, delivered_at=now - 1800,
            delivery_request_id='synth-delivery-1', comparison='pending', clinical_use='unreviewed',
            clinical_note='',
        ))

        rid2, _ = await create_archive(hosp_a, 'new-lin', '虚构初诊客户·林女士', 'QY-NEW-002')
        db.add(CareState(resident_id=rid2, intake={}, revision=1, active_plan_id=None))

        rid3, _ = await create_archive(hosp_b, 'hospb-zhou', '虚构二院客户·周先生', 'QY-H2-001')
        db.add(CareState(resident_id=rid3, intake={}, revision=1, active_plan_id=None))

        db.add(PlatformEvent(
            id=str(uuid4()), actor_id=ids['admin'], action='sandbox.seed', target_id=hosp_a,
            revision=state.revision, details={'synthetic_only': True}, created_at=now,
        ))
        await db.commit()

    manifest = {
        'synthetic_only': True,
        'sms_test_code': os.environ.get('CARE_PHONE_AUTH_TEST_CODE', '246810'),
        'accounts': {
            'admin': {'name': '陈平台管理员', 'mobile': '13900000001'},
            'doctor': {'name': '李主治医师', 'mobile': '13900000002'},
            'nurse': {'name': '王责任护士', 'mobile': '13900000003'},
            'expert': {'name': '李特聘专家', 'mobile': '13900000004'},
            'unregistered_applicant': {'mobile': '13900000009'},
        },
        'hospitals': {'A': hosp_a, 'B': hosp_b},
        'residents': {'legacy_zhang': rid1, 'new_lin': rid2, 'hospb_zhou': rid3},
    }
    (data_dir / 'sandbox-manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--overwrite', action='store_true', help='Recreate existing synthetic webui.db')
    args = parser.parse_args()

    data_dir = Path(os.environ['DATA_DIR']).resolve()
    data_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    verify_sandbox_safety(data_dir, overwrite=args.overwrite)
    if args.overwrite:
        for suffix in ('', '-wal', '-shm'):
            target = data_dir / f'webui.db{suffix}'
            if target.exists():
                target.unlink()
    build_retained_stores(data_dir)
    manifest = asyncio.run(seed_async(data_dir))
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == '__main__':
    main()
