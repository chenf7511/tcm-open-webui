"""Stream a verified build, sharing identical immutable files without peak copies."""
from contextlib import ExitStack
import os
import hashlib
import json
from pathlib import Path, PurePosixPath
import tarfile
from uuid import uuid4


def extract_frontend(archive, destination, previous):
    destination, previous = Path(destination), Path(previous).resolve()
    assert not destination.exists(), 'Frontend destination must be new'
    destination.mkdir(parents=True)
    root = destination.resolve()
    seen = set()
    linked = 0
    inventory = {}
    with tarfile.open(archive, 'r|gz') as stream:
        while True:
            member = stream.next()
            if member is None:
                break
            relative = PurePosixPath(member.name)
            if str(relative) == '.' and member.isdir():
                continue
            if relative.is_absolute() or '..' in relative.parts or '\\' in member.name:
                raise ValueError('Unsafe frontend archive path')
            if not member.isdir() and not member.isfile():
                raise ValueError('Frontend archive supports only regular files and directories')
            if str(relative) in seen:
                raise ValueError('Duplicate frontend archive path')
            seen.add(str(relative))
            target = root.joinpath(*relative.parts)
            if not target.resolve().is_relative_to(root):
                raise ValueError('Frontend archive escaped its destination')
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + '.unpack-' + uuid4().hex)
            try:
                old = previous.joinpath(*relative.parts)
                comparable = old.is_file() and not old.is_symlink() and old.resolve().is_relative_to(previous) and old.stat().st_size == member.size
                with ExitStack() as stack:
                    source = stack.enter_context(stream.extractfile(member))
                    old_stream = stack.enter_context(old.open('rb')) if comparable else None
                    output = None if comparable else stack.enter_context(temporary.open('xb'))
                    matched = 0
                    digest = hashlib.sha256()
                    while chunk := source.read(1024 * 1024):
                        digest.update(chunk)
                        if output is None and old_stream.read(len(chunk)) == chunk:
                            matched += len(chunk)
                            continue
                        if output is None:
                            output = stack.enter_context(temporary.open('xb'))
                            # A different suffix still needs its identical prefix;
                            # copy only after the first difference is proven.
                            with old.open('rb') as prefix:
                                remaining = matched
                                while remaining:
                                    block = prefix.read(min(remaining, 1024 * 1024))
                                    if not block:
                                        raise ValueError('Previous frontend file changed during extraction')
                                    output.write(block)
                                    remaining -= len(block)
                        output.write(chunk)
                    identical = output is None
                if identical:
                    os.link(old, target)
                    linked += 1
                else:
                    temporary.chmod(0o644)
                    os.replace(temporary, target)
                inventory[str(relative)] = {'bytes': member.size, 'sha256': digest.hexdigest()}
            finally:
                temporary.unlink(missing_ok=True)
            # Stream mode does not need to retain per-file metadata for the full build.
            stream.members.clear()
    record = destination.parent / (destination.name + '-inventory.json')
    record.write_text(json.dumps({'format': 1, 'files': inventory}, sort_keys=True))
    record.chmod(0o600)
    return linked


def verified_inventory(frontend):
    """Inventory describes the original build, never inherited compatibility files."""
    frontend = Path(frontend)
    record = frontend.parent / (frontend.name + '-inventory.json')
    if record.is_symlink() or not record.is_file():
        raise ValueError('Bootstrap a verified original-build inventory before rollout')
    value = json.loads(record.read_text())
    if value.get('format') != 1 or not isinstance(value.get('files'), dict) or not value['files']:
        raise ValueError('Invalid frontend inventory')
    for name, expected in value['files'].items():
        relative = PurePosixPath(name)
        target = frontend.joinpath(*relative.parts)
        if relative.is_absolute() or '..' in relative.parts or '\\' in name or target.is_symlink() or not target.resolve().is_relative_to(frontend.resolve()):
            raise ValueError('Unsafe frontend inventory')
        if not target.is_file() or target.stat().st_size != expected['bytes'] or hashlib.sha256(target.read_bytes()).hexdigest() != expected['sha256']:
            raise ValueError('Original build file differs from inventory: ' + name)
    return value['files']


def _equivalent_sourcemap(name, source, target, previous, destination):
    """Accept sourcemaps across different checkout depths only when the paired
    runtime chunk is byte-identical and all non-path sourcemap fields match."""
    if not name.endswith('.map'):
        return False
    asset = name[:-4]
    old_asset, new_asset = previous / asset, destination / asset
    if not (old_asset.is_file() and new_asset.is_file()) or old_asset.read_bytes() != new_asset.read_bytes():
        return False
    try:
        left = json.loads(source.read_text(encoding='utf-8'))
        right = json.loads(target.read_text(encoding='utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    if not isinstance(left.get('sources'), list) or not isinstance(right.get('sources'), list) or len(left['sources']) != len(right['sources']):
        return False
    return {k: v for k, v in left.items() if k != 'sources'} == {k: v for k, v in right.items() if k != 'sources'}


def carry_previous_assets(previous, destination):
    """Keep one original generation for open tabs, without recursively carrying history."""
    previous, destination = Path(previous), Path(destination)
    files = verified_inventory(previous)
    verified_inventory(destination)
    retained = 0
    for name in files:
        if not name.startswith('_app/immutable/'):
            continue
        source, target = previous / name, destination / name
        if target.exists():
            if source.read_bytes() != target.read_bytes() and not _equivalent_sourcemap(name, source, target, previous, destination):
                raise ValueError('Immutable asset name collision')
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        os.link(source, target)
        retained += 1
    return retained
