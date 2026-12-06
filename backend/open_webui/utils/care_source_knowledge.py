"""Bounded reads of the independently copied, policy-filtered knowledge index."""
import gzip,hashlib,json,sqlite3
from contextlib import contextmanager
from pathlib import Path
from open_webui.env import DATA_DIR
from open_webui.utils.care_history_store import escaped


@contextmanager
def connect():
    path=Path(DATA_DIR)/'retained_history/knowledge.sqlite'
    if not path.is_file():raise FileNotFoundError()
    db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
    try:yield db
    finally:db.close()


def search(query='',page=1,size=20):
    with connect() as db:
        where="title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\'"
        args=[escaped(query[:100])]*2
        total=db.execute('SELECT count(*) FROM knowledge WHERE '+where,args).fetchone()[0]
        rows=db.execute('SELECT id,title,summary,version_id,updated_at,sha256 FROM knowledge WHERE '+where+
            ' ORDER BY title,id LIMIT ? OFFSET ?',[*args,size,(page-1)*size]).fetchall()
        return {'total':total,'page':page,'items':[{**dict(r),'summary':r['summary'][:600]} for r in rows]}


def read(identifier,expected_sha256='',offset=0,limit=10000):
    with connect() as db:row=db.execute('SELECT * FROM knowledge WHERE id=?',(identifier,)).fetchone()
    if not row:raise KeyError(identifier)
    raw=gzip.decompress(row['payload'])
    if hashlib.sha256(raw).hexdigest()!=row['sha256']:raise ValueError('Knowledge checksum failed')
    if expected_sha256 and row['sha256']!=expected_sha256:raise ValueError('Knowledge source changed')
    text=raw.decode();end=min(len(text),offset+limit)
    return {'id':identifier,'title':row['title'],'version_id':row['version_id'],'sha256':row['sha256'],
        'content':text[offset:end],'offset':offset,'next_offset':end,'total_characters':len(text),'complete':end==len(text)}
