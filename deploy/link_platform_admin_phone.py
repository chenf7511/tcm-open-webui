"""Link an explicitly selected original phone identity to the existing care admin.

Default is read-only preflight. Run with the source application's Python/psycopg.
The selection file is private and must never be committed. Source data is read
only; no SMS is sent. Refuse conflicting identities rather than merge accounts.
"""
import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path('/root/customer-care-preview')
NAMESPACE = 'api.ican.vip'


def resolve_source(selection_file):
    from dotenv import dotenv_values
    import psycopg
    selection_file = Path(selection_file).resolve()
    assert selection_file.is_file() and selection_file.stat().st_mode & 0o077 == 0, 'Private selection file required'
    mobile = json.loads(selection_file.read_text())['mobile']
    assert re.fullmatch(r'1[3-9]\d{9}', mobile), 'Invalid mobile selection'
    pid = subprocess.check_output(['systemctl', 'show', 'tcm-agent.service', '-p', 'MainPID', '--value'], text=True).strip()
    assert pid and pid != '0'
    env = dict(item.decode().split('=', 1) for item in Path('/proc/' + pid + '/environ').read_bytes().split(b'\0') if b'=' in item)
    env = {**dotenv_values('/root/projects/tcm-agent/.env'), **env}
    digest = hashlib.sha256(('tcm-phone-login:' + mobile).encode()).hexdigest()
    with psycopg.connect(env['DATABASE_URL'], autocommit=True, connect_timeout=8,
                         options='-c default_transaction_read_only=on -c statement_timeout=10000') as db:
        db.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
        row = db.execute("SELECT u.user_id FROM tcm_phone_login_bindings b JOIN tcm_users u ON u.user_id=b.user_id WHERE b.mobile_hash=%s AND u.status='active'", (digest,)).fetchone()
        assert row, 'No active, SMS-verified original binding for selection'
        principals = {r[0] for r in db.execute("SELECT DISTINCT principal_id FROM tcm_account_identities WHERE legacy_user_id=%s AND status='active'", (row[0],))}
        assert len(principals) <= 1, 'Ambiguous original principal'
        principal = next(iter(principals), row[0])
        user = db.execute('SELECT data FROM tcm_users WHERE user_id=%s', (principal,)).fetchone()[0]
        assert user['status'] == 'active'
        approved = bool(db.execute('SELECT 1 FROM tcm_doctor_approvals WHERE user_id=%s', (principal,)).fetchone())
        configured_admin = principal.startswith('wechat:') and principal[7:] in {v.strip() for v in env.get('WECHAT_ADMIN_OPENIDS', '').split(',') if v.strip()}
        configured_doctor = principal in {'wechat:' + v.strip() for v in env.get('WECHAT_DOCTOR_OPENIDS', '').split(',') if v.strip()}
        assert user['role'] == 'admin' or approved or configured_admin or configured_doctor, 'Original professional login not eligible'
        # The existing source adapter accepts verified doctor/admin responses.
        assert user['role'] in ('doctor', 'admin') or approved, 'Original role requires separate source review'
        aliases = sorted({principal, row[0], *(r[0] for r in db.execute("SELECT legacy_user_id FROM tcm_account_identities WHERE principal_id=%s AND status='active'", (principal,)))})
        db.execute('ROLLBACK')
    return {'principal': principal, 'aliases': aliases, 'mobile_last4': mobile[-4:], 'source_pid': pid}


def link(db, proof, target, apply):
    row = db.execute('SELECT u.role,p.is_admin,p.disabled FROM user u JOIN care_platform_access p ON p.user_id=u.id WHERE u.id=?', (target,)).fetchone()
    assert row == ('admin', 1, 0), 'Existing dedicated platform administrator required'
    placeholders = ','.join('?' for _ in proof['aliases'])
    rows = db.execute('SELECT source_user_id,source_principal_id,user_id,source_status FROM care_legacy_identity WHERE namespace=? AND source_user_id IN (' + placeholders + ')', (NAMESPACE, *proof['aliases'])).fetchall()
    assert all(row[1:] == (proof['principal'], target, 'active') for row in rows), 'Conflicting identity mapping; no account merge performed'
    linked = {row[0] for row in rows}
    missing = [alias for alias in proof['aliases'] if alias not in linked]
    if apply and missing:
        revision = db.execute("SELECT revision FROM care_platform_state WHERE id='global'").fetchone()[0]
        before = {'action': 'link_original_phone', 'target_id': target, 'existing_identity_rows': rows,
                  'added_source_ids': missing, 'prior_revision': revision, 'mobile_last4': proof['mobile_last4']}
        backup = ROOT / 'backups' / ('phone-admin-link-' + str(time.time_ns()) + '.json')
        with backup.open('x', encoding='utf-8') as stream:
            backup.chmod(0o600)
            json.dump(before, stream)
        now = int(time.time())
        for alias in missing:
            db.execute('INSERT INTO care_legacy_identity(id,namespace,source_user_id,source_principal_id,user_id,source_status,created_at) VALUES(?,?,?,?,?,?,?)', (str(uuid4()), NAMESPACE, alias, proof['principal'], target, 'active', now))
        revision += 1
        db.execute("UPDATE care_platform_state SET revision=? WHERE id='global'", (revision,))
        db.execute('INSERT INTO care_platform_event(id,actor_id,action,target_id,revision,details,created_at) VALUES(?,?,?,?,?,?,?)', (str(uuid4()), target, 'account.link_legacy_phone', target, revision, json.dumps({'namespace': NAMESPACE, 'source_principal_id': proof['principal'], 'mobile_last4': proof['mobile_last4'], 'explicit_operator_selection': True, 'new_identity_links': len(missing)}), now))
    return len(missing)


def main():
    import fcntl
    parser = argparse.ArgumentParser()
    parser.add_argument('--selection-file', required=True)
    parser.add_argument('--expected-release', required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    proof = resolve_source(args.selection_file)
    with open('/run/lock/customer-care-preview-release.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert json.loads((ROOT / 'release.json').read_text())['commit'] == args.expected_release, 'Release changed'
        target = json.loads((ROOT / 'platform-admin.json').read_text())['id']
        with sqlite3.connect(ROOT / 'data/webui.db', timeout=15) as db:
            if args.apply: db.execute('BEGIN IMMEDIATE')
            before = db.execute('SELECT count(*) FROM hospital_resident').fetchone()[0]
            missing = link(db, proof, target, args.apply)
            assert db.execute('SELECT count(*) FROM hospital_resident').fetchone()[0] == before
            assert db.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
        assert proof['source_pid'] == subprocess.check_output(['systemctl', 'show', 'tcm-agent.service', '-p', 'MainPID', '--value'], text=True).strip()
        print(json.dumps({'mode': 'applied' if args.apply else 'preflight', 'original_verified_binding': True,
                          'new_identity_links': missing, 'existing_admin_preserved': True,
                          'archives_preserved': True, 'sms_sent': False, 'source_writes': 0}))


if __name__ == '__main__':
    main()
