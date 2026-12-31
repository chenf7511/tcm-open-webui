"""Private, lossless inference evidence. Never writes clinical bodies to application logs."""
import asyncio
import base64
import gzip
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

log = logging.getLogger(__name__)
_lock = threading.RLock()
_last_prune = 0.0


class Scope(dict):
    """A server-created scope capability, not a JSON field a client can forge."""


class SSEEnd:
    def __init__(self, clock=time.time):
        self.buffer, self.data, self.done = bytearray(), [], False
        self.clock, self.timings = clock, {}

    def feed(self, chunk):
        if chunk:
            self.timings.setdefault('first_chunk_at', self.clock())
        self.buffer.extend(chunk)
        while b'\n' in self.buffer:
            line, _, rest = self.buffer.partition(b'\n')
            self.buffer = bytearray(rest)
            line = bytes(line).rstrip(b'\r')
            if line.startswith(b'data:'):
                self.data.append(line[5:].lstrip(b' '))
            elif not line:
                body = b'\n'.join(self.data)
                self.data = []
                if body == b'[DONE]':
                    self.done = True
                else:
                    try:
                        value = json.loads(body)
                        self.done = self.done or (isinstance(value, dict) and value.get('type') == 'response.completed')
                        if isinstance(value, dict):
                            deltas = [choice.get('delta', {}) for choice in (value.get('choices') or [])
                                      if isinstance(choice, dict)]
                            if any(isinstance(delta, dict) and delta.get('content') for delta in deltas) or (
                                value.get('type') == 'response.output_text.delta' and value.get('delta')):
                                self.timings.setdefault('first_content_at', self.clock())
                            if any(isinstance(delta, dict) and delta.get('reasoning_content') for delta in deltas) or (
                                value.get('type') == 'response.reasoning_summary_text.delta' and value.get('delta')):
                                self.timings.setdefault('first_reasoning_at', self.clock())
                    except (ValueError, UnicodeDecodeError):
                        pass


def _process_token(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def enabled():
    from open_webui.utils.care_privacy import protected
    return not protected() and os.getenv('CARE_TRACE_ENABLED', '').lower() in ('true', '1')


def has_storage():
    # Turning capture off must not prevent deletion of existing private evidence.
    target = Path(os.getenv('CARE_TRACE_DIR', str(Path(__file__).resolve().parents[2] / 'data/care_diagnostics')))
    return target.exists()


def root():
    target = Path(os.getenv('CARE_TRACE_DIR', str(Path(__file__).resolve().parents[2] / 'data/care_diagnostics'))).resolve()
    public = Path(os.getenv('STATIC_DIR', str(Path(__file__).resolve().parents[2] / 'data/static'))).resolve()
    if target == public or public in target.parents:
        raise ValueError('Diagnostic storage must be outside public static files')
    for path in (target, target / 'events', target / 'blobs', target / 'deleted'):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.chmod(0o700)
    return target


def _json(path, value):
    temporary = path.with_suffix('.tmp')
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, default=str)
    os.replace(temporary, path)


def _capacity(directory):
    limit = int(os.getenv('CARE_TRACE_MAX_BYTES', str(512 * 1024 * 1024)))
    if shutil.disk_usage(directory).free < 100 * 1024 * 1024:
        raise OSError('diagnostic_disk_reserve')
    if sum(item.stat().st_size for item in (directory / 'blobs').iterdir() if item.is_file()) >= limit:
        raise OSError('diagnostic_capacity_exceeded')


def _blob(directory, body, owner):
    body = body.encode() if isinstance(body, str) else body
    identifier = hashlib.sha256(body).hexdigest()
    target = directory / 'blobs' / (identifier + '.gz')
    if not target.exists():
        _capacity(directory)
        temporary = directory / 'blobs' / (str(owner) + '--blob-' + str(uuid4()) + '.partial')
        try:
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as handle:
                with gzip.GzipFile(fileobj=handle, mode='wb', mtime=0) as compressed:
                    compressed.write(body)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return {'sha256': identifier, 'bytes': len(body), 'encoding': 'gzip'}


def _prune(directory):
    global _last_prune
    if _last_prune and time.monotonic() - _last_prune < 3600:
        return
    cutoff = time.time() - int(os.getenv('CARE_TRACE_RETENTION_DAYS', '30')) * 86400
    retained, active_partials = set(), set()
    for path in (directory / 'events').glob('*.json'):
        record = json.loads(path.read_text())
        partial = record.get('partial_file')
        if partial and record.get('process_start') and _process_token(record.get('process_id')) != record['process_start']:
            (directory / 'blobs' / Path(partial).name).unlink(missing_ok=True)
            record.update(state='interrupted', capture_complete=False, partial_file=None)
            _json(path, record)
        if record['created_at'] < cutoff:
            if partial:
                (directory / 'blobs' / Path(partial).name).unlink(missing_ok=True)
            path.unlink()
        else:
            if record.get('partial_file'):
                active_partials.add(Path(record['partial_file']).name)
            for key in ('request', 'response', 'body'):
                if record.get(key):
                    retained.add(record[key]['sha256'])
    for path in (directory / 'blobs').glob('*.gz'):
        if path.stem not in retained and path.stat().st_mtime < cutoff:
            path.unlink()
    for path in (directory / 'blobs').glob('*.partial'):
        if path.name not in active_partials and time.time() - path.stat().st_mtime > 3600:
            path.unlink(missing_ok=True)
    _last_prune = time.monotonic()


async def scope_for(metadata, user, *, require_capture=True):
    if (require_capture and not enabled()) or not metadata or not user:
        return None
    from sqlalchemy import select
    from open_webui.internal.db import get_async_db
    from open_webui.models.hospital import Resident, is_workspace_member
    async with get_async_db() as db:
        row = await db.scalar(select(Resident).where(
            Resident.chat_id == metadata.get('chat_id'),
            Resident.deleted_at.is_(None),
        ))
        if row is None or not await is_workspace_member(user.id, row.group_id):
            return None
        from open_webui.utils.care_queue_scope import bound_request_id
        return Scope({'hospital_id': row.group_id, 'resident_id': row.id, 'chat_id': row.chat_id, 'actor_id': user.id,
                'queue_request_id':bound_request_id(row.chat_id,row.id),
                'message_id': metadata.get('message_id') or metadata.get('assistant_message_id'),
                'turn_id': metadata.setdefault('care_turn_trace_id', str(uuid4())),
                'task': metadata.get('task') or 'conversation',
                'document_id': metadata.get('care_document_id'),
                'http_request_id': metadata.get('care_http_request_id')})


class Span:
    def __init__(self, scope, stage):
        self.failed = False
        self.record = {**scope, 'id': str(uuid4()), 'stage': stage, 'created_at': time.time(),
                       'state': 'started', 'capture_complete': False,
                       'build_hash': os.getenv('APP_BUILD_HASH', os.getenv('WEBUI_BUILD_HASH', 'unknown'))}

    def write(self, **values):
        with _lock:
            directory = root()
            if any((directory / 'deleted' / (kind + '-' + str(self.record[kind]))).exists()
                   for kind in ('resident_id', 'file_id') if self.record.get(kind)):
                self.record.update(state='purged', capture_complete=False)
                return
            try:
                _prune(directory)
                for key in ('request', 'response', 'body'):
                    if key in values:
                        values[key] = _blob(directory, values[key], self.record.get('resident_id') or self.record.get('file_id'))
                self.record.update(values)
            except Exception as error:
                self.failed = True
                self.record.update(state='capture_error', capture_complete=False, capture_error=type(error).__name__,
                                   capture_reason=str(error) if str(error).startswith('diagnostic_') else 'storage_error')
                log.error('Care diagnostic capture failed trace=%s error=%s', self.record['id'], type(error).__name__)
            if self.failed:
                self.record.update(state='capture_error', capture_complete=False)
            _json(directory / 'events' / (self.record['id'] + '.json'), self.record)

    async def save(self, **values):
        try:
            await asyncio.to_thread(self.write, **values)
        except Exception as error:
            self.failed = True
            log.error('Care diagnostic store unavailable trace=%s error=%s', self.record['id'], type(error).__name__)

    async def finish(self, body, **values):
        values.setdefault('state', 'completed')
        await self.save(response=body, capture_complete=True, ended_at=time.time(), **values)

    def seal_stream(self, temporary, identifier, length, exhausted, done, captured):
        with _lock:
            directory = root()
            deleted = directory / 'deleted' / ('resident_id-' + str(self.record.get('resident_id')))
            if deleted.exists():
                if temporary and temporary.exists(): temporary.unlink()
                return
            if captured:
                os.replace(temporary, directory / 'blobs' / (identifier + '.gz'))
                self.record['response'] = {'sha256': identifier, 'bytes': length, 'encoding': 'gzip'}
            elif temporary:
                temporary.unlink(missing_ok=True)
            self.record['partial_file'] = None
            self.write(state='completed' if exhausted and done and captured else 'interrupted',
                       capture_complete=exhausted and done and captured,
                       upstream_done_seen=done, ended_at=time.time())

    async def finalize_stream(self, iterator, compressed, handle, temporary, identifier, length, exhausted, done, captured, pending, inflight):
        try:
            try:
                if inflight:
                    await inflight  # A cancelled request does not stop a running file-write thread.
                if compressed:
                    if captured and pending:
                        await asyncio.to_thread(compressed.write, pending)
                    await asyncio.to_thread(compressed.close)
            except Exception as error:
                captured = False
                self.failed = True
                await self.save(capture_reason=str(error) if str(error).startswith('diagnostic_') else 'spool_unavailable')
            finally:
                if handle and not handle.closed:
                    handle.close()
            try:
                await asyncio.to_thread(self.seal_stream, temporary, identifier, length, exhausted, done, captured)
            except Exception as error:
                self.failed = True
                await self.save(state='capture_error', capture_complete=False, exception_type=type(error).__name__)
        finally:
            if hasattr(iterator, 'aclose'):
                await iterator.aclose()

    async def stream(self, iterator, paired=False):
        # Spool to private storage instead of accumulating an unbounded reply in memory.
        directory = temporary = None
        digest = hashlib.sha256()
        length, pending = 0, bytearray()
        protocol = SSEEnd()
        handle = compressed = inflight = None
        captured, exhausted = True, False
        try:
            try:
                directory = root()
                temporary = directory / 'blobs' / (str(self.record.get('resident_id')) + '--' + self.record['id'] + '.partial')
                with _lock:
                    if (directory / 'deleted' / ('resident_id-' + str(self.record.get('resident_id')))).exists():
                        raise OSError('diagnostic_case_deleted')
                    _capacity(directory)
                    handle = os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb')
                    compressed = gzip.GzipFile(fileobj=handle, mode='wb', mtime=0)
                    self.write(partial_file=temporary.name, process_id=os.getpid(), process_start=_process_token(os.getpid()))
            except Exception as error:
                captured = False
                self.failed = True
                await self.save(capture_reason=str(error) if str(error).startswith('diagnostic_') else 'spool_unavailable')
            async for chunk in iterator:
                data = chunk[0] if paired else chunk
                raw = data.encode() if isinstance(data, str) else bytes(data)
                digest.update(raw); length += len(raw)
                protocol.feed(raw)
                if captured:
                    pending.extend(raw)
                    if len(pending) >= 32768:
                        try:
                            if length % 1048576 < len(pending):
                                await asyncio.to_thread(_capacity, directory)
                            batch = bytes(pending)
                            pending.clear()
                            inflight = asyncio.create_task(asyncio.to_thread(compressed.write, batch))
                            await asyncio.shield(inflight)
                            inflight = None
                        except Exception:
                            captured = False
                            self.failed = True
                yield chunk
            exhausted = True
        finally:
            # Finalize independently of the request task; repeated cancellation must not strand a spool.
            self.record['stream_timing'] = protocol.timings
            finalizer = asyncio.create_task(self.finalize_stream(iterator, compressed, handle, temporary,
                digest.hexdigest(), length, exhausted, protocol.done,
                captured, bytes(pending), inflight))
            await asyncio.shield(finalizer)


async def event(metadata, stage, body, **details):
    scope = metadata.get('_care_trace_scope') if enabled() else None
    if not isinstance(scope, Scope):
        return
    span = Span(scope, stage)
    try:
        def serialize(value):
            if hasattr(value, 'model_dump'):
                return value.model_dump(mode='json')
            if isinstance(value, bytes):
                return {'encoding': 'base64', 'data': base64.b64encode(value).decode()}
            if hasattr(value, 'body') and isinstance(value.body, bytes):
                return {'response_body': serialize(value.body), 'status_code': value.status_code}
            raise TypeError('Unsupported diagnostic body type')
        encoded = json.dumps(body, ensure_ascii=False, default=serialize)
        await span.save(body=encoded, state='completed', capture_complete=True, **details)
    except Exception as error:
        await span.save(state='capture_error', capture_complete=False, exception_type=type(error).__name__, **details)


async def begin_provider(metadata, user, payload, endpoint):
    try:
        scope = await scope_for(metadata, user)
    except Exception as error:
        log.error('Care diagnostic scope unavailable error=%s', type(error).__name__)
        return None
    if not scope:
        return None
    span = Span(scope, 'provider')
    parsed = json.loads(payload)
    messages = parsed.get('messages') or parsed.get('input') or []
    tools = parsed.get('tools') or []
    from open_webui.utils.care_prompts import BASELINE, master_prompt, master_evidence
    system = '\n'.join(m.get('content', '') for m in messages
                       if isinstance(m, dict) and m.get('role') in ('system', 'developer') and isinstance(m.get('content'), str))
    method = [{'sha256': hashlib.sha256(item['content'].encode()).hexdigest(), 'present': item['content'] in system}
              for item in BASELINE['methodology_sections']]
    kind = (metadata.get('task') or '').removeprefix('customer_care_')
    kind = kind if kind in ('guidance', 'intake', 'wellness') else 'conversation'
    from open_webui.utils.care_context import verify_provider_sources, verify_provider_attachments
    try:
        source_coverage = verify_provider_sources(messages, (metadata.get('care_context_inventory') or {}).get('legacy_source_context'),
                                                 allow_user_json=kind != 'conversation')
    except Exception as error:
        source_coverage = [{'coverage_error': type(error).__name__, 'all_selected_sources_present': False}]
    try:
        attachment_coverage = verify_provider_attachments(messages,
            (metadata.get('care_context_inventory') or {}).get('attachment_excerpts'), allow_user_json=kind != 'conversation')
    except Exception as error:
        attachment_coverage = [{'coverage_error': type(error).__name__, 'payload_present': False}]
    from open_webui.utils.care_context_budget import active, measure
    budget = measure(parsed) if active(metadata) else None
    await span.save(request=payload, model=parsed.get('model'), provider=urlsplit(endpoint).hostname,
                    message_count=len(messages), roles=[m.get('role') for m in messages if isinstance(m, dict)],
                    tool_names=[(t.get('function') or t).get('name') for t in tools],
                    context_inventory=metadata.get('care_context_inventory', {}),
                    selected_source_transport_coverage=source_coverage,
                    selected_attachment_transport_coverage=attachment_coverage,
                    unified_context_budget=budget,
                    methodology_sections=method, methodology_version=BASELINE.get('methodology_version', BASELINE.get('version')),
                    reasoning_framework_present=all(item['guidance'] in system for item in BASELINE['reasoning_framework']),
                    master_prompt={**master_evidence(kind), 'present': master_prompt(kind) in system},
                    system_prompt_sha256=hashlib.sha256(system.encode()).hexdigest(),
                    image_parts=sum(1 for m in messages if isinstance(m, dict) and isinstance(m.get('content'), list)
                                    for part in m['content'] if isinstance(part, dict) and part.get('type') in ('image_url', 'input_image')),
                    tool_result_messages=sum(m.get('role') == 'tool' for m in messages if isinstance(m, dict)))
    return span


async def file_event(user, file_id, stage, body, **details):
    if not enabled():
        return
    from open_webui.models.hospital import is_workspace_member
    if not await is_workspace_member(user.id):
        return
    span = Span({'file_id': file_id, 'actor_id': user.id}, stage)
    await span.save(body=body, state='completed', capture_complete=True, **details)


def read_events(resident_id, limit=100, before=None, file_ids=()):
    from open_webui.utils.care_privacy import protected
    if protected():
        return []
    with _lock:
        directory = root()
        _prune(directory)
        records = [json.loads(path.read_text()) for path in (directory / 'events').glob('*.json')]
    return sorted((item for item in records if (item.get('resident_id') == resident_id or item.get('file_id') in file_ids)
                   and (before is None or item['created_at'] < before)),
                  key=lambda item: item['created_at'], reverse=True)[:limit]


def purge(kind, identifier):
    # Called only with server-owned IDs after the clinical deletion transaction.
    from uuid import UUID
    UUID(identifier)
    if kind not in ('resident_id', 'file_id'):
        raise ValueError('Invalid diagnostic deletion scope')
    with _lock:
        directory = root()
        marker = directory / 'deleted' / (kind + '-' + identifier)
        if marker.exists() and json.loads(marker.read_text()).get('complete'):
            return
        _json(marker, {'deleted_at': time.time(), 'complete': False})
        retained, removed = set(), set()
        for path in (directory / 'events').glob('*.json'):
            record = json.loads(path.read_text())
            if record.get(kind) == identifier:
                removed.update(record[key]['sha256'] for key in ('request', 'response', 'body') if record.get(key))
                path.unlink()
            else:
                retained.update(record[key]['sha256'] for key in ('request', 'response', 'body') if record.get(key))
        for blob_id in removed - retained:
            (directory / 'blobs' / (blob_id + '.gz')).unlink(missing_ok=True)
        pending = False
        for path in (directory / 'blobs').glob(identifier + '--*.partial'):
            try:
                path.unlink(missing_ok=True)
            except PermissionError:
                pending = True  # Windows keeps an open spool locked until finalization.
        _json(marker, {'deleted_at': time.time(), 'complete': not pending})


def read_blob(identifier):
    from open_webui.utils.care_privacy import protected
    if protected():
        raise FileNotFoundError('Clinical diagnostic bodies are offline')
    if len(identifier) != 64 or any(c not in '0123456789abcdef' for c in identifier):
        raise ValueError('Invalid blob identifier')
    with gzip.open(root() / 'blobs' / (identifier + '.gz'), 'rb') as handle:
        body = handle.read()
    if hashlib.sha256(body).hexdigest() != identifier:
        raise ValueError('Diagnostic blob integrity mismatch')
    return body
