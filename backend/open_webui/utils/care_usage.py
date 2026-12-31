"""Durable, body-free call accounting, independent of diagnostic retention.

Only supplier-reported counters are usage. Prices are immutable reference
snapshots, never a supplier invoice or an institution's settlement tariff.
"""
import asyncio
import csv
import io
import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

log = logging.getLogger(__name__)
CST = timezone(timedelta(hours=8))
CATEGORIES = ('customer', 'development_test', 'unclassified')
PRICE_VERSION = 'aliyun-cn-beijing-public-20261206'
PRICE_SOURCE = 'https://help.aliyun.com/zh/model-studio/deepseek-v4-1-flash'
NANO = 1_000_000_000
_INIT_THREAD_LOCK = threading.Lock()
_INITIALIZED = set()


@contextmanager
def initialization_lock(path):
    """Serialize first-use DDL across processes as well as worker threads."""
    descriptor=os.open(str(path)+'.init.lock',os.O_CREAT|os.O_RDWR,0o600)
    try:
        if not os.fstat(descriptor).st_size:os.write(descriptor,b'0')
        os.lseek(descriptor,0,os.SEEK_SET)
        if os.name=='nt':
            import msvcrt
            deadline=time.monotonic()+15
            while True:
                try:msvcrt.locking(descriptor,msvcrt.LK_NBLCK,1);break
                except OSError:
                    if time.monotonic()>=deadline:raise
                    time.sleep(.02)
        else:
            import fcntl
            deadline=time.monotonic()+15
            while True:
                try:fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB);break
                except BlockingIOError:
                    if time.monotonic()>=deadline:raise
                    time.sleep(.02)
        yield
    finally:
        # Closing the descriptor releases an OS lock even after initialization
        # failed; no stale sentinel can incorrectly claim the DB is initialized.
        os.close(descriptor)


class TestBudgetExceeded(ValueError):
    pass


def enabled():
    return os.getenv('CARE_USAGE_ENABLED', '').lower() in ('true', '1')


def database_path():
    if value := os.getenv('CARE_USAGE_DB'):
        return Path(value)
    from open_webui.env import DATA_DIR
    return Path(DATA_DIR) / 'care_usage' / 'usage.sqlite'


def normalize_usage(raw):
    """Normalize Chat Completions / Responses without counting subsets twice."""
    if not isinstance(raw, dict):
        return {}, 'not_reported'
    result = {}
    sources = {
        'input_tokens': [raw.get('prompt_tokens'), raw.get('input_tokens')],
        'output_tokens': [raw.get('completion_tokens'), raw.get('output_tokens')],
        'cached_tokens': [raw.get('cached_tokens'), raw.get('prompt_cache_hit_tokens'),
            (raw.get('prompt_tokens_details') or {}).get('cached_tokens') if isinstance(raw.get('prompt_tokens_details'), dict) else None,
            (raw.get('input_tokens_details') or {}).get('cached_tokens') if isinstance(raw.get('input_tokens_details'), dict) else None],
        'reasoning_tokens': [raw.get('reasoning_tokens'),
            (raw.get('completion_tokens_details') or {}).get('reasoning_tokens') if isinstance(raw.get('completion_tokens_details'), dict) else None,
            (raw.get('output_tokens_details') or {}).get('reasoning_tokens') if isinstance(raw.get('output_tokens_details'), dict) else None],
        'total_tokens': [raw.get('total_tokens')],
    }
    for key, candidates in sources.items():
        values = [value for value in candidates if value is not None]
        if any(type(v) is not int or v < 0 for v in values) or len(set(values)) > 1:
            return {}, 'invalid'
        if values:
            result[key] = values[0]
    if not {'input_tokens', 'output_tokens'} <= result.keys():
        return result, 'partial' if result else 'not_reported'
    total = result['input_tokens'] + result['output_tokens']
    if result.get('total_tokens', total) != total or result.get('cached_tokens', 0) > result['input_tokens'] or result.get('reasoning_tokens', 0) > result['output_tokens']:
        return {}, 'invalid'
    result['total_tokens'] = total
    return result, 'reported'


def price_snapshot(provider, model, started_at):
    # Do not apply Beijing prices to another host, model alias or deployment.
    if provider != 'dashscope.aliyuncs.com' or model not in ('deepseek-v4.1-flash', 'deepseek-v4.1-flash-1017'):
        return None
    hour = datetime.fromtimestamp(started_at, CST).hour
    off_peak = hour >= 22 or hour < 8
    return {'version': PRICE_VERSION, 'source': PRICE_SOURCE, 'verified_on': '2026-12-06',
        'currency': 'CNY', 'region': 'cn-beijing', 'basis': 'public_reference_not_invoice',
        'input_per_million': '1' if off_peak else '2', 'output_per_million': '4' if off_peak else '8',
        'cached_input_per_million': '0.02' if off_peak else '0.04', 'off_peak': off_peak}


def estimate(usage, coverage, price):
    if coverage != 'reported':
        return None, 'missing_or_invalid_usage'
    if not price:
        return None, 'missing_price'
    cached = usage.get('cached_tokens', 0)
    amount = ((usage['input_tokens'] - cached) * Decimal(price['input_per_million'])
        + cached * Decimal(price['cached_input_per_million'])
        + usage['output_tokens'] * Decimal(price['output_per_million'])) * 1000
    return int(amount), 'reference_estimate' if 'cached_tokens' in usage else 'reference_estimate_cache_unknown'


def money(value):
    return format(Decimal(value or 0) / NANO, '.9f')


class UsageStore:
    def __init__(self, path=None):
        self.path = Path(path) if path else database_path()

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA busy_timeout=15000')
            identity=(str(self.path.resolve()),self.path.stat().st_dev,self.path.stat().st_ino)
            with _INIT_THREAD_LOCK:
                if identity not in _INITIALIZED:
                    with initialization_lock(self.path):
                        self.initialize(db)
                    _INITIALIZED.add(identity)
            yield db

    def initialize(self,db):
        if db.execute('PRAGMA journal_mode').fetchone()[0]!='wal':
            db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
              CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY, started_at REAL NOT NULL,
                ended_at REAL, hospital_id TEXT, resident_id TEXT, chat_id TEXT, actor_id TEXT,
                turn_id TEXT, task TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
                environment TEXT NOT NULL, category TEXT NOT NULL, status TEXT NOT NULL,
                http_status INTEGER, provider_request_id TEXT, usage TEXT NOT NULL,
                coverage TEXT NOT NULL, price TEXT, estimated_nano_cny INTEGER, cost_basis TEXT,
                error_type TEXT, build_hash TEXT);
              CREATE INDEX IF NOT EXISTS usage_hospital_time ON calls(hospital_id,started_at);
              CREATE INDEX IF NOT EXISTS usage_turn ON calls(turn_id);
              CREATE TABLE IF NOT EXISTS hospital_settings(hospital_id TEXT PRIMARY KEY,
                category TEXT NOT NULL, monthly_budget_nano INTEGER, warning_percent INTEGER NOT NULL,
                revision INTEGER NOT NULL, updated_at REAL NOT NULL, actor_id TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, created_at REAL NOT NULL,
                actor_id TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL, details TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS privacy_receipts(
                call_id TEXT PRIMARY KEY, policy TEXT NOT NULL, payload_sha256 TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS redacted_residents(resident_id TEXT PRIMARY KEY);
        ''')
        db.execute('INSERT OR IGNORE INTO metadata VALUES (?,?)', ('coverage_started_at', str(time.time())))
        if 'reserved_nano_cny' not in {r[1] for r in db.execute('PRAGMA table_info(calls)')}:
            db.execute('ALTER TABLE calls ADD COLUMN reserved_nano_cny INTEGER NOT NULL DEFAULT 0')
        if 'queue_request_id' not in {r[1] for r in db.execute('PRAGMA table_info(calls)')}:
            db.execute('ALTER TABLE calls ADD COLUMN queue_request_id TEXT')
        db.execute('CREATE INDEX IF NOT EXISTS usage_queue_request ON calls(queue_request_id)')
        db.commit()
        if os.name != 'nt':
            self.path.chmod(0o600)
            self.path.parent.chmod(0o700)

    def start(self, scope, *, provider, model, task='conversation', identifier=None, started_at=None, reserve_nano=0, receipt=None):
        identifier, started_at = identifier or str(uuid4()), time.time() if started_at is None else started_at
        environment = os.getenv('CARE_USAGE_ENVIRONMENT', 'unknown')
        default = os.getenv('CARE_USAGE_DEFAULT_CATEGORY', 'unclassified')
        if default not in CATEGORIES:
            raise ValueError('Invalid server usage category')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if limit := os.getenv('CARE_USAGE_TEST_BUDGET_CNY'):
                if environment!='staging' or default!='development_test':
                    raise ValueError('Test spending guard cannot be enabled for clinical production')
                used=db.execute('SELECT COALESCE(SUM(COALESCE(estimated_nano_cny,reserved_nano_cny)),0) FROM calls').fetchone()[0]
                if used+reserve_nano > int(Decimal(limit)*NANO):
                    raise TestBudgetExceeded('开发测试预算已达到上限，本次尚未请求模型')
            setting = db.execute('SELECT category FROM hospital_settings WHERE hospital_id=?', (scope.get('hospital_id'),)).fetchone()
            category = setting['category'] if setting else default
            price = price_snapshot(provider, model, started_at)
            fields = {'id': identifier, 'started_at': started_at,
                **{k: scope.get(k) for k in ('hospital_id', 'resident_id', 'chat_id', 'actor_id', 'turn_id','queue_request_id')},
                'task': str(task or 'conversation')[:120], 'provider': provider, 'model': model,
                'environment': environment, 'category': category, 'status': 'started', 'usage': '{}',
                'coverage': 'not_reported', 'price': json.dumps(price) if price else None,
                'build_hash': os.getenv('APP_BUILD_HASH', 'unknown'), 'reserved_nano_cny': reserve_nano}
            if scope.get('resident_id') and db.execute('SELECT 1 FROM redacted_residents WHERE resident_id=?',(scope['resident_id'],)).fetchone():
                fields.update(resident_id=None,chat_id=None,queue_request_id=None)
            db.execute('INSERT INTO calls(' + ','.join(fields) + ') VALUES (' + ','.join(':'+k for k in fields) + ')', fields)
            if receipt:
                db.execute('INSERT INTO privacy_receipts VALUES (?,?,?)', (identifier, *receipt))
        return identifier

    def redact_resident(self, resident_id):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR IGNORE INTO redacted_residents VALUES (?)',(resident_id,))
            db.execute('UPDATE calls SET resident_id=NULL,chat_id=NULL,queue_request_id=NULL WHERE resident_id=?',(resident_id,))

    def finish(self, identifier, *, usage=None, status='completed', http_status=None, provider_request_id=None, error_type=None):
        counters, coverage = normalize_usage(usage)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT price,ended_at,cost_basis,status,actor_id FROM calls WHERE id=?', (identifier,)).fetchone()
            if not row:
                raise KeyError(identifier)
            late_receipt = (row['ended_at'] is not None and row['cost_basis']=='unknown_after_explicit_execution_recovery'
                            and coverage=='reported')
            if row['ended_at'] is not None and not late_receipt:
                return  # Replayed completion cannot double count or rewrite a receipt.
            price = json.loads(row['price']) if row['price'] else None
            amount, basis = estimate(counters, coverage, price)
            # Provider headers are identifiers, never arbitrary exception bodies.
            request_id = str(provider_request_id or '')[:160]
            if any(not (c.isalnum() or c in '-_:.') for c in request_id):
                request_id = ''
            if late_receipt:
                db.execute('UPDATE calls SET usage=?,coverage=?,estimated_nano_cny=?,cost_basis=?,http_status=?,provider_request_id=? WHERE id=?',
                    (json.dumps(counters),coverage,amount,basis,http_status,request_id,identifier))
                db.execute('INSERT INTO events VALUES (?,?,?,?,?,?)',(str(uuid4()),time.time(),row['actor_id'],
                    'usage_receipt_after_recovery',identifier,json.dumps({'coverage':coverage,'execution_status_retained':row['status']})))
            else:
                db.execute('UPDATE calls SET ended_at=?,usage=?,coverage=?,estimated_nano_cny=?,cost_basis=?,status=?,http_status=?,provider_request_id=?,error_type=? WHERE id=? AND ended_at IS NULL',
                    (time.time(), json.dumps(counters), coverage, amount, basis, status, http_status, request_id,
                     str(error_type or '')[:80], identifier))

    def interrupt_queue(self,request_id,resident_id,chat_id,actor_id):
        """After explicit executor-stop confirmation only; no guessed usage/cost.

        Old unbound rows are intentionally untouched. Preserve spending reserves
        until an authentic late receipt or separate billing reconciliation.
        """
        if not all(isinstance(value,str) and value for value in (request_id,resident_id,chat_id,actor_id)):
            raise ValueError('Exact recovery scope required')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            identifiers=[row['id'] for row in db.execute('SELECT id FROM calls WHERE queue_request_id=? AND resident_id=? AND chat_id=? AND ended_at IS NULL',
                (request_id,resident_id,chat_id))]
            for identifier in identifiers:
                db.execute("UPDATE calls SET ended_at=?,status='interrupted',cost_basis='unknown_after_explicit_execution_recovery',error_type='ExecutorStoppedBeforeUsageReceipt' WHERE id=? AND ended_at IS NULL",(time.time(),identifier))
            if identifiers:
                db.execute('INSERT INTO events VALUES (?,?,?,?,?,?)',(str(uuid4()),time.time(),actor_id,
                    'usage_execution_recovery',request_id,json.dumps({'calls':identifiers,'usage_remains_unknown':True})))
        return identifiers

    def settings(self):
        with self.db() as db:
            return [dict(r) for r in db.execute('SELECT * FROM hospital_settings ORDER BY hospital_id')]

    def set_settings(self, hospital_id, *, category, budget_nano, warning_percent, revision, actor_id):
        if category not in CATEGORIES or (budget_nano is not None and (type(budget_nano) is not int or budget_nano < 0)) or not 1 <= warning_percent <= 100:
            raise ValueError('Invalid institution budget or category')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM hospital_settings WHERE hospital_id=?', (hospital_id,)).fetchone()
            if revision != (old['revision'] if old else 0):
                raise ValueError('配置已更新，请刷新后重试')
            new = {'hospital_id': hospital_id, 'category': category, 'monthly_budget_nano': budget_nano,
                'warning_percent': warning_percent, 'revision': revision+1, 'updated_at': time.time(), 'actor_id': actor_id}
            db.execute('INSERT OR REPLACE INTO hospital_settings VALUES (:hospital_id,:category,:monthly_budget_nano,:warning_percent,:revision,:updated_at,:actor_id)', new)
            db.execute('INSERT INTO events VALUES (?,?,?,?,?,?)', (str(uuid4()), time.time(), actor_id, 'hospital_usage_settings', hospital_id,
                json.dumps({'before': dict(old) if old else None, 'after': new})))
        return new

    def snapshot(self, start, end, *, hospital_id=None, category=None, limit=100, offset=0):
        conditions, args = ['started_at>=?', 'started_at<?'], [start, end]
        if hospital_id:
            conditions.append('hospital_id=?'); args.append(hospital_id)
        if category:
            if category not in CATEGORIES:
                raise ValueError('Invalid usage category')
            conditions.append('category=?'); args.append(category)
        where = ' AND '.join(conditions)
        aggregates = ["COUNT(*) AS calls", "COUNT(DISTINCT resident_id) AS active_archives", "COUNT(DISTINCT turn_id) AS turns",
            "COALESCE(SUM(CASE WHEN status NOT IN ('completed','started') THEN 1 ELSE 0 END),0) AS failed_calls",
            "COALESCE(SUM(CASE WHEN coverage!='reported' THEN 1 ELSE 0 END),0) AS pending_usage",
            "COALESCE(SUM(CASE WHEN estimated_nano_cny IS NULL THEN 1 ELSE 0 END),0) AS unpriced_calls",
            "COALESCE(SUM(estimated_nano_cny),0) AS estimated_nano_cny"]
        for key in ('input_tokens','output_tokens','total_tokens','cached_tokens','reasoning_tokens'):
            aggregates.append("COALESCE(SUM(CASE WHEN coverage='reported' THEN COALESCE(json_extract(usage,'$."+key+"'),0) ELSE 0 END),0) AS "+key)
        sql = ','.join(aggregates)
        with self.db() as db:
            totals = dict(db.execute('SELECT '+sql+' FROM calls WHERE '+where,args).fetchone())
            grouped = [dict(r) for r in db.execute('SELECT hospital_id,category,'+sql+' FROM calls WHERE '+where+' GROUP BY hospital_id,category',args)]
            days = [dict(r) for r in db.execute("SELECT date(started_at,'unixepoch','+8 hours') AS date,"+sql+' FROM calls WHERE '+where+' GROUP BY date ORDER BY date',args)]
            tasks = [dict(r) for r in db.execute('SELECT task,'+sql+' FROM calls WHERE '+where+' GROUP BY task',args)]
            rows = [dict(r) for r in db.execute('SELECT * FROM calls WHERE '+where+' ORDER BY started_at DESC,id LIMIT ? OFFSET ?', [*args,limit,offset])]
            since = float(db.execute("SELECT value FROM metadata WHERE key='coverage_started_at'").fetchone()[0])
        for row in rows:
            row['usage'] = json.loads(row['usage'])
            row['price'] = json.loads(row['price']) if row['price'] else None
        for value in [totals, *grouped, *days, *tasks]:
            value['estimated_cny'] = money(value['estimated_nano_cny'])
            value['average_per_turn_cny'] = money(value['estimated_nano_cny']//value['turns']) if value['turns'] else None
        return {'totals': totals, 'organizations': grouped, 'daily': days, 'tasks': tasks, 'calls': rows,
            'total': totals['calls'], 'offset': offset, 'limit': limit, 'coverage_started_at': since,
            'timezone':'Asia/Shanghai', 'currency':'CNY', 'basis':'reference_estimate_not_invoice_or_hospital_tariff'}

    def export_csv(self, start, end, **filters):
        data = self.snapshot(start, end, limit=10000, **filters)
        if data['total'] > 10000:
            raise ValueError('单次导出最多10000次调用，请缩小日期范围或指定机构')
        output = io.StringIO(); writer = csv.writer(output)
        writer.writerow(['调用ID','时间（北京时间）','机构ID','用途分类','任务','供应商','模型','状态','用量状态','输入Token','输出Token','缓存Token','推理Token','估算人民币','价格版本'])
        for row in data['calls']:
            values = [row['id'], datetime.fromtimestamp(row['started_at'],CST).isoformat(), row['hospital_id'] or 'platform',
                row['category'], row['task'], row['provider'], row['model'], row['status'], row['coverage'],
                *[row['usage'].get(k,'') for k in ('input_tokens','output_tokens','cached_tokens','reasoning_tokens')],
                money(row['estimated_nano_cny']) if row['estimated_nano_cny'] is not None else '',
                (row['price'] or {}).get('version','')]
            writer.writerow(["'"+v if isinstance(v,str) and v.lstrip(' \t\r\n').startswith(('=','+','-','@')) else v for v in values])
        return '\ufeff'+output.getvalue()


class SSEUsage:
    """Bounded event parser; clinical event text is discarded, never stored."""
    def __init__(self):
        self.buffer = bytearray(); self.parts = []; self.size = 0; self.dropped = False
        self.usage = None; self.done = False

    def event(self, value):
        if not isinstance(value, dict):
            return
        response = value.get('response') if isinstance(value.get('response'), dict) else value
        if isinstance(response.get('usage'), dict):
            self.usage = response['usage']
        if value.get('type') == 'response.completed':
            self.done = True

    def feed(self, chunk):
        self.buffer.extend(chunk)
        while b'\n' in self.buffer:
            line, _, rest = self.buffer.partition(b'\n'); self.buffer = bytearray(rest)
            line = bytes(line).rstrip(b'\r')
            if line.startswith(b'data:'):
                self.size += len(line)
                if self.size <= 2*1024*1024 and not self.dropped:
                    self.parts.append(line[5:].lstrip(b' '))
                else:
                    self.parts.clear(); self.dropped = True
            elif not line:
                body = b'\n'.join(self.parts)
                if not self.dropped:
                    if body == b'[DONE]': self.done = True
                    else:
                        try: self.event(json.loads(body))
                        except (ValueError, UnicodeDecodeError): pass
                self.parts.clear(); self.size = 0; self.dropped = False
        if len(self.buffer) > 2*1024*1024:
            self.buffer.clear(); self.parts.clear(); self.dropped = True


class UsageCall:
    def __init__(self, store, identifier):
        self.store, self.id = store, identifier
        self.http_status = None; self.provider_request_id = None

    async def finish(self, usage=None, *, status='completed', error_type=None):
        try:
            await asyncio.to_thread(self.store.finish, self.id, usage=usage, status=status,
                http_status=self.http_status, provider_request_id=self.provider_request_id, error_type=error_type)
        except Exception as error:
            # The durable started row remains visibly unreconciled. Never log a body.
            log.error('Care usage receipt pending call=%s error=%s', self.id, type(error).__name__)

    async def body(self, body, *, status='completed'):
        usage = None
        try:
            value = json.loads(body)
            if isinstance(value, dict): usage = value.get('usage')
        except (ValueError, UnicodeDecodeError): pass
        await self.finish(usage, status=status)

    async def stream(self, iterator, *, paired=False):
        meter = SSEUsage(); exhausted = False
        try:
            async for chunk in iterator:
                raw = chunk[0] if paired else chunk
                meter.feed(raw.encode() if isinstance(raw,str) else bytes(raw))
                yield chunk
            exhausted = True
        finally:
            finalizer = asyncio.create_task(self.finish(meter.usage,
                status='completed' if exhausted and meter.done else 'interrupted'))
            await asyncio.shield(finalizer)


async def begin(metadata, user, payload, endpoint):
    if not enabled():
        return None
    # Always resolve ownership from saved server records, never client hospital_id.
    from open_webui.utils.care_trace import scope_for
    scope = await scope_for(metadata or {}, user, require_capture=False)
    scope = scope or {'actor_id': user.id if user else None}
    parsed = json.loads(payload)
    store = UsageStore()
    provider,model=urlsplit(endpoint).hostname or 'unknown',str(parsed.get('model','unknown'))
    reserve=0
    if os.getenv('CARE_USAGE_TEST_BUDGET_CNY'):
        price=price_snapshot(provider,model,time.time())
        if price:
            # UTF-8 request bytes conservatively bound text tokens. Including
            # image base64 over-reserves rather than assuming images are free.
            output=parsed.get('max_completion_tokens') or parsed.get('max_tokens') or 65536
            if type(output) is not int or output<=0:raise ValueError('Invalid test output reserve')
            reserve=int((len(payload.encode() if isinstance(payload,str) else payload)*Decimal(price['input_per_million'])
                +output*Decimal(price['output_per_million']))*1000)
        elif provider.endswith('.aliyuncs.com') or provider=='api.openai.com':
            raise ValueError('A test price is required before paid model access')
    from open_webui.utils.care_privacy import protected, POLICY
    import hashlib
    receipt = None
    if protected() or (metadata or {}).get('hospital_resident_chat'):
        receipt = (POLICY, hashlib.sha256(payload.encode() if isinstance(payload, str) else payload).hexdigest())
    identifier = await asyncio.to_thread(store.start, scope, provider=provider,
        model=model, task=(metadata or {}).get('task') or 'conversation',reserve_nano=reserve,receipt=receipt)
    return UsageCall(store, identifier)
