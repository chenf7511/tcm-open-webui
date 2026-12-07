"""Bounded, reviewable maintenance of care deployment artifacts; no app imports.

The plan is evidence, not authority: apply rechecks release, mounts and files.
Clinical originals, QA data/results, unknown paths and arbitrary caches are never
selected. A shared release lock serializes rollout, backup and maintenance.
"""
import argparse
from contextlib import closing
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
from uuid import uuid4

ROOT = Path('/root/customer-care-preview')
QA = Path('/root/care-iteration-qa-20261206')
RECENT = 2
BACKUPS = 14
REBUILDABLE_CACHES = (Path('/root/.cache/puccinialin'),)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.' + uuid4().hex + '.partial')
    try:
        with temporary.open('x', encoding='utf8') as f:
            os.chmod(temporary, 0o600)
            json.dump(value, f, ensure_ascii=False, sort_keys=True)
            f.flush(); os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def contained(path, root):
    path, root = Path(path).absolute(), Path(root).absolute()
    if '..' in path.parts or path == root or not path.is_relative_to(root) or root.is_symlink():
        raise ValueError('Unmanaged storage target')
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError('Symlink storage target')
        if item == root:
            break
    return path


def mounted(path, mounts):
    p = Path(path).resolve()
    return any(p == Path(m).resolve() or p in Path(m).resolve().parents or Path(m).resolve() in p.parents for m in mounts)


def fingerprint(path, *, allow_links=False):
    path = Path(path)
    h = hashlib.sha256()
    items = [path] if path.is_file() else sorted(path.rglob('*'))
    for item in items:
        if item.is_symlink() and not allow_links:
            raise ValueError('Artifact contains symlink')
        s = item.lstat()
        h.update(json.dumps((str(item.relative_to(path)) if item != path else '.', s.st_ino, s.st_size, s.st_mtime_ns), ensure_ascii=True).encode())
        if item.is_symlink():h.update(os.readlink(item).encode())
    return h.hexdigest()


def verify_archive(path, expected):
    h = hashlib.sha256(); size = 0
    with gzip.open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block); size += len(block)
    if h.hexdigest() != expected['sha256'] or size != expected['bytes']:
        raise ValueError('Compressed database verification failed')


def compress_database(path):
    """Keep source until gzip round-trip, stable source and durable receipt pass."""
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError('Only an independent immutable snapshot may be compressed')
    def no_pending_journal():
        for suffix in ('-wal', '-journal'):
            side = path.with_name(path.name + suffix)
            if side.exists() and side.stat().st_size:
                raise ValueError('Snapshot has pending journal; preserve it intact')
    no_pending_journal()
    prior_sidecars = {suffix for suffix in ('-wal', '-shm') if path.with_name(path.name + suffix).exists()}
    before = fingerprint(path)
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('Snapshot SQLite check failed')
    value = {'format': 1, 'original': path.name, 'sha256': digest(path), 'bytes': path.stat().st_size}
    archive = path.with_name(path.name + '.gz')
    receipt = path.with_name(path.name + '.gz.json')
    temporary = archive.with_name(archive.name + '.' + uuid4().hex + '.partial')
    try:
        if archive.exists():
            if not receipt.is_file() or json.loads(receipt.read_text()).get('sha256') != value['sha256']:
                raise ValueError('Existing archive has no matching receipt')
            verify_archive(archive, value)
        else:
            with path.open('rb') as source, temporary.open('xb') as target:
                os.chmod(temporary, 0o600)
                with gzip.GzipFile(fileobj=target, mode='wb', compresslevel=6, mtime=0) as compressed:
                    shutil.copyfileobj(source, compressed, 1024 * 1024)
                target.flush(); os.fsync(target.fileno())
            verify_archive(temporary, value)
            os.replace(temporary, archive)
        value['gzip_sha256'] = digest(archive)
        value['gzip_bytes'] = archive.stat().st_size
        write_json(receipt, value)
        if os.name == 'posix':
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try: os.fsync(fd)
            finally: os.close(fd)
        no_pending_journal()
        if fingerprint(path) != before or digest(path) != value['sha256']:
            raise ValueError('Snapshot changed while compressing')
        path.unlink()
        for suffix in ('-wal', '-shm'):
            if suffix not in prior_sidecars:
                path.with_name(path.name + suffix).unlink(missing_ok=True)
        return value
    finally:
        temporary.unlink(missing_ok=True)


def restore_database(archive, destination):
    """Explicit offline restore to a new path; never replace a live database."""
    archive, destination = Path(archive), Path(destination)
    receipt = json.loads(archive.with_name(archive.name + '.json').read_text())
    if destination.exists() or destination.is_symlink() or digest(archive) != receipt['gzip_sha256']:
        raise ValueError('Restore destination exists or archive differs')
    verify_archive(archive, receipt)
    temporary = destination.with_name(destination.name + '.' + uuid4().hex + '.partial')
    try:
        with gzip.open(archive, 'rb') as source, temporary.open('xb') as target:
            os.chmod(temporary, 0o600)
            shutil.copyfileobj(source, target, 1024 * 1024)
            target.flush(); os.fsync(target.fileno())
        with closing(sqlite3.connect(temporary.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('Restored SQLite check failed')
        os.link(temporary, destination)  # atomic no-overwrite publish
    finally:
        temporary.unlink(missing_ok=True)
    return receipt['sha256']


def containers():
    ids = subprocess.check_output(['docker', 'ps', '-aq'], text=True).split()
    if not ids:
        raise ValueError('Cannot establish running container protection')
    return json.loads(subprocess.check_output(['docker', 'inspect', *ids], text=True))


def trim_assets(frontend, compatibility):
    from care_frontend_unpack import verified_inventory
    frontend = Path(frontend)
    allowed = {}
    for original in compatibility:
        for name, expected in verified_inventory(original).items():
            if name.startswith('_app/immutable/'):
                if name in allowed and expected != allowed[name]:
                    raise ValueError('Compatibility inventories collide')
                allowed[name] = expected
    removed = 0
    for p in sorted((frontend / '_app/immutable').rglob('*')):
        if p.is_symlink():
            raise ValueError('Immutable tree contains symlink')
        if not p.is_file():
            continue
        name = p.relative_to(frontend).as_posix()
        if name in allowed:
            if p.stat().st_size != allowed[name]['bytes'] or digest(p) != allowed[name]['sha256']:
                raise ValueError('Retained immutable content changed')
        else:
            p.unlink(); removed += 1
    return removed


def context(root, qa_roots):
    release = json.loads((root / 'release.json').read_text())
    rows = containers()
    current = next(r for r in rows if r['Name'] == '/customer-care-preview')
    if not current['State']['Running'] or current['State'].get('Health', {}).get('Status') != 'healthy':
        raise ValueError('Production must be healthy before maintenance')
    keep = {'customer-care-preview', release['previous_container']}
    for qa in qa_roots:
        family = sorted((r for r in rows if r['Name'].lstrip('/').startswith(qa.name + '-before-')), key=lambda r: r['Created'], reverse=True)
        keep.add(qa.name)
        keep.update(r['Name'].lstrip('/') for r in family[:1])
    def managed(name):
        return bool(re.fullmatch(r'customer-care-preview-(?:previous-|sms-before-)\d{14}', name) or any(name.startswith(q.name + '-before-') or name == q.name + '-rollback-rehearsal' for q in qa_roots))
    def pinned(row):
        for mount in row['Mounts']:
            p = Path(mount['Source'])
            for base in [root / 'releases', *qa_roots]:
                if p.is_relative_to(base):
                    parts = p.relative_to(base).parts
                    first = base / parts[0] if parts else base
                    if (first / '.pin').exists():return True
        return False
    retire = [r for r in rows if managed(r['Name'].lstrip('/')) and r['Name'].lstrip('/') not in keep and r['State']['Status'] == 'exited' and not pinned(r)]
    ids = {r['Id'] for r in retire}
    mounts = [m['Source'] for r in rows if r['Id'] not in ids for m in r['Mounts']]
    return release, retire, mounts


def backup_candidates(root, mounts):
    actions = []
    daily = root / 'backups/daily'
    completed = sorted((p for p in daily.iterdir() if re.fullmatch(r'\d{8}T\d{6}Z', p.name) and (p / 'manifest.json').is_file()), reverse=True)
    for batch in completed[RECENT:]:
        p = batch / 'webui.db'
        if p.is_file() and not mounted(p, mounts) and not (batch / '.pin').exists():
            actions.append(('compress_db', p))
    # Only timestamped release snapshots are managed; operator copies remain.
    snapshots = []
    for p in (root / 'backups').iterdir():
        match = re.fullmatch(r'before-[a-z-]+-(\d{14})\.db(?:\.gz)?', p.name)
        if match and (not p.name.endswith('.gz') or p.with_name(p.name + '.json').is_file()):
            snapshots.append((match[1], p))
    for i, (_, p) in enumerate(sorted(snapshots, reverse=True)):
        if mounted(p, mounts) or p.with_name(p.name + '.pin').exists():
            continue
        if i < RECENT:
            if p.name.endswith('.gz'):
                receipt = json.loads(p.with_name(p.name + '.json').read_text())
                if digest(p) != receipt['gzip_sha256']:raise ValueError('Recent backup archive is corrupt')
                verify_archive(p, receipt)
            else:
                with closing(sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                    if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':raise ValueError('Recent backup is invalid; do not rotate')
        if i >= BACKUPS:
            actions.append(('remove_file', p))
            if p.name.endswith('.gz'):
                actions.append(('remove_file', p.with_name(p.name + '.json')))
        elif i >= RECENT and not p.name.endswith('.gz'):
            actions.append(('compress_db', p))
    # A crash can leave a stage; lock excludes a live backup, age is extra grace.
    for p in daily.glob('*.partial'):
        if re.fullmatch(r'\d{8}T\d{6}Z\.partial', p.name) and time.time() - p.stat().st_mtime > 2 * 86400 and not mounted(p, mounts):
            actions.append(('remove_tree', p))
    return actions


def idle_cache(path):
    """Only a named rebuildable compiler cache; originals and browsers excluded."""
    path = Path(path)
    latest = max(max(p.lstat().st_mtime, p.lstat().st_ctime) for p in [path, *path.rglob('*')])
    if time.time() - latest < 86400:
        return False
    marker = str(path).encode()
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if marker in (proc / 'cmdline').read_bytes() or marker in (proc / 'maps').read_bytes():return False
            for p in [proc / 'exe', proc / 'cwd', *(proc / 'fd').glob('*')]:
                try:
                    if str(path) in os.readlink(p):return False
                except FileNotFoundError:pass
        except (FileNotFoundError, ProcessLookupError):pass
        except PermissionError:return False
    return True


def release_origins(root):
    """Exact rollout paths outlive retired containers and partial tree removal."""
    origins = {}
    for receipt in (root / 'backups').glob('release-before-*.json'):
        if not re.fullmatch(r'release-before-\d{14}\.json', receipt.name):
            continue
        try:
            contained(receipt, root / 'backups')
            value = json.loads(receipt.read_text())
            if not isinstance(value, dict):continue
            front, backend = value.get('commit'), value.get('backend_commit')
            if not all(isinstance(v, str) and re.fullmatch('[a-f0-9]{40}', v) for v in (front, backend)):
                continue
            paths = [value.get(key) for key in ('frontend_release', 'backend_release')]
            if not all(isinstance(p, str) and p for p in paths):continue
            frontend, source = map(Path, paths)
            release = frontend.parent
            if (any(not p.is_absolute() or '..' in p.parts for p in (frontend, source))
                    or release.parent != root / 'releases'
                    or not re.fullmatch('[a-f0-9]{7,40}', release.name)
                    or not backend.startswith(release.name)
                    or frontend != release / 'frontend' or source != release / 'source'):
                continue
            contained(release, root / 'releases')
            origins.setdefault(release, set()).add((front, backend))
        except (OSError, ValueError):
            continue  # An unreadable or malformed receipt cannot authorize deletion.
    return {path: next(iter(values))[0] for path, values in origins.items() if len(values) == 1}


def plan(root=ROOT, qa_roots=(QA,)):
    root = Path(root).resolve(); qa_roots = tuple(Path(p).resolve() for p in qa_roots)
    release, retired, mounts = context(root, qa_roots)
    actions = [{'kind': 'container', 'name': r['Name'].lstrip('/'), 'id': r['Id']} for r in retired]
    from care_frontend_unpack import verified_inventory
    frontends = sorted({m['Source'] for r in containers() if r['Name'].lstrip('/') in ('customer-care-preview', release['previous_container']) for m in r['Mounts'] if m['Destination'] == '/app/build'})
    inventories = [verified_inventory(p) for p in frontends]
    allowed_assets = {name for inventory in inventories for name in inventory if name.startswith('_app/immutable/')}
    for p in frontends:
        extra = [f for f in (Path(p) / '_app/immutable').rglob('*') if f.is_file() and f.relative_to(p).as_posix() not in allowed_assets]
        if extra:
            actions.append({'kind': 'trim_assets', 'path': p, 'compatibility': frontends,
                            'extra_files': len(extra), 'fingerprint': fingerprint(p)})
    candidates = backup_candidates(root, mounts)
    origins = release_origins(root)
    for p in (root / 'releases').iterdir():
        version = p / 'frontend/_app/version.json'
        if not re.fullmatch('[a-f0-9]{7,40}', p.name) or version.is_symlink():
            continue
        front = None
        if version.is_file():
            try:
                value = json.loads(version.read_text())
                front = value.get('version') if isinstance(value, dict) else None
            except (OSError, ValueError):continue
            if not isinstance(front, str) or (p in origins and front != origins[p]):continue
        elif version.exists() or p not in origins:
            continue
        known_release = p in origins or isinstance(front, str) and front.startswith(p.name)
        # Rollouts name the directory after the backend, which may differ from
        # the frontend commit. Require both immutable labels and the actual
        # retired frontend mount before recognizing this additional layout.
        for row in retired:
            labels = (row.get('Config') or {}).get('Labels') or {}
            backend = labels.get('vip.ican.care.backend', '')
            released_front = labels.get('vip.ican.care.release', '')
            if (re.fullmatch('[a-f0-9]{40}', backend) and re.fullmatch('[a-f0-9]{40}', released_front)
                    and backend.startswith(p.name) and front == released_front
                    and any(m['Destination'] == '/app/build' and Path(m['Source']) == p / 'frontend'
                            for m in row['Mounts'])):
                known_release = True
                break
        if known_release and not mounted(p, mounts) and not (p / '.pin').exists():
            candidates.append(('remove_tree', p))
    for qa in qa_roots:
        # Only reproducible frontend builds/packages, never source or QA evidence.
        builds = sorted((p for p in qa.iterdir() if re.fullmatch(r'(?:operator-)?frontend-[a-f0-9]{7,40}', p.name)), key=lambda p: p.stat().st_ctime_ns, reverse=True)
        for p in builds[RECENT:]:
            if not mounted(p, mounts) and not (p / '.pin').exists():
                candidates.append(('remove_tree', p))
        for p in qa.iterdir():
            if re.fullmatch(r'(?:care-frontend|frontend)-[a-f0-9]{7,40}\.tar\.gz', p.name) and not mounted(p, mounts):
                # Packages are reconstructable from retained build or Git source.
                if time.time() - p.stat().st_mtime > 86400:
                    candidates.append(('remove_file', p))
    for p in root.glob('care-backend-*.tar'):
        if re.fullmatch(r'care-backend-[a-f0-9]{7,40}\.tar', p.name) and not mounted(p, mounts) and time.time() - p.stat().st_mtime > 86400:
            candidates.append(('remove_file', p))
    for p in REBUILDABLE_CACHES:
        if p.is_dir() and not p.is_symlink() and not mounted(p, mounts) and idle_cache(p):
            candidates.append(('cache_tree', p))
    allowed = [root / 'backups', root / 'releases', *qa_roots, *(p.parent for p in REBUILDABLE_CACHES)]
    for kind, p in candidates:
        parent = next((base for base in allowed if p.absolute().is_relative_to(base.absolute())), root)
        contained(p, parent)
        actions.append({'kind': kind, 'path': str(p), 'fingerprint': fingerprint(p, allow_links=kind == 'cache_tree')})
    return {'format': 1, 'implementation_sha256': digest(__file__), 'release_sha256': digest(root / 'release.json'), 'root': str(root), 'qa_roots': [str(p) for p in qa_roots],
            'created_at': int(time.time()), 'policy': {'recent_original_builds': 2, 'raw_database_snapshots': 2,
            'release_database_snapshots': BACKUPS, 'completed_daily_snapshots': 14, 'qa_package_grace_hours': 24,
            'rebuildable_compiler_cache_idle_hours': 24}, 'actions': actions}


def apply(value, progress=None):
    root = Path(value['root']); qa_roots = tuple(Path(p) for p in value['qa_roots'])
    if value.get('format') != 1 or root != ROOT or any(q != QA for q in qa_roots):
        raise ValueError('Only registered production/QA roots may be maintained')
    fresh = plan(root, qa_roots)
    if fresh['implementation_sha256'] != value.get('implementation_sha256') or fresh['release_sha256'] != value['release_sha256'] or fresh['actions'] != value['actions']:
        raise ValueError('Storage plan is stale; review a fresh plan')
    results = []
    for a in value['actions']:
        if a['kind'] == 'container':
            row = json.loads(subprocess.check_output(['docker', 'inspect', a['id']], text=True))[0]
            if row['State']['Status'] != 'exited' or row['Name'] != '/' + a['name']:
                raise ValueError('Container changed after preflight')
            subprocess.run(['docker', 'rm', a['id']], check=True, stdout=subprocess.DEVNULL)
            results.append({'kind': 'container', 'name': a['name']})
            if progress:progress(results)
            continue
        p = Path(a['path'])
        # Fresh mount lookup also protects unmanaged containers that start meanwhile.
        _, _, mounts = context(root, qa_roots)
        if (a['kind'] != 'trim_assets' and mounted(p, mounts)) or fingerprint(p, allow_links=a['kind'] == 'cache_tree') != a['fingerprint']:
            raise ValueError('Artifact changed or is referenced by a retained container')
        if a['kind'] == 'trim_assets':
            results.append({'path': str(p), 'kind': a['kind'], 'removed_files': trim_assets(p, a['compatibility'])})
        elif a['kind'] == 'compress_db':
            results.append({'path': str(p), 'kind': a['kind'], **compress_database(p)})
        elif a['kind'] in ('remove_tree', 'cache_tree'):
            if a['kind'] == 'cache_tree' and (p not in REBUILDABLE_CACHES or not idle_cache(p)):
                raise ValueError('Compiler cache is no longer idle')
            if a['kind'] == 'cache_tree' and not getattr(shutil.rmtree, 'avoids_symlink_attacks', False):
                raise ValueError('Safe compiler-cache removal requires fd-based rmtree')
            shutil.rmtree(p); results.append({'path': str(p), 'kind': a['kind']})
        elif a['kind'] == 'remove_file':
            p.unlink(); results.append({'path': str(p), 'kind': a['kind']})
        else:
            raise ValueError('Unknown storage action')
        if progress:progress(results)
    return results


def main():
    import fcntl
    parser = argparse.ArgumentParser()
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--apply', type=Path)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--restore', type=Path)
    parser.add_argument('--destination', type=Path)
    args = parser.parse_args()
    if args.restore:
        print(restore_database(args.restore, args.destination)); return
    with open('/run/lock/customer-care-preview-release.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.plan:
            value = plan(); write_json(args.plan, value)
            print(json.dumps({'actions': len(value['actions']), 'plan': str(args.plan)}))
        elif args.apply or args.run:
            value = json.loads(args.apply.read_text()) if args.apply else plan()
            before = shutil.disk_usage(ROOT).free
            receipts = ROOT / 'maintenance'; receipts.mkdir(mode=0o700, exist_ok=True)
            receipt = receipts / (str(time.time_ns()) + '.json')
            output = {'created_at': int(time.time()), 'state': 'running', 'plan': value, 'actions': [], 'free_before': before}
            write_json(receipt, output)
            def progress(results):
                output['actions'] = results;write_json(receipt, output)
            try:
                results = apply(value, progress)
                free = shutil.disk_usage(ROOT).free
                output.update(state='completed', free_after=free, capacity_warning=free < 5*1024**3)
                write_json(receipt, output)
            except BaseException as error:
                output.update(state='failed', error_type=type(error).__name__, free_after=shutil.disk_usage(ROOT).free)
                write_json(receipt, output)
                raise
            finally:
                for p in sorted(receipts.glob('[0-9]*.json'), reverse=True)[14:]:
                    p.unlink()
            print(json.dumps({'actions': len(results), 'free_before': before, 'free_after': output['free_after'], 'capacity_warning': output['capacity_warning']}))
        else:
            parser.error('Choose --plan, --apply, --run or --restore')


if __name__ == '__main__':
    main()
