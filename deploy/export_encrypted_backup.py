"""Export and verify off-host encrypted clinical backup bundles from daily snapshots.

Reads only completed snapshots under <root>/backups/daily/<stamp> produced by
deploy/backup_care.py, never touching live SQLite locks. Raw env secret files
are excluded by default so off-host clinical archives never carry API/SMS keys.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import time
from contextlib import closing
from pathlib import Path, PurePosixPath

ROOT = Path('/root/customer-care-preview')
STAMP_RE = re.compile(r'^\d{8}T\d{6}Z$')
CLINICAL_ITEMS = (
    'manifest.json',
    'webui.db',
    'care_usage',
    'care-vector.dump',
    'uploads',
    'care_legacy_sources',
    'release.json',
    'source-preservation-report.json',
)
FULL_EXTRA_ITEMS = (
    'retained_history',
    'source-archives',
)
SECRET_ENV_ITEMS = (
    'env',
    'native-phone.env',
)
PBKDF2_ITERATIONS = 210000


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def check_passphrase_file(passphrase_file: Path) -> Path:
    path = Path(passphrase_file)
    if not path.is_file() or path.is_symlink():
        raise ValueError('Passphrase file must be a regular non-symlink file')
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        raise ValueError('Passphrase file permissions must be owner-only (0600 or 0400)')
    raw = path.read_bytes().strip()
    if len(raw) < 16:
        raise ValueError('Passphrase file must contain at least 16 bytes of entropy')
    return path.resolve()


def check_sqlite_readonly(path: Path) -> None:
    uri = path.resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        status = db.execute('PRAGMA quick_check').fetchone()[0]
    if status != 'ok':
        raise ValueError(f'SQLite quick_check failed for {path.name}: {status}')


def select_snapshot(root: Path, snapshot: str = '') -> Path:
    daily = Path(root).resolve() / 'backups/daily'
    if not daily.is_dir() or daily.is_symlink():
        raise FileNotFoundError('Daily backup directory not found')
    if snapshot:
        if not STAMP_RE.fullmatch(snapshot):
            raise ValueError('Invalid snapshot timestamp format')
        chosen = daily / snapshot
        if not chosen.is_dir() or chosen.is_symlink() or not (chosen / 'manifest.json').is_file():
            raise FileNotFoundError(f'Completed snapshot not found: {snapshot}')
        return chosen
    candidates = sorted(
        (
            item for item in daily.iterdir()
            if STAMP_RE.fullmatch(item.name)
            and item.is_dir()
            and not item.is_symlink()
            and (item / 'manifest.json').is_file()
        ),
        key=lambda item: item.name,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError('No completed daily backup snapshots available')
    return candidates[0]


def export_bundle(
    root: Path,
    output_dir: Path,
    passphrase_file: Path,
    *,
    snapshot: str = '',
    scope: str = 'clinical',
    include_env_secrets: bool = False,
    retention: int = 7,
) -> dict:
    if scope not in ('clinical', 'full'):
        raise ValueError('Unsupported backup scope: ' + str(scope))
    if retention < 1:
        raise ValueError('Retention must be at least 1')
    key_path = check_passphrase_file(passphrase_file)
    snap_dir = select_snapshot(root, snapshot)
    snap_manifest = json.loads((snap_dir / 'manifest.json').read_text(encoding='utf-8'))
    if snap_manifest.get('sqlite_quick_check') != 'ok':
        raise ValueError('Source snapshot manifest did not pass sqlite_quick_check')
    if not (snap_dir / 'webui.db').is_file():
        raise ValueError('Source snapshot missing webui.db')
    check_sqlite_readonly(snap_dir / 'webui.db')
    if (snap_dir / 'care_usage/usage.sqlite').is_file():
        check_sqlite_readonly(snap_dir / 'care_usage/usage.sqlite')

    allowed_names = list(CLINICAL_ITEMS)
    if scope == 'full':
        allowed_names.extend(FULL_EXTRA_ITEMS)
    if include_env_secrets:
        allowed_names.extend(SECRET_ENV_ITEMS)

    included = []
    for name in allowed_names:
        item = snap_dir / name
        if item.is_symlink():
            raise ValueError(f'Refusing symlink in backup snapshot: {name}')
        if item.exists():
            included.append(name)

    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = snap_dir.name
    stem = f'care-backup-{stamp}-{scope}'
    enc_final = out_dir / f'{stem}.tar.gz.enc'
    manifest_final = out_dir / f'{stem}.manifest.json'
    enc_partial = out_dir / f'{stem}.tar.gz.enc.partial'
    manifest_partial = out_dir / f'{stem}.manifest.json.partial'

    try:
        with tempfile.TemporaryDirectory(prefix='care-offsite-stage-', dir=str(out_dir)) as stage_raw:
            stage = Path(stage_raw)
            stage.chmod(0o700)
            plain_archive = stage / f'{stem}.tar.gz'
            with tarfile.open(plain_archive, 'w:gz', format=tarfile.PAX_FORMAT) as archive:
                for name in included:
                    source_item = snap_dir / name
                    for walk_root, dirs, files in os.walk(source_item, followlinks=False):
                        for entry in dirs + files:
                            if (Path(walk_root) / entry).is_symlink():
                                raise ValueError(f'Refusing nested symlink under {name}')
                    archive.add(source_item, arcname=f'{stamp}/{name}', recursive=True)
            plain_archive.chmod(0o600)
            plain_sha = checksum(plain_archive)
            plain_bytes = plain_archive.stat().st_size

            result = subprocess.run(
                [
                    'openssl', 'enc', '-aes-256-cbc', '-salt', '-pbkdf2',
                    '-iter', str(PBKDF2_ITERATIONS), '-md', 'sha256',
                    '-in', str(plain_archive),
                    '-out', str(enc_partial),
                    '-pass', f'file:{key_path}',
                ],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                raise RuntimeError('OpenSSL encryption failed')
            enc_partial.chmod(0o600)

        enc_sha = checksum(enc_partial)
        enc_bytes = enc_partial.stat().st_size
        bundle_manifest = {
            'format': 'qiyuan-care-encrypted-backup-v1',
            'cipher': 'aes-256-cbc-pbkdf2-sha256',
            'pbkdf2_iterations': PBKDF2_ITERATIONS,
            'snapshot_utc': stamp,
            'exported_at_utc': time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()),
            'scope': scope,
            'includes_env_secrets': bool(include_env_secrets),
            'included_entries': included,
            'source_manifest': snap_manifest,
            'encrypted_filename': enc_final.name,
            'encrypted_bytes': enc_bytes,
            'encrypted_sha256': enc_sha,
            'plaintext_tar_gz_bytes': plain_bytes,
            'plaintext_tar_gz_sha256': plain_sha,
        }
        manifest_partial.write_text(json.dumps(bundle_manifest, indent=2, ensure_ascii=False), encoding='utf-8')
        manifest_partial.chmod(0o600)
        enc_partial.replace(enc_final)
        manifest_partial.replace(manifest_final)
    except BaseException:
        for partial in (enc_partial, manifest_partial):
            if partial.exists():
                partial.unlink()
        raise

    pattern = re.compile(rf'^care-backup-(\d{{8}}T\d{{6}}Z)-{re.escape(scope)}\.manifest\.json$')
    completed = []
    for item in out_dir.iterdir():
        match = pattern.fullmatch(item.name)
        if match and item.is_file() and not item.is_symlink():
            completed.append((match.group(1), item))
    completed.sort(key=lambda pair: pair[0], reverse=True)
    for old_stamp, old_manifest in completed[retention:]:
        old_enc = out_dir / f'care-backup-{old_stamp}-{scope}.tar.gz.enc'
        if old_manifest != manifest_final and old_manifest.exists():
            old_manifest.unlink()
        if old_enc != enc_final and old_enc.exists():
            old_enc.unlink()
    return bundle_manifest


def verify_bundle(manifest_path: Path, passphrase_file: Path) -> dict:
    key_path = check_passphrase_file(passphrase_file)
    manifest_file = Path(manifest_path).resolve()
    meta = json.loads(manifest_file.read_text(encoding='utf-8'))
    if meta.get('format') != 'qiyuan-care-encrypted-backup-v1':
        raise ValueError('Unsupported encrypted backup format')
    enc_file = manifest_file.parent / meta['encrypted_filename']
    if not enc_file.is_file() or enc_file.is_symlink():
        raise FileNotFoundError('Encrypted archive file missing')
    if enc_file.stat().st_size != meta['encrypted_bytes']:
        raise ValueError('Encrypted byte size mismatch')
    if checksum(enc_file) != meta['encrypted_sha256']:
        raise ValueError('Encrypted SHA-256 checksum mismatch')

    with tempfile.TemporaryDirectory(prefix='care-offsite-verify-') as temp_raw:
        temp_dir = Path(temp_raw)
        temp_dir.chmod(0o700)
        decrypted_tar = temp_dir / 'decrypted.tar.gz'
        result = subprocess.run(
            [
                'openssl', 'enc', '-d', '-aes-256-cbc', '-pbkdf2',
                '-iter', str(int(meta['pbkdf2_iterations'])), '-md', 'sha256',
                '-in', str(enc_file),
                '-out', str(decrypted_tar),
                '-pass', f'file:{key_path}',
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise ValueError('Decryption failed (wrong key or corrupted ciphertext)')
        if decrypted_tar.stat().st_size != meta['plaintext_tar_gz_bytes']:
            raise ValueError('Decrypted archive size mismatch')
        if checksum(decrypted_tar) != meta['plaintext_tar_gz_sha256']:
            raise ValueError('Decrypted archive SHA-256 mismatch')

        stamp = meta['snapshot_utc']
        extract_dir = temp_dir / 'extracted'
        extract_dir.mkdir(mode=0o700)
        member_names = []
        with tarfile.open(decrypted_tar, 'r:gz') as archive:
            for member in archive.getmembers():
                rel = PurePosixPath(member.name)
                if rel.is_absolute() or '..' in rel.parts or not rel.parts or rel.parts[0] != stamp:
                    raise ValueError(f'Unsafe archive member path: {member.name}')
                if member.issym() or member.islnk() or member.isdev():
                    raise ValueError(f'Unsupported special tar entry: {member.name}')
                member_names.append(member.name)
                if rel == PurePosixPath(stamp) / 'webui.db' or rel == PurePosixPath(stamp) / 'manifest.json':
                    archive.extract(member, path=extract_dir, filter='data')

        restored_db = extract_dir / stamp / 'webui.db'
        if not restored_db.is_file():
            raise ValueError('Restored archive missing webui.db')
        check_sqlite_readonly(restored_db)
        return {
            'verified': True,
            'snapshot_utc': stamp,
            'scope': meta['scope'],
            'includes_env_secrets': meta['includes_env_secrets'],
            'member_count': len(member_names),
            'sqlite_quick_check': 'ok',
        }


def main() -> None:
    parser = argparse.ArgumentParser(description='Export or verify encrypted off-host clinical backup bundles.')
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--passphrase-file', type=Path, required=True)
    parser.add_argument('--snapshot', default='')
    parser.add_argument('--scope', choices=('clinical', 'full'), default='clinical')
    parser.add_argument('--include-env-secrets', action='store_true')
    parser.add_argument('--retention', type=int, default=7)
    parser.add_argument('--verify-bundle', type=Path)
    args = parser.parse_args()

    if args.verify_bundle:
        print(json.dumps(verify_bundle(args.verify_bundle, args.passphrase_file), ensure_ascii=False))
        return
    if not args.output_dir:
        parser.error('--output-dir is required when exporting a backup bundle')
    manifest = export_bundle(
        args.root,
        args.output_dir,
        args.passphrase_file,
        snapshot=args.snapshot,
        scope=args.scope,
        include_env_secrets=args.include_env_secrets,
        retention=args.retention,
    )
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == '__main__':
    main()
