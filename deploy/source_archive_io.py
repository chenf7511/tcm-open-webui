"""Lossless content-addressed source archives, loose or standard ZIP64."""
import hashlib
import json
import re
import sqlite3
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path


def digest(path):
    value=hashlib.sha256()
    with Path(path).open('rb') as source:
        while chunk:=source.read(1024*1024):value.update(chunk)
    return value.hexdigest()


def inventory(root,manifest):
    path=root/'inventory.sqlite'
    if path.is_symlink() or digest(path)!=manifest['inventory_sha256']:
        raise ValueError('Original inventory checksum mismatch')
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        rows=dict(db.execute('SELECT sha256,MAX(bytes) FROM files GROUP BY sha256'))
    if len(rows)!=manifest['unique_blobs'] or any(not re.fullmatch('[0-9a-f]{64}',sha) for sha in rows):
        raise ValueError('Invalid original object inventory')
    return rows


class Archive:
    def __init__(self,root):
        self.root=Path(root)
        if self.root.is_symlink():raise ValueError('Source root cannot be a symlink')
        self.manifest=json.loads((self.root/'manifest.json').read_text())
        self.zip=None
        if self.manifest.get('storage_format')=='zip64-deflate-v1':
            path=self.root/'blobs.zip'
            if path.is_symlink() or digest(path)!=self.manifest['blobs_zip_sha256']:
                raise ValueError('Compressed original checksum mismatch')
            self.zip=zipfile.ZipFile(path)

    @contextmanager
    def open(self,sha):
        if not re.fullmatch('[0-9a-f]{64}',sha):raise ValueError('Invalid original digest')
        if self.zip:
            with self.zip.open(sha) as file:yield file
        else:
            path=self.root/'blobs'/sha
            if path.is_symlink():raise ValueError('Original cannot be a symlink')
            with path.open('rb') as file:yield file

    def read(self,sha):
        with self.open(sha) as file:raw=file.read()
        if hashlib.sha256(raw).hexdigest()!=sha:raise ValueError('Original content checksum mismatch')
        return raw

    def close(self):
        if self.zip:self.zip.close()

    def __enter__(self):return self
    def __exit__(self,*args):self.close()


def verify(root):
    root=Path(root)
    with Archive(root) as source:
        rows=inventory(root,source.manifest)
        if source.zip:
            names=source.zip.namelist()
            if len(names)!=len(set(names)) or set(names)!=set(rows):
                raise ValueError('Compressed object inventory differs')
        else:
            if {p.name for p in (root/'blobs').iterdir()}!=set(rows):
                raise ValueError('Loose object inventory differs')
        total=0
        for sha,size in rows.items():
            value=hashlib.sha256();length=0
            with source.open(sha) as file:
                while chunk:=file.read(1024*1024):value.update(chunk);length+=len(chunk)
            if value.hexdigest()!=sha or length!=size:raise ValueError('Original content checksum mismatch')
            total+=length
        return {'verified_objects':len(rows),'unique_payload_bytes':total,'storage_format':source.manifest.get('storage_format','loose-v1')}


def verify_loose(root,manifest):
    """Prove this exact loose representation before retiring any of its names."""
    root=Path(root);rows=inventory(root,manifest);folder=root/'blobs'
    if folder.is_symlink() or {p.name for p in folder.iterdir()}!=set(rows):
        raise ValueError('Loose originals differ from frozen inventory; preserve them')
    for sha,size in rows.items():
        path=folder/sha
        if path.is_symlink() or not path.is_file() or path.stat().st_size!=size or digest(path)!=sha:
            raise ValueError('Loose original changed; preserve it')
    return len(rows)


def pack(root):
    root=Path(root)
    manifest=json.loads((root/'manifest.json').read_text())
    assert manifest['status']=='verified' and not root.is_symlink()
    if manifest.get('storage_format')=='zip64-deflate-v1':return verify(root)
    rows=inventory(root,manifest);old_manifest_digest=digest(root/'manifest.json')
    assert {p.name for p in (root/'blobs').iterdir()}==set(rows)
    temporary=root/'blobs.next.zip';assert not temporary.exists() and not (root/'blobs.zip').exists()
    with zipfile.ZipFile(temporary,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=1,allowZip64=True) as output:
        for sha,size in rows.items():
            path=root/'blobs'/sha
            if path.is_symlink() or path.stat().st_size!=size or digest(path)!=sha:
                raise ValueError('Original changed before packing')
            output.write(path,sha)
    temporary.chmod(0o600)
    # Verify the full candidate before switching the manifest. No loose original
    # is deleted here; retirement is a separate, explicitly scoped operation.
    with zipfile.ZipFile(temporary) as candidate:
        if set(candidate.namelist())!=set(rows) or len(candidate.infolist())!=len(rows):raise ValueError('Incomplete compressed candidate')
        for sha,size in rows.items():
            value=hashlib.sha256();length=0
            with candidate.open(sha) as file:
                while chunk:=file.read(1024*1024):value.update(chunk);length+=len(chunk)
            if length!=size or value.hexdigest()!=sha:raise ValueError('Compressed candidate does not restore original')
    sha=digest(temporary);temporary.rename(root/'blobs.zip')
    current={**manifest,'schema':'care-source-preservation-v2','storage_format':'zip64-deflate-v1',
        'blobs_zip_sha256':sha,'blobs_zip_bytes':(root/'blobs.zip').stat().st_size,
        'pre_pack_manifest_sha256':old_manifest_digest,'unique_payload_bytes':sum(rows.values())}
    next_manifest=root/'manifest.next.json';next_manifest.write_text(json.dumps(current,indent=2));next_manifest.chmod(0o600)
    next_manifest.replace(root/'manifest.json')
    return {'verified_objects':len(rows),'unique_payload_bytes':sum(rows.values()),'packed_bytes':current['blobs_zip_bytes'],
        'loose_originals_retired':False,'storage_format':'zip64-deflate-v1'}
