"""Single-instance care-only rollout. Artifacts are verified; previous runtime retained.

Run on the server with Python3.11. Does not restore an old clinical DB on rollback.
Copy care_frontend_unpack.py alongside this script. The verified frontend upload
cache is removed after extraction; immutable runtimes and DB backups are retained.
"""
import base64
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from urllib.request import Request, urlopen

ROOT = Path('/root/customer-care-preview')
# All original columns stay byte/logically comparable across this reviewed
# migration. An approved new actor column may contain only NULL at rollout.
NULL_ADDITIONS = {'customer_care_document': ('adopted_by_user_id',)}
import care_release_runtime as cloud
run = cloud.run
unpack_spec = importlib.util.spec_from_file_location('care_frontend_unpack', Path(__file__).with_name('care_frontend_unpack.py'))
unpack = importlib.util.module_from_spec(unpack_spec)
unpack_spec.loader.exec_module(unpack)
front, backend, front_sha, backend_sha = sys.argv[1:5]
expected_front = sys.argv[5] if len(sys.argv) > 5 else '214d6ec84ed3a59058238eabd96ffc87a2fea14f'
expected_backend = sys.argv[6] if len(sys.argv) > 6 else None
pilot_path = Path(sys.argv[7]) if len(sys.argv) > 7 else None
runtime_image = sys.argv[8] if len(sys.argv) > 8 else None
requested_prompt = sys.argv[9] if len(sys.argv) > 9 else None
assert runtime_image and re.fullmatch('sha256:[0-9a-f]{64}',runtime_image),'Verified standalone runtime image required'
native_phone=cloud.environment(ROOT/'native-phone.env')
from care_tokenizer_cache import ensure_cache
ensure_cache(ROOT/'data/cache/tiktoken')
assert native_phone.get('CARE_PHONE_AUTH_ENABLED')=='1' and native_phone.get('CARE_PHONE_AUTH_PROVIDER')=='aliyun'
assert not any('TEST' in key or 'LEGACY' in key for key in native_phone),'Production cannot use QA or legacy authentication'
pilot = {}
if pilot_path is not None:
    from care_context_pilot import load_pilot
    with sqlite3.connect(ROOT / 'data/webui.db') as database:
        pilot = load_pilot(pilot_path, database)
assert all(re.fullmatch('[0-9a-f]{40}', value) for value in (front, backend))
assert all(re.fullmatch('[0-9a-f]{64}', value) for value in (front_sha, backend_sha))
archives = [(ROOT / ('care-frontend-' + front[:7] + '.tar.gz'), front_sha),
            (ROOT / ('care-backend-' + backend[:7] + '.tar'), backend_sha)]
for archive, expected in archives:
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == expected, 'Artifact checksum mismatch'

with open('/run/lock/customer-care-preview-release.lock', 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    import tarfile
    with tarfile.open(archives[0][0]) as package:
        extract_bytes=sum(member.size for member in package if member.isfile())
    required_space=extract_bytes+archives[1][0].stat().st_size+(ROOT/'data/webui.db').stat().st_size+512*1024**2
    assert shutil.disk_usage(ROOT).free>max(1024**3,required_space),'Insufficient space for rollout and live-care reserve'
    manifest_path = ROOT / 'release.json'
    previous = json.loads(manifest_path.read_text())
    assert previous['commit'] == expected_front, 'Unexpected deployed frontend revision'
    assert expected_backend is None or previous['backend_commit'] == expected_backend, 'Unexpected deployed backend revision'
    prompt_version = cloud.clinical_prompt_version(
        archives[1][0], cloud.environment(ROOT / 'env'), previous, requested_prompt)
    assert cloud.healthy(), 'Existing care instance is not healthy'
    info = json.loads(run('docker', 'inspect', cloud.CONTAINER))[0]
    with sqlite3.connect(ROOT/'data/webui.db') as db:
        if db.execute("SELECT name FROM sqlite_master WHERE name='care_chat_request'").fetchone():
            assert not db.execute("SELECT id FROM care_chat_request WHERE status NOT IN ('completed','failed','cancelled') LIMIT 1").fetchone(), 'Wait for durable care requests'
    release = ROOT / 'releases' / backend[:7]
    assert not release.exists(), 'Release directory already exists'
    old_frontend = Path(next(item['Source'] for item in info['Mounts'] if item['Destination'] == '/app/build'))
    assert not next(item['RW'] for item in info['Mounts'] if item['Destination']=='/app/build'), 'Only immutable frontend mounts can share files'
    unpack.verified_inventory(old_frontend)
    linked = unpack.extract_frontend(archives[0][0], release / 'frontend', old_frontend)
    cloud.extract(archives[1][0], release / 'source')
    assert json.loads((release / 'frontend/_app/version.json').read_text())['version'] == front
    assert (release / 'source/backend/open_webui/utils/care_trace.py').is_file()
    # Upload cache is reproducible; rollback uses the retained immutable runtime.
    # Free it before the SQLite backup rather than requiring both peak copies.
    archives[0][0].unlink()
    retained = unpack.carry_previous_assets(old_frontend, release / 'frontend')
    stamp = time.strftime('%Y%m%d%H%M%S', time.gmtime())
    old_name = cloud.CONTAINER + '-previous-' + stamp
    env_path = ROOT / 'env'
    original_env = env_path.read_text()
    cloud.private_file(ROOT / 'backups' / ('release-before-' + stamp + '.json'), json.dumps(previous, indent=2))
    cloud.private_file(ROOT / 'backups' / ('env-before-' + stamp), original_env)
    model_id, alias = 'deepseek-v4.1-flash-1017', '岐元·中医辅助'
    avatar = 'data:image/png;base64,' + base64.b64encode((release / 'frontend/static/favicon.png').read_bytes()).decode()
    original_model = None
    brand_updated_at = int(time.time())
    stopped = renamed = created = False
    try:
        # Do not stop an active chat or care-document generation.
        with sqlite3.connect(ROOT / 'data/webui.db') as db:
            assert db.execute("SELECT count(*) FROM customer_care_document WHERE status='generating'").fetchone()[0] == 0
            assert db.execute('SELECT count(*) FROM user').fetchone()[0] <= 50, 'Recheck branding license scope'
        credentials_path=ROOT/'platform-admin.json'
        if credentials_path.exists():
            credentials=json.loads(credentials_path.read_text())
        else:
            with sqlite3.connect(ROOT/'data/webui.db') as db:
                if db.execute("SELECT name FROM sqlite_master WHERE name='care_platform_state'").fetchone():
                    assert db.execute("SELECT revision FROM care_platform_state WHERE id='global'").fetchone()[0]==1 and not db.execute('SELECT user_id FROM care_platform_access LIMIT 1').fetchone(), 'Configured platform requires its private administrator credentials'
            raise RuntimeError('Independent platform administrator credentials required')
        login = Request('http://127.0.0.1:28184/api/v1/auths/signin',
                        data=json.dumps({'email':credentials['email'],'password':credentials['password']}).encode(),
                        headers={'Content-Type': 'application/json'})
        with urlopen(login, timeout=15) as response:
            token = json.load(response)['token']
        with urlopen(Request('http://127.0.0.1:28184/api/tasks', headers={'Authorization': 'Bearer ' + token}), timeout=15) as response:
            assert not json.load(response)['tasks'], 'Wait for active chat tasks to finish'
        stopped = True
        run('systemctl', 'stop', 'customer-care-preview.service')
        before = cloud.snapshot(ROOT / 'data/webui.db')
        with sqlite3.connect(ROOT / 'data/webui.db') as db, sqlite3.connect(ROOT / 'backups' / ('before-care-' + stamp + '.db')) as backup:
            db.backup(backup)
            assert backup.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
            backup.execute('PRAGMA user_version')
        (ROOT / 'backups' / ('before-care-' + stamp + '.db')).chmod(0o600)
        run('docker', 'rename', cloud.CONTAINER, old_name)
        renamed = True
        run('docker', 'update', '--restart', 'no', old_name)
        env = cloud.environment(env_path)
        env.update(APP_BUILD_HASH=backend, WEBUI_BUILD_HASH=backend, CARE_BRAND_NAME='岐元中医智能体',
                   CARE_TRACE_ENABLED='false', CARE_TEXT_ONLY='1', ENABLE_FORWARD_USER_INFO_HEADERS='false', CARE_TRACE_DIR='/app/backend/data/care_diagnostics',
                   CARE_TRACE_RETENTION_DAYS='30', CARE_TRACE_MAX_BYTES=str(512 * 1024 * 1024),
                   CARE_MAX_FOLLOWUP_ROUNDS='2', AUDIT_LOG_LEVEL='METADATA', AUDIT_EXCLUDED_PATHS='/folders')
        env.update(pilot)
        gateways={item['Gateway'] for item in info['NetworkSettings']['Networks'].values() if item.get('Gateway')}
        env={key:value for key,value in env.items() if not key.startswith(('CARE_LEGACY_','TCM_'))}
        env.update(native_phone)
        env.update(CARE_PUBLIC_URL='https://care.ican.vip',CARE_RUNTIME_IMAGE=runtime_image,
            CARE_CLINICAL_PROMPT_VERSION=prompt_version,
            CARE_EXPERT_PUBLIC_URL='https://api.ican.vip',
            CARE_USAGE_ENABLED='true',CARE_USAGE_ENVIRONMENT='production',CARE_USAGE_DEFAULT_CATEGORY='unclassified',
            FORWARDED_ALLOW_IPS=','.join(sorted({'127.0.0.1','::1',*gateways})))
        env.pop('CARE_USAGE_TEST_BUDGET_CNY',None)
        env.pop('CARE_LEGACY_SOURCE_API_TOKEN',None)
        cloud.private_file(env_path, ''.join(key + '=' + value + '\n' for key, value in env.items()))
        with sqlite3.connect(ROOT / 'data/webui.db') as db:
            row = db.execute('SELECT name,meta,updated_at FROM model WHERE id=?', (model_id,)).fetchone()
            assert row is not None, 'Missing existing model display row'
            original_model = {'name': row[0], 'meta': json.loads(row[1] or '{}'), 'updated_at': row[2]}
            cloud.private_file(ROOT / 'backups' / ('model-before-' + stamp + '.json'), json.dumps(original_model))
            meta = {**original_model['meta'], 'profile_image_url': avatar}
            db.execute('UPDATE model SET name=?,meta=?,updated_at=? WHERE id=?', (alias, json.dumps(meta), brand_updated_at, model_id))
        args = ['docker', 'run', '-d', '--name', cloud.CONTAINER, '--pull', 'never', '--restart', 'unless-stopped',
                '--label', 'vip.ican.care.release=' + front, '--label', 'vip.ican.care.backend=' + backend,
                '--network', info['HostConfig']['NetworkMode'], '--add-host', 'host.docker.internal:host-gateway',
                '--memory', str(info['HostConfig']['Memory']), '--memory-swap', str(info['HostConfig']['MemorySwap']), '--cpus', '0.6',
                '--env-file', str(env_path), '-p', '127.0.0.1:28184:8080', '--log-opt', 'max-size=5m', '--log-opt', 'max-file=3']
        for mount in info['Mounts']:
            assert mount['Type'] == 'bind'
            if mount['Destination']=='/run/qiyuan-care':continue
            source = (str(release / 'frontend') if mount['Destination'] == '/app/build' else
                      str(release / 'source/backend/open_webui') if mount['Destination'] == '/app/backend/open_webui' else mount['Source'])
            args.extend(['--mount', 'type=bind,src=' + source + ',dst=' + mount['Destination'] + (',readonly' if not mount['RW'] else '')])
            assert not source.startswith(('/root/projects/tcm-agent','/root/hospital-workspace-qa-')),'Retired source/evaluation mount refused'
        assert cloud.snapshot(ROOT / 'data/webui.db',reference=before,allowed_null_additions=NULL_ADDITIONS) == before, 'Business data changed during stopped interval'
        history=ROOT/'data/retained_history'
        assert (history/'history.sqlite').is_file() and (history/'knowledge.sqlite').is_file(),'Install and verify independent retained sources first'
        migration=release/'source/scripts/care-migration'
        assert (migration/'import_native_accounts.py').is_file()
        for mode in ('preflight','apply','repeat'):
            command=['docker','run','--rm','--pull=never','--network=none','--memory=500m','--memory-swap=700m','--cpus=.5',
                '--label','vip.ican.care.identity-migration='+backend,'--env-file',str(env_path),'-e','PYTHONPATH=/app/backend',
                '-e','ENABLE_DB_MIGRATIONS=true',
                '--mount','type=bind,src='+str(release/'source/backend/open_webui')+',dst=/app/backend/open_webui,readonly',
                '--mount','type=bind,src='+str(ROOT/'data')+',dst=/app/backend/data',
                '--mount','type=bind,src='+str(migration)+',dst=/migration,readonly','--entrypoint','python',runtime_image,
                '/migration/import_native_accounts.py','--source','/app/backend/data/retained_history']
            if mode!='preflight':command.append('--apply')
            result=subprocess.run(command,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=180)
            cloud.private_file(ROOT/'migration'/('native-'+stamp+'-'+mode+'.log'),result.stdout)
            assert result.returncode==0,'Native account migration failed; inspect private migration log'
            assert cloud.snapshot(ROOT/'data/webui.db',reference=before,allowed_null_additions=NULL_ADDITIONS)==before,'Account migration changed clinical rows'
        # Migrations have run in the offline containers above. Capture the last
        # preservation proof before opening the runtime to legitimate writes;
        # adoption after startup must not be mistaken for migration backfill.
        after = cloud.snapshot(ROOT / 'data/webui.db',reference=before,allowed_null_additions=NULL_ADDITIONS)
        assert after == before, 'Migration changed protected business values'
        run(*args, runtime_image)
        created = True
        for _ in range(120):
            if cloud.healthy(front): break
            time.sleep(2)
        else: raise RuntimeError('Updated care service did not become healthy')
        run('systemctl', 'start', 'customer-care-preview.service')
        current = {**previous, 'commit': front, 'backend_commit': backend, 'image':runtime_image,
                   'authentication':'native_sms_and_platform_approval','legacy_auth_mount':False,
                   'frontend_sha256': front_sha, 'backend_sha256': backend_sha,
                   'artifacts': {path.name: checksum for path, checksum in archives},
                   'frontend_release': str(release / 'frontend'), 'backend_release': str(release / 'source'),
                   'previous_container': old_name, 'activated_at_utc': stamp,
                   'retained_previous_immutable_assets': retained,
                   'shared_identical_frontend_files':linked,
                   'snapshot_before_update': before, 'snapshot_after_update': after,
                   'snapshot_preserved_at_activation': before == after,
                   'snapshot_verified_before_runtime_start': True,
                   'snapshot_basis': 'pre_release_columns_with_explicit_nullable_addition_checks',
                   'verified_nullable_additions': {table:[key for key in keys if key not in before[table]['columns']]
                       for table,keys in NULL_ADDITIONS.items() if any(key not in before[table]['columns'] for key in keys)},
                   'master_prompt_version': prompt_version,
                   'diagnostics_enabled': env['CARE_TRACE_ENABLED'].lower() in ('true', '1'),
                   'care_text_only': env['CARE_TEXT_ONLY'] == '1'}
        if pilot:
            current['context_pilot'] = {'configuration': pilot, 'sha256': hashlib.sha256(pilot_path.read_bytes()).hexdigest()}
        staged = ROOT / 'release.next.json'
        cloud.private_file(staged, json.dumps(current, indent=2))
        staged.replace(manifest_path)
        print('PASS: standalone care frontend/backend activated; rollback retained; business rows unchanged=' + str(before == after))
        maintenance = subprocess.run(['systemctl','--no-block','start','customer-care-retention.service'],capture_output=True)
        if maintenance.returncode:
            print('WARN: rollout succeeded; storage maintenance dispatch needs operator attention')
    except Exception:
        probe = subprocess.run(['docker', 'inspect', cloud.CONTAINER], capture_output=True, text=True)
        if probe.returncode == 0:
            created = json.loads(probe.stdout)[0]['Config']['Labels'].get('vip.ican.care.backend') == backend
        if created:
            subprocess.run(['systemctl', 'stop', 'customer-care-preview.service'], capture_output=True)
            subprocess.run(['docker', 'stop', '-t', '30', cloud.CONTAINER], capture_output=True)
            subprocess.run(['docker', 'update', '--restart', 'no', cloud.CONTAINER], capture_output=True)
            run('docker', 'rename', cloud.CONTAINER, cloud.CONTAINER + '-failed-' + stamp)
        cloud.private_file(env_path, original_env)
        if original_model:
            # Restore only display fields we changed; never restore the business DB.
            with sqlite3.connect(ROOT / 'data/webui.db') as db:
                row = db.execute('SELECT name,meta,updated_at FROM model WHERE id=?', (model_id,)).fetchone()
                meta = json.loads(row[1] or '{}')
                if meta.get('profile_image_url') == avatar:
                    if 'profile_image_url' in original_model['meta']:
                        meta['profile_image_url'] = original_model['meta']['profile_image_url']
                    else: meta.pop('profile_image_url', None)
                db.execute('UPDATE model SET name=?,meta=?,updated_at=? WHERE id=?',
                           (original_model['name'] if row[0] == alias else row[0], json.dumps(meta),
                            original_model['updated_at'] if row[2] == brand_updated_at else row[2], model_id))
        if json.loads(manifest_path.read_text())['commit'] == front:
            cloud.private_file(manifest_path, json.dumps(previous, indent=2))
        if renamed:
            cloud.compatible_rollback(info,original_env,stamp)
            restored=json.loads(manifest_path.read_text())
            restored['runtime_rollback']={'database_restored':False,'schema_retained':True,
                'db_upgrades_disabled':True,'original_retained_container':old_name}
            cloud.private_file(manifest_path,json.dumps(restored,indent=2))
        if stopped: run('systemctl', 'start', 'customer-care-preview.service')
        raise
