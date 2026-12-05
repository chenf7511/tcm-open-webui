"""Portable retained source store. Read-only; no old DB, code or HTTP required."""
import gzip
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def connect(root):
    path = Path(root) / 'history.sqlite'
    if not path.is_file():
        raise FileNotFoundError('Retained history is not installed')
    database = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    database.row_factory = sqlite3.Row
    try:
        database.execute('PRAGMA query_only=ON')
        yield database
    finally:
        database.close()


def unpack(row):
    raw = gzip.decompress(row['payload'])
    if len(raw) != row['byte_count'] or hashlib.sha256(raw).hexdigest() != row['sha256']:
        raise ValueError('Retained source checksum failed')
    return json.loads(raw)


def escaped(value):
    return '%' + value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def catalog(root, kind='tcm_cases', query='', page=1, size=30, exclude_ids=()):
    with connect(root) as db:
        where = 'kind=?'; args = [kind]
        if exclude_ids:
            where+=' AND id NOT IN ('+','.join('?' for _ in exclude_ids)+')'
            args+=list(exclude_ids)
        if query.strip():
            where += " AND (name LIKE ? ESCAPE '\\' OR id LIKE ? ESCAPE '\\')"
            args += [escaped(query.strip())] * 2
        total = db.execute('SELECT count(*) FROM records WHERE ' + where, args).fetchone()[0]
        rows = db.execute('SELECT id,name,owner_id,parent_id,updated_at,sha256,byte_count FROM records WHERE '
            + where + ' ORDER BY updated_at DESC,id LIMIT ? OFFSET ?', [*args,size,(page-1)*size]).fetchall()
        return {'total':total,'page':page,'items':[dict(row) for row in rows]}


def record(root, kind, identifier):
    with connect(root) as db:
        row = db.execute('SELECT * FROM records WHERE kind=? AND id=?', (kind,identifier)).fetchone()
        if row is None:
            raise KeyError(identifier)
        return unpack(row), dict(row)


def stats(root):
    with connect(root) as db:
        return {'counts':dict(db.execute('SELECT kind,count(*) FROM records GROUP BY kind').fetchall()),
            'files':db.execute('SELECT count(*) FROM assets WHERE available=1').fetchone()[0],
            'missing_files':db.execute('SELECT count(*) FROM assets WHERE available=0').fetchone()[0],
            'manifest':dict(db.execute('SELECT key,value FROM metadata').fetchall())}
