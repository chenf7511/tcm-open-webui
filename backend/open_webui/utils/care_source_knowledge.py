"""Bounded reads of the independently copied, policy-filtered knowledge index."""
import gzip,hashlib,json,re,sqlite3
from contextlib import contextmanager
from pathlib import Path
from open_webui.env import DATA_DIR
from open_webui.utils.care_history_store import escaped

GENERIC_QUERY_TERMS = frozenset({
    '辨证论治', '辨证', '论治', '中医', '西医', '中西医', '治疗', '调理', '调护',
    '康养', '方案', '证型', '证候', '分型', '治法', '方药', '处方', '诊治', '解析',
})

MODERN_PRIORITY_HINTS = (
    '十四五', '十三五', '十二五', '诊疗指南', '临床指南', '专家共识',
    '黄煌', '夏桂成', '皇甫予苏', '张锡纯', '石氏伤科', '刘绍武',
)

ANCIENT_BOOK_HINTS = (
    '圣济总录', '圣惠', '普济方', '和剂局方', '太平惠民', '外台', '千金',
    '医方类聚', '本事方', '严氏济生', '济生方', '百一选方', '仁斋直指',
    '奇效良方', '万病回春', '辨证录', '世医得效', '宣明论', '肘后',
)

ANCIENT_SOURCE_NOTICE = (
    '古籍文献记录：原方剂量多为古制或丸散多剂总重，且可能含现代禁用或毒性药材，'
    '仅供源流考据，不可直接作现代单日处方剂量。'
)

EXCLUDED_STUB_SQL = (
    "NOT (summary LIKE '%视频元数据（暂不可播放）%' OR summary LIKE '%当前不可播放%')"
)


def _annotate_item(item: dict) -> dict:
    title = str(item.get('title') or '')
    if any(hint in title for hint in ANCIENT_BOOK_HINTS):
        return {**item, 'source_tier': 'ancient_reference', 'source_notice': ANCIENT_SOURCE_NOTICE}
    if any(hint in title for hint in MODERN_PRIORITY_HINTS):
        return {**item, 'source_tier': 'modern_clinical'}
    return {**item, 'source_tier': 'clinical_reference'}


def _query_terms(raw: str) -> tuple[list[str], list[str]]:
    parts = [part.strip() for part in re.split(r'[\s,，、;；/|]+', raw) if part.strip()]
    seen = []
    for part in parts:
        if part not in seen:
            seen.append(part)
        if len(seen) >= 8:
            break
    specific = [term for term in seen if term not in GENERIC_QUERY_TERMS]
    return seen, (specific or seen)


@contextmanager
def connect():
    path=Path(DATA_DIR)/'retained_history/knowledge.sqlite'
    if not path.is_file():raise FileNotFoundError()
    db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
    try:yield db
    finally:db.close()


def _escaped_prefix(value: str) -> str:
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def search(query='',page=1,size=20):
    raw=(query or '').strip()[:100]
    with connect() as db:
        if not raw:
            total=db.execute(f'SELECT count(*) FROM knowledge WHERE {EXCLUDED_STUB_SQL}').fetchone()[0]
            rows=db.execute(
                f'SELECT id,title,summary,version_id,updated_at,sha256 FROM knowledge WHERE {EXCLUDED_STUB_SQL} '
                'ORDER BY title,id LIMIT ? OFFSET ?',[size,(page-1)*size]
            ).fetchall()
            return {'total':total,'page':page,'items':[_annotate_item({**dict(r),'summary':r['summary'][:600]}) for r in rows]}
        all_terms,required_terms=_query_terms(raw)
        where_clauses=[]
        where_args=[]
        for term in required_terms:
            pat=escaped(term)
            where_clauses.append("(title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\')")
            where_args.extend([pat,pat])
        where=f"{EXCLUDED_STUB_SQL} AND ({' OR '.join(where_clauses)})"
        full_pat=escaped(raw)
        score_parts=[
            "(CASE WHEN title LIKE ? ESCAPE '\\' THEN 20 WHEN summary LIKE ? ESCAPE '\\' THEN 8 ELSE 0 END)"
        ]
        score_args=[full_pat,full_pat]
        for term in all_terms:
            pat=escaped(term)
            pref=_escaped_prefix(term)
            h_weight,t_weight,s_weight=(3,2,1) if term in GENERIC_QUERY_TERMS else (10,6,3)
            score_parts.append(
                f"(CASE WHEN title LIKE ? ESCAPE '\\' THEN {h_weight} "
                f"WHEN title LIKE ? ESCAPE '\\' THEN {t_weight} "
                f"WHEN summary LIKE ? ESCAPE '\\' THEN {s_weight} ELSE 0 END)"
            )
            score_args.extend([pref,pat,pat])
        modern_checks=' OR '.join("title LIKE ? ESCAPE '\\'" for _ in MODERN_PRIORITY_HINTS)
        ancient_checks=' OR '.join("title LIKE ? ESCAPE '\\'" for _ in ANCIENT_BOOK_HINTS)
        score_parts.append(f"(CASE WHEN ({modern_checks}) THEN 2 ELSE 0 END)")
        score_args.extend(escaped(h) for h in MODERN_PRIORITY_HINTS)
        score_parts.append(f"(CASE WHEN ({ancient_checks}) THEN -4 ELSE 0 END)")
        score_args.extend(escaped(h) for h in ANCIENT_BOOK_HINTS)
        score_sql=' + '.join(score_parts)
        total=db.execute('SELECT count(*) FROM knowledge WHERE '+where,where_args).fetchone()[0]
        rows=db.execute(
            f'SELECT id,title,summary,version_id,updated_at,sha256 FROM knowledge WHERE {where} '
            f'ORDER BY ({score_sql}) DESC, title, id LIMIT ? OFFSET ?',
            [*where_args,*score_args,size,(page-1)*size],
        ).fetchall()
        return {'total':total,'page':page,'items':[_annotate_item({**dict(r),'summary':r['summary'][:600]}) for r in rows]}


def read(identifier,expected_sha256='',offset=0,limit=10000):
    with connect() as db:row=db.execute('SELECT * FROM knowledge WHERE id=?',(identifier,)).fetchone()
    if not row:raise KeyError(identifier)
    raw=gzip.decompress(row['payload'])
    if hashlib.sha256(raw).hexdigest()!=row['sha256']:raise ValueError('Knowledge checksum failed')
    if expected_sha256 and row['sha256']!=expected_sha256:raise ValueError('Knowledge source changed')
    text=raw.decode();end=min(len(text),offset+limit)
    return _annotate_item({'id':identifier,'title':row['title'],'version_id':row['version_id'],'sha256':row['sha256'],
        'content':text[offset:end],'offset':offset,'next_offset':end,'total_characters':len(text),'complete':end==len(text)})
